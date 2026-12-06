/* 应用入口：导航、路由、命令面板。 */

import { state, loadCharacters, loadCharacters as _load, loadGroups, selectCharacter, selectGroup } from "./store.js";
import { $, el, icon, toast, openSheet, escapeHtml } from "./ui.js";
import { renderChat, disposeChat } from "./views/chat.js";
import { renderCharacters } from "./views/characters.js";
import { renderJournal } from "./views/journal.js";
import { renderMemories } from "./views/memories.js";
import { renderTimeline } from "./views/timeline.js";
import { renderVoice } from "./views/voice.js";
import { renderSettings } from "./views/settings.js";
import { api } from "./api.js";

const ROUTES = [
  { key: "chat", label: "对话", icon: "chat" },
  { key: "characters", label: "角色", icon: "users" },
  { key: "voice", label: "语音", icon: "phone" },
  { key: "journal", label: "日记", icon: "book" },
  { key: "memories", label: "记忆", icon: "brain" },
  { key: "timeline", label: "时间线", icon: "pulse" },
  { key: "settings", label: "设置", icon: "sliders" },
];

const VIEWS = {
  chat: renderChat,
  characters: renderCharacters,
  voice: renderVoice,
  journal: renderJournal,
  memories: renderMemories,
  timeline: renderTimeline,
  settings: renderSettings,
};

const nav = document.getElementById("rail-nav");
const viewRoot = document.getElementById("view");
let cleanups = [];

/* ---------------- 导航 ---------------- */
for (const route of ROUTES) {
  const button = el("button", {
    class: "rail__btn",
    "data-route": route.key,
    "data-label": route.label,
    html: icon(route.icon),
    "aria-label": route.label,
    onclick: () => { location.hash = `#/${route.key}`; },
  });
  nav.append(button);
}

function markActive(name) {
  nav.querySelectorAll(".rail__btn").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.route === name);
  });
}

/* ---------------- 路由 ---------------- */
async function route() {
  const raw = location.hash.replace(/^#\/?/, "").split("?")[0] || "chat";
  const name = VIEWS[raw] ? raw : "chat";
  markActive(name);
  for (const fn of cleanups) {
    try { fn(); } catch (_) {}
  }
  cleanups = [];
  if (name !== "chat") disposeChat();
  viewRoot.innerHTML = "";
  try {
    const result = await VIEWS[name](viewRoot);
    if (typeof result === "function") cleanups.push(result);
  } catch (error) {
    console.error(error);
    viewRoot.innerHTML = "";
    viewRoot.append(
      el("div", { class: "empty", style: "height:100%" }, [
        el("div", { class: "empty__orb" }),
        el("div", { class: "empty__title", text: "这个页面没有加载出来" }),
        el("div", { class: "empty__hint", text: error.message || String(error) }),
        el("button", { class: "btn btn--primary", text: "重试", onclick: () => route() }),
      ]),
    );
  }
}

window.addEventListener("hashchange", () => route());

/* ---------------- 命令面板 ---------------- */
let paletteOpen = false;

function openPalette() {
  if (paletteOpen) return;
  paletteOpen = true;
  const overlay = el("div", { class: "palette" });
  const box = el("div", { class: "palette__box" });
  const input = el("input", { class: "palette__input", placeholder: "搜索页面或角色…", "aria-label": "命令" });
  const list = el("div", { class: "palette__list" });
  box.append(input, list);
  overlay.append(box);
  document.body.append(overlay);
  input.focus();

  const items = [
    ...ROUTES.map((r) => ({ type: "page", key: r.key, label: r.label, icon: r.icon, hint: "页面" })),
    ...state.groups.map((g) => ({ type: "group", key: g.id, label: g.name, icon: "users", hint: "群聊" })),
    ...state.characters.map((c) => ({ type: "character", key: c.id, label: c.name, icon: "chat", hint: "角色" })),
  ];
  let filtered = items;
  let cursor = 0;

  function render() {
    list.innerHTML = "";
    filtered.forEach((item, index) => {
      const node = el("button", { class: `palette__item${index === cursor ? " is-active" : ""}` }, [
        el("span", { class: "palette__icon", html: icon(item.icon) }),
        el("span", { text: item.label }),
        el("small", { text: item.hint }),
      ]);
      node.addEventListener("mouseenter", () => { cursor = index; render(); });
      node.addEventListener("click", () => choose(item));
      list.append(node);
    });
    if (!filtered.length) list.append(el("div", { class: "empty", style: "padding:26px" }, [el("span", { text: "没有结果" })]));
  }

  function choose(item) {
    close();
    if (item.type === "page") location.hash = `#/${item.key}`;
    else if (item.type === "group") {
      selectGroup(item.key);
      location.hash = "#/chat";
    } else {
      selectCharacter(item.key);
      location.hash = "#/chat";
    }
  }

  input.addEventListener("input", () => {
    const q = input.value.trim().toLowerCase();
    filtered = items.filter((item) => item.label.toLowerCase().includes(q));
    cursor = 0;
    render();
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "ArrowDown") { event.preventDefault(); cursor = Math.min(cursor + 1, filtered.length - 1); render(); }
    else if (event.key === "ArrowUp") { event.preventDefault(); cursor = Math.max(cursor - 1, 0); render(); }
    else if (event.key === "Enter") { event.preventDefault(); if (filtered[cursor]) choose(filtered[cursor]); }
    else if (event.key === "Escape") { event.preventDefault(); close(); }
  });
  overlay.addEventListener("mousedown", (event) => { if (event.target === overlay) close(); });

  function close() {
    paletteOpen = false;
    overlay.remove();
    document.removeEventListener("keydown", onKey);
  }
  function onKey(event) {
    if (event.key === "Escape") close();
  }
  document.addEventListener("keydown", onKey);
  render();
}

document.addEventListener("keydown", (event) => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    openPalette();
  }
});

document.getElementById("btn-palette").addEventListener("click", openPalette);

/* ---------------- 关于 ---------------- */
document.getElementById("btn-about").addEventListener("click", async () => {
  const meta = state.meta || {};
  const app = meta.app || {};
  const web = meta.web || {};
  const body = el("div", { class: "col", style: "gap:18px" }, [
    el("div", { class: "about-hero" }, [
      el("div", { class: "about-logo", text: "N" }),
      el("div", { class: "col" }, [
        el("div", { style: "font-size:19px;font-weight:600", text: "ZF AI" }),
        el("div", { class: "muted", style: "font-size:12.5px", text: "和角色一起生活的桌面应用" }),
      ]),
    ]),
    el("div", { class: "kv" }, [
      kv("版本", app.version || "—"),
      kv("前端", "Aurora UI · Tauri 就绪"),
      kv("后端", "Python 本地服务"),
      kv("端口", String(web.port ?? "—")),
      kv("界面", "#/chat"),
    ]),
    el("div", { class: "muted", style: "font-size:12px;line-height:1.8" , text:
      "所有对话、记忆与日记都存放在本机数据目录，不会上传到云端。" }),
  ]);
  const footer = el("div", { class: "row", style: "width:100%;justify-content:flex-end" }, [
    el("button", { class: "btn btn--primary", text: "知道了" }),
  ]);
  const sheet = openSheet({ title: "关于", body, footer });
  footer.querySelector("button").addEventListener("click", () => sheet.close());
});

function kv(label, value) {
  return el("div", { class: "kv__row" }, [
    el("span", { text: label }),
    el("b", { text: value }),
  ]);
}

/* ---------------- 启动 ---------------- */
(async () => {
  try {
    const meta = await api.meta();
    state.meta = meta;
    state.characters = meta.characters || [];
  } catch (error) {
    toast(`后端连接失败：${error.message}`, "error", 6000);
  }
  try {
    await loadCharacters();
    await loadGroups();
  } catch (error) {
    console.error(error);
  }
  await route();
  const boot = document.getElementById("boot");
  setTimeout(() => boot?.classList.add("is-done"), 260);
  setTimeout(() => boot?.remove(), 1100);
})();

