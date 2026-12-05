/* 记忆视图：长期记忆卡片，可搜索、编辑、删除。 */

import { api } from "../api.js";
import { state, loadCharacters, currentCharacter, selectCharacter } from "../store.js";
import { el, icon, toast, openSheet, confirmSheet, debounce, relTime } from "../ui.js";

const KINDS = {
  fact: "事实",
  preference: "偏好",
  event: "事件",
  relationship: "关系",
};

export async function renderMemories(root) {
  root.innerHTML = "";
  await loadCharacters();
  let keyword = "";
  let kind = "";
  let rows = [];
  let stats = {};

  const page = el("div", { class: "page" });
  const head = el("div", { class: "page__head" }, [
    el("div", { class: "page__title" }, [
      el("div", { class: "page__eyebrow", text: "MEMORY" }),
      el("h1", { html: "它记住的<em>事</em>" }),
      el("div", { class: "page__sub", text: "事实、偏好、约定与关系——都会被带进下一次对话。" }),
    ]),
    el("div", { class: "page__tools" }),
  ]);
  const body = el("div", { class: "page__body" });
  const toolbar = el("div", { class: "toolbar" });
  const grid = el("div", { class: "mem-grid" });
  body.append(toolbar, grid);
  page.append(head, body);
  root.append(page);

  /* 角色选择 */
  const charSelect = el("select", { class: "select", style: "width:170px;height:34px" });
  for (const character of state.characters) {
    charSelect.append(el("option", { value: character.id, text: character.name, selected: character.id === state.currentId }));
  }
  charSelect.addEventListener("change", () => {
    selectCharacter(charSelect.value);
    load();
  });

  const search = el("div", { class: "searchbox" }, [
    el("span", { html: icon("search") }),
    el("input", { type: "search", placeholder: "搜索记忆…" }),
  ]);
  search.querySelector("input").addEventListener(
    "input",
    debounce((event) => { keyword = event.target.value.trim(); load(); }, 260),
  );

  const seg = el("div", { class: "seg" });
  const kinds = [["", "全部"], ...Object.entries(KINDS)];
  for (const [value, label] of kinds) {
    const button = el("button", { text: label, class: value === kind ? "is-on" : "" });
    button.addEventListener("click", () => {
      kind = value;
      seg.querySelectorAll("button").forEach((b) => b.classList.toggle("is-on", b === button));
      render();
    });
    seg.append(button);
  }

  const addBtn = el("button", {
    class: "btn btn--primary btn--sm",
    html: `${icon("plus")}<span>添加记忆</span>`,
    onclick: () => openEditor(null),
  });

  toolbar.append(charSelect, search, seg, el("span", { class: "grow" }), addBtn);

  async function load() {
    const character = currentCharacter();
    if (!character) return;
    grid.innerHTML = "";
    for (let i = 0; i < 6; i += 1) grid.append(el("div", { class: "skeleton", style: "height:110px" }));
    try {
      const data = await api.memories(character.id, keyword);
      rows = data.memories || [];
      stats = data.stats || {};
    } catch (error) {
      rows = [];
      toast(`记忆加载失败：${error.message}`, "error");
    }
    render();
  }

  function render() {
    grid.innerHTML = "";
    const filtered = kind ? rows.filter((m) => m.kind === kind) : rows;
    const countNode = head.querySelector(".page__tools");
    countNode.innerHTML = "";
    const total = stats.total ?? rows.length;
    countNode.append(el("span", { class: "chip chip--accent", text: `${total} 条记忆` }));
    if (filtered.length !== total) {
      countNode.append(el("span", { class: "chip", text: `筛选出 ${filtered.length} 条` }));
    }
    if (!filtered.length) {
      grid.style.display = "block";
      grid.append(
        el("div", { class: "empty" }, [
          el("div", { class: "empty__orb" }),
          el("div", { class: "empty__title", text: keyword ? "没有匹配的记忆" : "还没有记忆" }),
          el("div", { class: "empty__hint", text: keyword ? "换个词试试" : "聊几轮后会自动提炼，也可以手动添加。" }),
          keyword ? null : el("button", { class: "btn btn--primary", text: "添加第一条", onclick: () => openEditor(null) }),
        ]),
      );
      return;
    }
    grid.style.display = "";
    for (const memory of filtered) grid.append(card(memory));
  }

  function card(memory) {
    const bars = Math.max(1, Math.round(memory.importance * 5));
    const node = el("div", { class: `mem mem--${memory.kind}` }, [
      el("div", { class: "mem__head" }, [
        el("span", { class: "mem__kind", text: KINDS[memory.kind] || memory.kind }),
        memory.source === "extracted" ? el("span", { class: "chip", style: "height:20px;padding:0 7px;font-size:10px", text: "自动提炼" }) : null,
        el("span", { class: "mem__time", text: relTime(memory.updated_at || memory.created_at) }),
      ]),
      el("div", { class: "mem__text", text: memory.content }),
      el("div", { class: "mem__foot" }, [
        el("span", { class: "imp" }, [
          el("span", { text: "重要度" }),
          el("span", { class: "imp__bars", html: Array.from({ length: 5 }, (_, i) => `<i class="${i < bars ? "on" : ""}"></i>`).join("") }),
        ]),
        el("span", { class: "mem__ops" }, [
          el("button", { class: "icon-btn", html: icon("edit"), title: "编辑", onclick: () => openEditor(memory) }),
          el("button", {
            class: "icon-btn icon-btn--danger",
            html: icon("trash"),
            title: "删除",
            onclick: async () => {
              const ok = await confirmSheet({ title: "删除记忆", message: "这条记忆会从之后的所有对话里消失。", confirmText: "删除", danger: true });
              if (!ok) return;
              try {
                await api.deleteMemory(memory.id);
                rows = rows.filter((m) => m.id !== memory.id);
                render();
                toast("已删除");
              } catch (error) { toast(error.message, "error"); }
            },
          }),
        ]),
      ]),
    ]);
    return node;
  }

  function openEditor(memory) {
    const character = currentCharacter();
    if (!character) { toast("先创建一个角色", "info"); return; }
    const content = el("textarea", {
      class: "textarea", style: "min-height:120px",
      placeholder: "比如：他喜欢在凌晨写代码，喝冰美式。",
    });
    content.value = memory?.content || "";
    const kindSelect = el("select", { class: "select" });
    for (const [value, label] of Object.entries(KINDS)) {
      kindSelect.append(el("option", { value, text: label, selected: memory?.kind === value }));
    }
    const range = el("input", {
      type: "range", min: "0", max: "1", step: "0.1",
      value: String(memory?.importance ?? 0.5),
      style: "width:100%;accent-color:#7cb2ff",
    });
    const rangeLabel = el("span", { class: "faint", style: "font-size:12px", text: `重要性 ${Number(range.value).toFixed(1)}` });
    range.addEventListener("input", () => { rangeLabel.textContent = `重要性 ${Number(range.value).toFixed(1)}`; });

    const body = el("div", { class: "col", style: "gap:16px" }, [
      el("div", { class: "field" }, [el("span", { class: "field__label", text: "内容" }), content]),
      el("div", { class: "row", style: "gap:14px" }, [
        el("div", { class: "field", style: "width:160px" }, [el("span", { class: "field__label", text: "类型" }), kindSelect]),
        el("div", { class: "field grow" }, [el("span", { class: "field__label", text: "重要度" }), range, rangeLabel]),
      ]),
    ]);
    const footer = el("div", { class: "row", style: "width:100%;justify-content:flex-end" }, [
      el("button", { class: "btn btn--ghost", text: "取消" }),
      el("button", { class: "btn btn--primary", text: memory ? "保存" : "添加" }),
    ]);
    const sheet = openSheet({ title: memory ? "编辑记忆" : "添加记忆", sub: character.name, body, footer, wide: true });
    const [cancel, save] = footer.querySelectorAll("button");
    cancel.addEventListener("click", () => sheet.close());
    save.addEventListener("click", async () => {
      const text = content.value.trim();
      if (!text) { toast("内容不能为空", "error"); return; }
      save.disabled = true;
      const payload = { content: text, kind: kindSelect.value, importance: Number(range.value) };
      try {
        if (memory) await api.updateMemory(memory.id, payload);
        else await api.addMemory({ character_id: character.id, ...payload });
        toast(memory ? "已保存" : "已添加");
        sheet.close();
        load();
      } catch (error) {
        toast(error.message, "error");
      } finally {
        save.disabled = false;
      }
    });
    setTimeout(() => content.focus(), 60);
  }

  if (!state.characters.length) {
    body.innerHTML = "";
    body.append(el("div", { class: "empty" }, [
      el("div", { class: "empty__orb" }),
      el("div", { class: "empty__title", text: "还没有角色" }),
      el("div", { class: "empty__hint", text: "记忆属于角色，先创建一个角色。" }),
      el("button", { class: "btn btn--primary", text: "去创建", onclick: () => { location.hash = "#/characters"; } }),
    ]));
    return;
  }
  await load();
}
