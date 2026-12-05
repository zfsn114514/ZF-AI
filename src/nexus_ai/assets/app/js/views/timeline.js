/* 时间线：关系状态 + 生活事件。 */

import { api } from "../api.js";
import { state, loadCharacters, currentCharacter, selectCharacter } from "../store.js";
import { el, icon, toast, relTime } from "../ui.js";

const STAGES = ["stranger", "acquaintance", "friend", "close", "intimate"];
const STAGE_LABEL = {
  stranger: "陌生人", acquaintance: "点头之交", friend: "朋友",
  close: "挚友", intimate: "亲密", lover: "恋人", rival: "对手", enemy: "敌人",
};

export async function renderTimeline(root) {
  root.innerHTML = "";
  await loadCharacters();
  const page = el("div", { class: "page" });
  const head = el("div", { class: "page__head" }, [
    el("div", { class: "page__title" }, [
      el("div", { class: "page__eyebrow", text: "TIMELINE" }),
      el("h1", { html: "一起走过的<em>时间</em>" }),
      el("div", { class: "page__sub", text: "关系的变化、生活里的事件，都在这里沉淀。" }),
    ]),
    el("div", { class: "page__tools" }),
  ]);
  const body = el("div", { class: "page__body" });
  page.append(head, body);
  root.append(page);

  const charSelect = el("select", { class: "select", style: "width:180px;height:34px" });
  for (const character of state.characters) {
    charSelect.append(el("option", { value: character.id, text: character.name, selected: character.id === state.currentId }));
  }
  head.querySelector(".page__tools").append(charSelect);
  charSelect.addEventListener("change", () => {
    selectCharacter(charSelect.value);
    load();
  });

  if (!state.characters.length) {
    body.append(el("div", { class: "empty" }, [
      el("div", { class: "empty__orb" }),
      el("div", { class: "empty__title", text: "还没有角色" }),
      el("div", { class: "empty__hint", text: "先创建一个角色，时间线才会开始流动。" }),
    ]));
    return;
  }

  async function load() {
    const character = currentCharacter();
    if (!character) return;
    body.innerHTML = "";
    body.append(el("div", { class: "skeleton", style: "height:120px;margin-bottom:16px" }));
    let data = { events: [], relationship: {} };
    try {
      data = await api.timeline(character.id);
    } catch (error) {
      toast(`时间线加载失败：${error.message}`, "error");
    }
    body.innerHTML = "";
    const layout = el("div", { class: "timeline-layout" });
    const tl = el("div", { class: "tl" });
    const events = data.events || [];
    if (!events.length) {
      tl.append(el("div", { class: "empty", style: "padding:40px 0" }, [
        el("div", { class: "empty__orb", style: "width:56px;height:56px" }),
        el("div", { class: "empty__title", text: "时间线还是空的" }),
        el("div", { class: "empty__hint", text: "对话、日记和模拟生活都会在这里留下痕迹。" }),
      ]));
    }
    let lastDay = "";
    for (const event of events) {
      const dayKey = String(event.at || "").slice(0, 10);
      const repeated = Boolean(dayKey) && dayKey === lastDay;
      if (dayKey) lastDay = dayKey;
      const timeLabel = repeated && event.kind === "journal" ? "同日 · 又一篇" : formatTime(event.at);
      tl.append(
        el("div", { class: `tl__item tl__item--${event.kind}` }, [
          el("span", { class: "tl__dot", html: "<i></i>" }),
          el("div", { class: "tl__time", text: timeLabel }),
          el("div", { class: "tl__card" }, [
            el("div", { class: "row", style: "gap:8px" }, [
              el("div", { class: "tl__title", text: event.title || (event.kind === "journal" ? "写下了日记" : "发生了一件事") }),
              event.kind === "journal"
                ? el("span", { class: "chip chip--peach", style: "height:20px;padding:0 7px;font-size:10px", text: "日记" })
                : el("span", { class: "chip", style: "height:20px;padding:0 7px;font-size:10px", text: "生活" }),
            ]),
            event.detail ? el("div", { class: "tl__detail", text: event.detail }) : null,
          ]),
        ]),
      );
    }

    const rel = data.relationship || {};
    const affinity = Math.max(0, Math.min(1, Number(rel.affinity ?? 0)));
    const trust = Math.max(0, Math.min(1, Number(rel.trust ?? 0)));
    const stageIndex = Math.max(0, STAGES.indexOf(rel.stage));
    const side = el("div", {}, [
      el("div", { class: "side-card" }, [
        el("div", { class: "side-card__title", text: "关系" }),
        el("div", { class: "rings" }, [
          ring("好感", affinity, "var(--sky)"),
          ring("信任", trust, "var(--mint)"),
        ]),
        el("div", { class: "stage-line" }, [
          el("div", { class: "stage-line__row" }, [
            el("span", { text: "当前阶段" }),
            el("b", { text: STAGE_LABEL[rel.stage] || "陌生人" }),
          ]),
          el("div", { class: "stage-dots", html: STAGES.map((_, i) => `<i class="${i <= stageIndex ? "on" : ""}"></i>`).join("") }),
          el("div", { class: "stage-line__row" }, [
            el("span", { text: "互动次数" }),
            el("b", { text: String(rel.interactions ?? 0) }),
          ]),
          el("div", { class: "stage-line__row" }, [
            el("span", { text: "上次互动" }),
            el("b", { text: rel.last_interaction ? relTime(rel.last_interaction) : "—" }),
          ]),
        ]),
      ]),
      el("div", { class: "side-card" }, [
        el("div", { class: "side-card__title", text: "统计" }),
        el("div", { class: "kv" }, [
          kv("角色", character.name),
          kv("事件", `${events.filter((e) => e.kind === "event").length} 条`),
          kv("日记", `${events.filter((e) => e.kind === "journal").length} 篇`),
        ]),
      ]),
    ]);
    layout.append(tl, side);
    body.append(layout);
  }

  await load();
}

function ring(label, value, color) {
  const percent = Math.round(value * 100);
  const node = el("div", { class: "ring" }, [
    el("div", {
      class: "ring__body",
      style: `--p:${percent};--ring-color:${color}`,
      html: `<span class="ring__value">${percent}</span>`,
    }),
    el("span", { class: "ring__label", text: label }),
  ]);
  return node;
}

function kv(label, value) {
  return el("div", { class: "kv__row" }, [
    el("span", { text: label }),
    el("b", { text: value }),
  ]);
}

function formatTime(value) {
  if (!value) return "";
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    const [year, month, day] = value.split("-");
    return `${year} 年 ${Number(month)} 月 ${Number(day)} 日`;
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
