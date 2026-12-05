/* 角色视图：卡片墙 + 编辑面板。 */

import { api } from "../api.js";
import { state, loadCharacters, selectCharacter } from "../store.js";
import {
  el, icon, avatarHtml, avatarNode, gradientFor, escapeHtml, toast, openSheet, confirmSheet, relTime,
} from "../ui.js";

const STAGE = {
  stranger: "陌生人", acquaintance: "点头之交", friend: "朋友", close: "挚友",
  intimate: "亲密", lover: "恋人", rival: "对手", enemy: "敌人",
};

const PALETTE = [
  "linear-gradient(135deg,#6ee7c7,#3b82f6)",
  "linear-gradient(135deg,#7cb2ff,#b28dff)",
  "linear-gradient(135deg,#ffb27a,#ff8fa3)",
  "linear-gradient(135deg,#b28dff,#ff8fa3)",
  "linear-gradient(135deg,#60a5fa,#22d3ee)",
  "linear-gradient(135deg,#f0abfc,#818cf8)",
  "linear-gradient(135deg,#fbbf24,#fb7185)",
  "linear-gradient(135deg,#6ee7b7,#a3e635)",
];

export async function renderCharacters(root) {
  root.innerHTML = "";
  await loadCharacters({ force: true });

  const page = el("div", { class: "page" });
  const head = el("div", { class: "page__head" }, [
    el("div", { class: "page__title" }, [
      el("div", { class: "page__eyebrow", text: "CHARACTERS" }),
      el("h1", { html: "你的<em>角色</em>" }),
      el("div", { class: "page__sub", text: "每个角色都有自己的语气、记忆与生活。" }),
    ]),
    el("div", { class: "page__tools" }, [
      el("button", {
        class: "btn btn--primary",
        html: `${icon("plus")}<span>新建角色</span>`,
        onclick: () => openEditor(null, refresh),
      }),
    ]),
  ]);
  const body = el("div", { class: "page__body" });
  const grid = el("div", { class: "cards" });
  body.append(grid);
  page.append(head, body);
  root.append(page);

  function refresh() {
    renderCharacters(root);
  }

  function card(character) {
    const rel = character.relationship || {};
    const affinity = Math.max(0, Math.min(1, Number(rel.affinity ?? 0)));
    const node = el("button", { class: "char-card" }, [
      el("div", { class: "char-card__cover" }, [
        el("div", {
          class: "char-card__cover-glow",
          style: `background:${character.avatar_color || gradientFor(character.name)}`,
        }),
      ]),
      el("div", { class: "char-card__body" }, [
        el("div", { class: "char-card__name" }, [
          el("span", { text: character.name }),
          rel.stage ? el("span", { class: "chip chip--accent", text: STAGE[rel.stage] || rel.stage }) : null,
        ]),
        el("div", {
          class: "char-card__persona",
          text: character.persona || "还没有写人格设定。",
        }),
        el("div", { class: "char-card__tags" }, [
          ...(character.tags || []).slice(0, 3).map((tag) => el("span", { class: "chip", text: tag })),
          character.model_id ? el("span", { class: "chip", text: character.model_id.split("/").pop() }) : null,
        ]),
        el("div", { class: "char-card__stats" }, [
          el("span", { html: `<b>${character.stats?.messages ?? 0}</b>消息` }),
          el("span", { html: `<b>${character.stats?.memories ?? 0}</b>记忆` }),
          el("span", { html: `<b>${character.stats?.journals ?? 0}</b>日记` }),
          el("span", { class: "affinity", title: `好感 ${Math.round(affinity * 100)}%` }, [
            el("span", { class: "affinity__label", text: `好感 ${Math.round(affinity * 100)}%` }),
            el("span", { class: "affinity__track" }, [
              el("span", { class: "affinity__fill", style: `width:${Math.round(affinity * 100)}%` }),
            ]),
          ]),
        ]),
      ]),
    ]);
    node.prepend(
      el("span", {
        class: "char-card__avatar",
        html: avatarHtml(character.name, {
          url: character.avatar_url,
          color: character.avatar_color,
          size: "lg",
        }),
      }),
    );
    node.addEventListener("click", () => openDetail(character, refresh));
    return node;
  }

  for (const character of state.characters) grid.append(card(character));
  grid.append(
    el("button", { class: "char-card char-card--new", onclick: () => openEditor(null, refresh) }, [
      el("div", { class: "col" }, [
        el("div", { class: "plus-orb", html: icon("plus") }),
        el("span", { text: "创造一个新角色" }),
        el("span", { class: "faint", style: "font-size:12px", text: "给它名字、语气和一段往事" }),
      ]),
    ]),
  );

  if (!state.characters.length) {
    body.innerHTML = "";
    body.append(
      el("div", { class: "empty" }, [
        el("div", { class: "empty__orb" }),
        el("div", { class: "empty__title", text: "还没有角色" }),
        el("div", { class: "empty__hint", text: "创建第一个角色，它会有自己的记忆、日记和情绪。" }),
        el("button", { class: "btn btn--primary", text: "新建角色", onclick: () => openEditor(null, refresh) }),
      ]),
    );
  }
}

function openDetail(character, refresh) {
  const body = el("div", { class: "col", style: "gap:18px" }, [
    el("div", { class: "hero" }, [
      el("span", {
        html: avatarHtml(character.name, {
          url: character.avatar_url, color: character.avatar_color, size: "xl",
        }),
      }),
      el("div", { class: "hero__info" }, [
        el("div", { class: "hero__name", text: character.name }),
        el("div", { class: "hero__tags" }, [
          ...(character.tags || []).map((tag) => el("span", { class: "chip", text: tag })),
          character.relationship?.stage
            ? el("span", { class: "chip chip--accent", text: STAGE[character.relationship.stage] || character.relationship.stage })
            : null,
        ]),
        el("div", { class: "muted", style: "font-size:12px", text: character.model_id || "使用全局默认模型" }),
      ]),
    ]),
    el("div", { class: "row", style: "gap:24px;padding:0 4px" }, [
      stat("消息", character.stats?.messages ?? 0),
      stat("记忆", character.stats?.memories ?? 0),
      stat("日记", character.stats?.journals ?? 0),
      stat("互动", character.relationship?.interactions ?? 0),
    ]),
    el("div", { class: "field" }, [
      el("span", { class: "field__label", text: "人格设定" }),
      el("div", {
        class: "muted",
        style: "font-size:13px;line-height:1.8;white-space:pre-wrap;max-height:220px;overflow:auto;padding:12px 14px;border-radius:12px;background:rgba(255,255,255,.03);border:1px solid var(--line)",
        text: character.persona || "（空）",
      }),
    ]),
    el("div", { class: "field" }, [
      el("span", { class: "field__label", text: "开场白" }),
      el("div", { class: "muted", style: "font-size:13px", text: character.greeting || "（空）" }),
    ]),
  ]);

  const footer = el("div", { class: "row", style: "width:100%" });
  const del = el("button", { class: "btn btn--danger btn--sm", html: `${icon("trash")}<span>删除</span>` });
  const chat = el("button", { class: "btn btn--sm", text: "去聊天" });
  const edit = el("button", { class: "btn btn--primary btn--sm", html: `${icon("edit")}<span>编辑</span>` });
  footer.append(del, el("span", { class: "grow" }), chat, edit);

  const sheet = openSheet({ title: character.name, sub: "角色档案", body, footer, wide: true });
  chat.addEventListener("click", () => {
    selectCharacter(character.id);
    sheet.close();
    location.hash = "#/chat";
  });
  edit.addEventListener("click", () => {
    sheet.close();
    openEditor(character, refresh);
  });
  del.addEventListener("click", async () => {
    const ok = await confirmSheet({
      title: "删除角色",
      message: `确定删除「${character.name}」吗？它的聊天记录、记忆与日记不会再显示。`,
      confirmText: "删除",
      danger: true,
    });
    if (!ok) return;
    try {
      await api.deleteCharacter(character.id);
      toast("角色已删除");
      sheet.close();
      refresh();
    } catch (error) {
      toast(error.message, "error");
    }
  });
}

function stat(label, value) {
  return el("div", { class: "col", style: "gap:2px" }, [
    el("span", { style: "font-size:20px;font-weight:600;font-variant-numeric:tabular-nums", text: String(value) }),
    el("span", { class: "faint", style: "font-size:11px", text: label }),
  ]);
}

function openEditor(character, refresh) {
  const isNew = !character;
  const data = character || {
    name: "", persona: "", greeting: "", tags: [], avatar_color: PALETTE[0],
  };
  const body = el("div", { class: "col", style: "gap:16px" });
  const nameInput = el("input", {
    class: "input", value: data.name, placeholder: "比如：小满", maxlength: "24",
  });
  const greetingInput = el("textarea", {
    class: "textarea", style: "min-height:70px", placeholder: "第一次见面时说的话",
  });
  greetingInput.value = data.greeting || "";
  const personaInput = el("textarea", {
    class: "textarea", style: "min-height:140px",
    placeholder: "它是谁？说话什么风格？在意什么、讨厌什么？\n例：外表冷淡的旧书店店主，说话简短，喜欢在句尾加「罢了」。",
  });
  personaInput.value = data.persona || "";
  const tagsInput = el("input", {
    class: "input", value: (data.tags || []).join("，"), placeholder: "用逗号分隔，比如：温柔，书店，慢热",
  });

  let color = data.avatar_color || PALETTE[0];
  const swatches = el("div", { class: "row", style: "gap:8px;flex-wrap:wrap" });
  function renderSwatches() {
    swatches.innerHTML = "";
    for (const preset of PALETTE) {
      swatches.append(
        el("button", {
          class: "icon-btn",
          style: `width:30px;height:30px;border-radius:50%;background:${preset};box-shadow:${preset === color ? "0 0 0 2px #0b0e14, 0 0 0 3px rgba(255,255,255,.5)" : "none"}`,
          onclick: () => { color = preset; renderSwatches(); preview(); },
        }),
      );
    }
  }
  const preview = el("div", { class: "row", style: "gap:12px;padding:4px 0" });
  function renderPreview() {
    preview.innerHTML = "";
    preview.append(
      avatarNode(nameInput.value || "新", { color, size: "lg" }),
      el("div", { class: "col" }, [
        el("span", { style: "font-size:16px;font-weight:600", text: nameInput.value || "新角色" }),
        el("span", { class: "faint", style: "font-size:12px", text: "角色预览" }),
      ]),
    );
  }
  nameInput.addEventListener("input", renderPreview);
  renderSwatches();
  renderPreview();

  body.append(
    preview,
    el("div", { class: "field" }, [el("span", { class: "field__label", text: "名字" }), nameInput]),
    el("div", { class: "field" }, [el("span", { class: "field__label", text: "人格设定" }), personaInput]),
    el("div", { class: "field" }, [el("span", { class: "field__label", text: "开场白" }), greetingInput]),
    el("div", { class: "field" }, [el("span", { class: "field__label", text: "标签" }), tagsInput]),
    el("div", { class: "field" }, [el("span", { class: "field__label", text: "头像颜色" }), swatches]),
  );

  const footer = el("div", { class: "row", style: "width:100%;justify-content:flex-end" }, [
    el("button", { class: "btn btn--ghost", text: "取消" }),
    el("button", { class: `btn btn--primary`, text: isNew ? "创建角色" : "保存" }),
  ]);
  const sheet = openSheet({
    title: isNew ? "新建角色" : `编辑 ${data.name}`,
    sub: isNew ? "一段设定，就是一个人" : "",
    body,
    footer,
    wide: true,
  });
  const [cancelBtn, saveBtn] = footer.querySelectorAll("button");
  cancelBtn.addEventListener("click", () => sheet.close());
  saveBtn.addEventListener("click", async () => {
    const name = nameInput.value.trim();
    if (!name) { toast("先给角色起个名字", "error"); nameInput.focus(); return; }
    const tags = tagsInput.value.split(/[，,、\s]+/).map((t) => t.trim()).filter(Boolean).slice(0, 8);
    saveBtn.disabled = true;
    try {
      await api.saveCharacter(
        {
          name,
          persona: personaInput.value.trim(),
          greeting: greetingInput.value.trim(),
          tags,
          avatar_color: color,
        },
        isNew ? "" : character.id,
      );
      toast(isNew ? "角色已创建" : "已保存");
      sheet.close();
      refresh();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      saveBtn.disabled = false;
    }
  });
  setTimeout(() => nameInput.focus(), 60);
}
