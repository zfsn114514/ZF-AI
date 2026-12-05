/* 日记视图：左侧日期索引 + 右侧纸张阅读。 */

import { api } from "../api.js";
import { state, loadCharacters, currentCharacter, selectCharacter } from "../store.js";
import { el, icon, toast, openSheet, confirmSheet, escapeHtml } from "../ui.js";

const MOOD = {
  happy: { label: "愉快", cls: "chip--peach" },
  calm: { label: "平静", cls: "" },
  low: { label: "低落", cls: "chip--rose" },
};

const WEEK = ["日", "一", "二", "三", "四", "五", "六"];

export async function renderJournal(root) {
  root.innerHTML = "";
  await loadCharacters();
  let entries = [];
  let activeId = "";

  const page = el("div", { class: "journal" });

  /* ---- 左列 ---- */
  const side = el("aside", { class: "journal__side" });
  const sideHead = el("div", { class: "journal__side-head" });
  const titleRow = el("div", { class: "row" }, [
    el("h2", { text: "日记", style: "flex:1" }),
    el("button", {
      class: "btn btn--sm btn--icon",
      html: icon("plus"),
      title: "补写一篇",
      onclick: () => openComposer(),
    }),
  ]);
  const charSelect = el("select", { class: "select", style: "height:36px" });
  sideHead.append(
    titleRow,
    el("p", { text: "角色用第一人称写下的生活片段。" }),
    charSelect,
  );
  const list = el("div", { class: "journal__list" });
  side.append(sideHead, list);

  /* ---- 右列 ---- */
  const main = el("section", { class: "journal__main" });
  const mainHead = el("div", { class: "journal__main-head" });
  const paperWrap = el("div", { class: "paper-wrap" });
  main.append(mainHead, paperWrap);
  page.append(side, main);
  root.append(page);

  function fillSelect() {
    charSelect.innerHTML = "";
    for (const character of state.characters) {
      charSelect.append(
        el("option", { value: character.id, text: character.name, selected: character.id === state.currentId }),
      );
    }
  }
  charSelect.addEventListener("change", () => {
    selectCharacter(charSelect.value);
    load();
  });

  async function load() {
    const character = currentCharacter();
    if (!character) {
      list.innerHTML = "";
      paperWrap.innerHTML = "";
      paperWrap.append(emptyBlock("还没有角色", "先创建一个角色，它才会开始写日记。"));
      mainHead.innerHTML = "";
      return;
    }
    list.innerHTML = "";
    for (let i = 0; i < 6; i += 1) {
      list.append(el("div", { class: "skeleton", style: "height:58px;margin:4px 8px" }));
    }
    try {
      const data = await api.journal(character.id, 90);
      entries = data.entries || [];
    } catch (error) {
      entries = [];
      toast(`日记加载失败：${error.message}`, "error");
    }
    activeId = entries[0]?.id || "";
    renderList();
    renderPaper();
  }

  function renderList() {
    list.innerHTML = "";
    if (!entries.length) {
      list.append(
        el("div", { class: "empty", style: "padding:36px 12px" }, [
          el("div", { class: "empty__orb", style: "width:46px;height:46px" }),
          el("div", { class: "empty__title", text: "还没有日记" }),
          el("div", { class: "empty__hint", text: "聊过几轮之后，它会自己写。" }),
        ]),
      );
      return;
    }
    let lastDate = "";
    for (const entry of entries) {
      const date = parseDate(entry.date);
      const sameDay = entry.date === lastDate;
      lastDate = entry.date;
      const dayLabel = sameDay
        ? "同日补记"
        : date
          ? `${date.getMonth() + 1}月${date.getDate()}日 · 周${WEEK[date.getDay()]}`
          : entry.date;
      const node = el("button", { class: `journal-item${entry.id === activeId ? " is-active" : ""}${sameDay ? " is-same-day" : ""}` }, [
        el("span", { class: "journal-item__date" }, [
          el("span", {
            class: `journal-item__day${sameDay ? " journal-item__day--same" : ""}`,
            text: sameDay ? "·" : date ? String(date.getDate()).padStart(2, "0") : "·",
          }),
          el("span", { class: "journal-item__mon", text: sameDay ? "" : date ? `${date.getMonth() + 1}月` : "" }),
        ]),
        el("span", { class: "journal-item__body" }, [
          el("span", { class: "row", style: "gap:6px" }, [
            el("span", { style: "font-size:12px;color:var(--text-2)", text: dayLabel }),
            el("span", { class: `chip ${MOOD[entry.mood]?.cls || ""}`, style: "height:20px;padding:0 7px;font-size:10px", text: MOOD[entry.mood]?.label || "平静" }),
          ]),
          el("span", { class: "journal-item__excerpt", text: (entry.content || "").replace(/\s+/g, " ") }),
        ]),
      ]);
      node.addEventListener("click", () => {
        activeId = entry.id;
        renderList();
        renderPaper();
      });
      list.append(node);
    }
  }

  function renderPaper() {
    mainHead.innerHTML = "";
    paperWrap.innerHTML = "";
    const entry = entries.find((e) => e.id === activeId);
    const character = currentCharacter();
    if (!entry || !character) {
      paperWrap.append(emptyBlock("还没有日记", "点左上角的 + 可以补写一篇。"));
      return;
    }
    const date = parseDate(entry.date);
    mainHead.append(
      el("span", { class: "chip chip--accent", text: entry.source === "manual" ? "补写" : "自动生成" }),
      el("span", { class: "muted", style: "font-size:12px", text: date ? `${date.getFullYear()} 年 ${date.getMonth() + 1} 月 ${date.getDate()} 日` : entry.date }),
      el("span", { class: "grow" }),
      el("button", {
        class: "btn btn--sm btn--icon",
        html: icon("trash"),
        title: "删除这篇日记",
        onclick: async () => {
          const ok = await confirmSheet({
            title: "删除日记",
            message: "删除后无法恢复，确定吗？",
            confirmText: "删除",
            danger: true,
          });
          if (!ok) return;
          try {
            await api.deleteJournal(entry.id);
            entries = entries.filter((e) => e.id !== entry.id);
            activeId = entries[0]?.id || "";
            renderList();
            renderPaper();
            toast("已删除");
          } catch (error) {
            toast(error.message, "error");
          }
        },
      }),
    );

    paperWrap.append(
      el("article", { class: "paper" }, [
        el("div", { class: "paper__meta" }, [
          el("div", { class: "paper__date" }, [
            el("b", { text: date ? `${date.getMonth() + 1} 月 ${date.getDate()} 日` : entry.date }),
            el("span", { text: date ? `${date.getFullYear()} · 周${WEEK[date.getDay()]}` : "" }),
          ]),
          el("span", { class: "grow" }),
          el("span", { class: `chip ${MOOD[entry.mood]?.cls || ""}`, text: MOOD[entry.mood]?.label || "平静" }),
        ]),
        el("div", { class: "paper__body", text: entry.content || "" }),
        el("div", { class: "paper__foot" }, [
          el("span", { html: icon("quote"), style: "width:14px;display:inline-flex" }),
          el("span", { text: "第一人称手记" }),
          el("span", { class: "paper__sign", text: `—— ${character.name}` }),
        ]),
      ]),
    );
  }

  function openComposer() {
    const character = currentCharacter();
    if (!character) { toast("先创建一个角色", "info"); return; }
    const textarea = el("textarea", {
      class: "textarea",
      style: "min-height:220px;font-family:var(--serif);line-height:1.9",
      placeholder: `以 ${character.name} 的口吻，写下今天。`,
    });
    const footer = el("div", { class: "row", style: "width:100%;justify-content:flex-end" }, [
      el("button", { class: "btn btn--ghost", text: "取消" }),
      el("button", { class: "btn btn--primary", text: "写入日记" }),
    ]);
    const sheet = openSheet({
      title: "补写日记",
      sub: `为 ${character.name} 写一篇`,
      body: textarea,
      footer,
      wide: true,
    });
    const [cancel, save] = footer.querySelectorAll("button");
    cancel.addEventListener("click", () => sheet.close());
    save.addEventListener("click", async () => {
      const content = textarea.value.trim();
      if (!content) { toast("内容不能为空", "error"); return; }
      save.disabled = true;
      try {
        await api.addJournal(character.id, content);
        toast("已写入");
        sheet.close();
        load();
      } catch (error) {
        toast(error.message, "error");
      } finally {
        save.disabled = false;
      }
    });
    setTimeout(() => textarea.focus(), 60);
  }

  fillSelect();
  await load();

  const unsub = (await import("../store.js")).subscribe((type) => {
    if (type === "characters") fillSelect();
  });
  return unsub;
}

function parseDate(text) {
  if (!text) return null;
  const match = String(text).match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!match) {
    const date = new Date(text);
    return Number.isNaN(date.getTime()) ? null : date;
  }
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
}

function emptyBlock(title, hint) {
  return el("div", { class: "empty" }, [
    el("div", { class: "empty__orb" }),
    el("div", { class: "empty__title", text: title }),
    el("div", { class: "empty__hint", text: hint }),
  ]);
}
