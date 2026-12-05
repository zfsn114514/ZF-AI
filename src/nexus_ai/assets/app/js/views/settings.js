/* 设置：按 schema 自动生成表单。 */

import { api } from "../api.js";
import { el, icon, toast } from "../ui.js";

const SECRET_HINT = /(api_key|token|secret|password)/i;
const TEXTAREA_KEYS = /(persona|prompt|template)/i;

export async function renderSettings(root) {
  root.innerHTML = "";
  const page = el("div", { class: "settings" });
  const nav = el("aside", { class: "settings__nav" });
  const main = el("div", { class: "settings__main" });
  const scroll = el("div", { class: "settings__scroll" });
  const savebar = el("div", { class: "savebar" });
  const top = el("div", { class: "settings__head" }, [
    el("div", { class: "page__eyebrow", text: "PREFERENCES" }),
    el("h1", { html: "偏好<em>设置</em>" }),
    el("p", { class: "page__sub", text: "对话、记忆、语音与联网——都在这里调。" }),
  ]);
  main.append(top, scroll, savebar);
  page.append(nav, main);
  root.append(page);

  /* 检查更新：固定在设置页顶部，不参与 schema 自动表单。 */
  const updateVersion = el("strong", { text: "—" });
  const updateMessage = el("div", {
    class: "update-card__message",
    text: "从 GitHub Releases 获取最新版本。",
  });
  const updateButton = el("button", {
    class: "btn btn--ghost btn--sm",
    html: `${icon("refresh")}<span>检查更新</span>`,
  });
  const updateDownload = el("button", {
    class: "btn btn--primary btn--sm update-card__download",
    text: "下载更新",
  });
  updateDownload.hidden = true;
  const updateCard = el("div", { class: "update-card" }, [
    el("div", { class: "update-card__main" }, [
      el("div", { class: "update-card__title", text: "ZF AI 更新" }),
      el("div", { class: "update-card__meta" }, [
        el("span", { text: "当前版本 " }),
        updateVersion,
      ]),
      updateMessage,
    ]),
    el("div", { class: "update-card__actions" }, [updateDownload, updateButton]),
  ]);
  main.insertBefore(updateCard, scroll);

  let latest = null;
  updateButton.addEventListener("click", async () => {
    if (updateButton.disabled) return;
    updateButton.disabled = true;
    updateButton.innerHTML = `${icon("refresh")}<span>检查中…</span>`;
    updateMessage.textContent = "正在连接 GitHub…";
    updateDownload.hidden = true;
    try {
      const data = await api.checkUpdate();
      latest = data;
      if (data.error) {
        updateMessage.textContent = data.error;
      } else if (data.has_update) {
        updateMessage.textContent = `发现新版本 v${data.latest}${data.published_at ? `（${data.published_at.slice(0, 10)} 发布）` : ""}`;
        updateDownload.hidden = false;
        updateDownload.textContent = `下载 v${data.latest}`;
      } else {
        updateMessage.textContent = `已是最新版本${data.latest ? `（远端 v${data.latest}）` : ""}。`;
      }
    } catch (error) {
      updateMessage.textContent = `检查失败：${error.message}`;
    } finally {
      updateButton.disabled = false;
      updateButton.innerHTML = `${icon("refresh")}<span>检查更新</span>`;
    }
  });

  updateDownload.addEventListener("click", async () => {
    if (!latest) return;
    const url = latest.download_url || latest.url;
    if (!url) return;
    try {
      await api.openUpdate(url);
    } catch (error) {
      toast(`打开下载页失败：${error.message}`, "error", 5000);
    }
  });

  api.meta().then((data) => {
    updateVersion.textContent = data.app?.version || "0.5.0";
  }).catch(() => {
    updateVersion.textContent = "0.5.0";
  });

  nav.append(el("h2", { text: "设置" }));

  let values = {};
  let schema = [];
  let groups = [];
  const dirty = new Map();
  let activeGroup = "";
  let saving = false;

  const note = el("span", { class: "savebar__note", text: "当前没有未保存的改动" });
  const resetBtn = el("button", { class: "btn btn--ghost btn--sm", text: "放弃修改" });
  const saveBtn = el("button", { class: "btn btn--primary btn--sm", html: `${icon("check")}<span>保存</span>` });
  resetBtn.disabled = true;
  saveBtn.disabled = true;
  savebar.append(note, el("span", { class: "grow" }), resetBtn, saveBtn);

  function setDirty(key, value) {
    if (String(values[key]) === String(value)) dirty.delete(key);
    else dirty.set(key, value);
    const count = dirty.size;
    note.textContent = count ? `${count} 项修改未保存` : "当前没有未保存的改动";
    note.classList.toggle("is-dirty", count > 0);
    saveBtn.disabled = count === 0 || saving;
    resetBtn.disabled = count === 0;
  }

  function fieldOf(key) {
    return schema.find((f) => f.key === key) || { key, label: key, type: "str", description: "" };
  }

  function control(key, value) {
    const meta = fieldOf(key);
    const type = String(meta.type || "str");
    const current = dirty.has(key) ? dirty.get(key) : value;

    if (type === "bool" || typeof meta.default === "boolean") {
      const sw = el("button", {
        class: `switch${current ? " is-on" : ""}`,
        role: "switch",
        "aria-checked": current ? "true" : "false",
        onclick: () => {
          const next = !sw.classList.contains("is-on");
          sw.classList.toggle("is-on", next);
          sw.setAttribute("aria-checked", next ? "true" : "false");
          setDirty(key, next);
        },
      });
      return sw;
    }

    if (Array.isArray(meta.choices) && meta.choices.length) {
      const select = el("select", { class: "select" });
      for (const choice of meta.choices) {
        select.append(el("option", {
          value: String(choice), text: String(choice),
          selected: String(choice) === String(current),
        }));
      }
      select.addEventListener("change", () => {
        const raw = select.value;
        const asNumber = type === "int" || type === "float" || typeof meta.default === "number";
        setDirty(key, asNumber ? Number(raw) : raw);
      });
      return select;
    }

    if (type === "int" || type === "float" || typeof meta.default === "number") {
      const input = el("input", {
        class: "input",
        type: "number",
        value: current ?? "",
        step: type === "int" ? "1" : "0.1",
        min: meta.minimum ?? undefined,
        max: meta.maximum ?? undefined,
      });
      input.addEventListener("change", () => {
        setDirty(key, type === "int" ? Number.parseInt(input.value, 10) : Number(input.value));
      });
      return input;
    }

    if (TEXTAREA_KEYS.test(key)) {
      const area = el("textarea", { class: "textarea", style: "min-height:80px" });
      area.value = current ?? "";
      area.addEventListener("input", () => setDirty(key, area.value));
      return area;
    }

    const input = el("input", {
      class: "input",
      type: SECRET_HINT.test(key) ? "password" : "text",
      value: current ?? "",
      placeholder: meta.default ? String(meta.default) : "",
    });
    input.addEventListener("input", () => setDirty(key, input.value));
    return input;
  }

  function renderGroup(key) {
    activeGroup = key;
    nav.querySelectorAll("button").forEach((b) => b.classList.toggle("is-active", b.dataset.group === key));
    scroll.innerHTML = "";
    const group = groups.find((g) => g.key === key) || groups[0];
    if (!group) return;
    const section = el("div", { class: "settings__section" });
    section.append(el("div", { class: "settings__section-title", text: group.label }));
    for (const itemKey of group.keys) {
      const meta = fieldOf(itemKey);
      const row = el("div", { class: "set-row" }, [
        el("div", { class: "set-row__text" }, [
          el("div", { class: "set-row__label", text: meta.label || itemKey }),
          el("div", { class: "set-row__desc", text: meta.description || "" }),
          meta.requires_restart ? el("div", { class: "set-row__desc", style: "color:var(--peach)", text: "修改后需重启应用" }) : null,
        ]),
        el("div", { class: "set-row__control" }, [control(itemKey, values[itemKey])]),
      ]);
      section.append(row);
    }
    scroll.append(section);
    scroll.scrollTop = 0;
  }

  function buildNav() {
    nav.querySelectorAll("button").forEach((b) => b.remove());
    groups.forEach((group, index) => {
      const button = el("button", {
        class: "settings__group",
        "data-group": group.key,
        onclick: () => renderGroup(group.key),
      }, [
        el("span", { text: group.label }),
        el("span", { class: "settings__group-index", text: String(index + 1).padStart(2, "0") }),
      ]);
      nav.append(button);
    });
    if (groups.length) renderGroup(activeGroup && groups.some((g) => g.key === activeGroup) ? activeGroup : groups[0].key);
  }

  resetBtn.addEventListener("click", () => {
    dirty.clear();
    note.textContent = "当前没有未保存的改动";
    note.classList.remove("is-dirty");
    saveBtn.disabled = true;
    resetBtn.disabled = true;
    renderGroup(activeGroup);
  });

  saveBtn.addEventListener("click", async () => {
    if (!dirty.size || saving) return;
    saving = true;
    saveBtn.disabled = true;
    saveBtn.textContent = "保存中…";
    try {
      const payload = Object.fromEntries(dirty);
      const data = await api.saveSettings(payload);
      for (const [key, value] of Object.entries(data.applied || {})) values[key] = value;
      dirty.clear();
      note.textContent = "已保存";
      note.classList.remove("is-dirty");
      toast("设置已保存");
      if (data.notes?.length) toast(data.notes[0], "info", 4200);
    } catch (error) {
      toast(`保存失败：${error.message}`, "error", 5000);
      note.textContent = "保存失败";
      note.classList.add("is-dirty");
    } finally {
      saving = false;
      saveBtn.innerHTML = `${icon("check")}<span>保存</span>`;
      saveBtn.disabled = dirty.size === 0;
    }
  });

  /* 载入 */
  scroll.append(el("div", { class: "skeleton", style: "height:70px;margin-bottom:14px" }));
  scroll.append(el("div", { class: "skeleton", style: "height:70px;margin-bottom:14px" }));
  scroll.append(el("div", { class: "skeleton", style: "height:70px" }));
  try {
    const data = await api.settings();
    values = data.values || {};
    schema = data.schema || [];
    groups = data.groups || [];
    buildNav();
  } catch (error) {
    scroll.innerHTML = "";
    scroll.append(el("div", { class: "empty" }, [
      el("div", { class: "empty__orb" }),
      el("div", { class: "empty__title", text: "设置加载失败" }),
      el("div", { class: "empty__hint", text: error.message }),
    ]));
  }
}
