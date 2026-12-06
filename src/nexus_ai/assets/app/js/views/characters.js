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
          onclick: () => { color = preset; renderSwatches(); renderPreview(); renderAvatarPick(); },
        }),
      );
    }
  }

  /* 头像图片：选图 → 方形裁剪 → 保存时随角色一起提交 */
  let avatarUrl = data.avatar_url || "";
  let pendingAvatar = "";
  let avatarCleared = false;
  const avatarPreview = el("div", { class: "avatar-pick__preview" });
  const avatarFile = el("input", { type: "file", accept: "image/*", hidden: "" });
  const avatarPickBtn = el("button", { class: "btn btn--sm", type: "button" });
  const avatarClearBtn = el("button", { class: "btn btn--sm btn--ghost", type: "button", text: "移除" });
  function renderAvatarPick() {
    avatarPreview.replaceChildren(
      avatarNode(nameInput.value || "新", { url: avatarUrl, color, size: "xl" }),
    );
    avatarPickBtn.innerHTML = `${icon(avatarUrl ? "refresh" : "plus")}<span>${avatarUrl ? "更换图片" : "上传图片"}</span>`;
    avatarClearBtn.disabled = !avatarUrl;
  }
  avatarPickBtn.addEventListener("click", () => avatarFile.click());
  avatarClearBtn.addEventListener("click", () => {
    avatarUrl = "";
    pendingAvatar = "";
    avatarCleared = true;
    renderAvatarPick();
  });
  avatarFile.addEventListener("change", async () => {
    const file = avatarFile.files && avatarFile.files[0];
    avatarFile.value = "";
    if (!file) return;
    if (!/^image\//i.test(file.type)) { toast("请选择图片文件", "error"); return; }
    if (file.size > 20 * 1024 * 1024) { toast("图片太大，请换一张 20MB 以内的", "error"); return; }
    try {
      const dataUrl = await openAvatarCropper(file);
      if (!dataUrl) return;
      avatarUrl = dataUrl;
      pendingAvatar = dataUrl;
      avatarCleared = false;
      renderAvatarPick();
    } catch (error) {
      toast(error.message || "图片处理失败", "error");
    }
  });
  const preview = el("div", { class: "row", style: "gap:12px;padding:4px 0" });
  function renderPreview() {
    preview.innerHTML = "";
    preview.append(
      avatarNode(nameInput.value || "新", { url: avatarUrl, color, size: "lg" }),
      el("div", { class: "col" }, [
        el("span", { style: "font-size:16px;font-weight:600", text: nameInput.value || "新角色" }),
        el("span", { class: "faint", style: "font-size:12px", text: "角色预览" }),
      ]),
    );
  }
  nameInput.addEventListener("input", () => { renderPreview(); renderAvatarPick(); });
  renderSwatches();
  renderPreview();
  renderAvatarPick();

  body.append(
    preview,
    el("div", { class: "field" }, [
      el("span", { class: "field__label", text: "头像图片" }),
      el("div", { class: "avatar-pick" }, [
        avatarPreview,
        el("div", { class: "avatar-pick__side" }, [
          el("div", { class: "row", style: "gap:8px" }, [avatarPickBtn, avatarClearBtn, avatarFile]),
          el("div", { class: "avatar-pick__note", text: "上传后可拖动、缩放，方形框里看到的就是头像。" }),
        ]),
      ]),
    ]),
    el("div", { class: "field" }, [el("span", { class: "field__label", text: "名字" }), nameInput]),
    el("div", { class: "field" }, [el("span", { class: "field__label", text: "人格设定" }), personaInput]),
    el("div", { class: "field" }, [el("span", { class: "field__label", text: "开场白" }), greetingInput]),
    el("div", { class: "field" }, [el("span", { class: "field__label", text: "标签" }), tagsInput]),
    el("div", { class: "field" }, [el("span", { class: "field__label", text: "头像底色" }), swatches]),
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
      const result = await api.saveCharacter(
        {
          name,
          persona: personaInput.value.trim(),
          greeting: greetingInput.value.trim(),
          tags,
          avatar_color: color,
        },
        isNew ? "" : character.id,
      );
      const savedId = (result && result.character && result.character.id) || (character && character.id) || "";
      if (savedId && (pendingAvatar || avatarCleared)) {
        await api.uploadAvatar(savedId, pendingAvatar, !pendingAvatar);
      }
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

/**
 * 方形头像裁剪器：拖动平移、滚轮 / 滑块缩放，确认后导出 512×512 的 dataURL。
 * 取消 / 关闭 / Esc 返回 null。
 */
function openAvatarCropper(file) {
  return new Promise((resolve, reject) => {
    const objectUrl = URL.createObjectURL(file);
    const img = el("img", { class: "crop-stage__img", alt: "", draggable: "false" });
    const stage = el("div", { class: "crop-stage", title: "拖动图片调整位置" }, [
      img,
      el("div", { class: "crop-stage__grid", "aria-hidden": "true" }),
      el("div", { class: "crop-stage__frame", "aria-hidden": "true" }),
    ]);
    const zoomLabel = el("span", { class: "crop-zoom__value", text: "100%" });
    const zoomOut = el("button", { class: "crop-zoom__btn", type: "button", text: "−", "aria-label": "缩小" });
    const zoomIn = el("button", { class: "crop-zoom__btn", type: "button", text: "＋", "aria-label": "放大" });
    const slider = el("input", {
      class: "crop-zoom__range", type: "range", min: "1", max: "4", step: "0.01", value: "1",
      "aria-label": "缩放图片",
    });
    const body = el("div", { class: "avatar-crop" }, [
      stage,
      el("div", { class: "crop-zoom" }, [zoomOut, slider, zoomIn, zoomLabel]),
      el("p", { class: "avatar-crop__hint", text: "拖动图片选位置，滚轮或滑块缩放；方形框内就是最终头像。" }),
    ]);
    const footer = el("div", { class: "row", style: "width:100%" }, [
      el("span", { class: "faint", style: "font-size:12px", text: "导出 512 × 512" }),
      el("span", { class: "grow" }),
      el("button", { class: "btn btn--ghost", type: "button", text: "取消" }),
      el("button", { class: "btn btn--primary", type: "button", text: "确定" }),
    ]);

    let done = false;
    const finish = (value) => {
      if (done) return;
      done = true;
      URL.revokeObjectURL(objectUrl);
      resolve(value);
    };
    const sheet = openSheet({
      title: "调整头像",
      sub: "移动到合适的位置，再点确定",
      body,
      footer,
      onClose: () => finish(null),
    });
    const [cancelBtn, okBtn] = footer.querySelectorAll("button");
    cancelBtn.addEventListener("click", () => { finish(null); sheet.close(); });

    let size = 0;
    let base = 1;
    let scale = 1;
    let x = 0;
    let y = 0;

    const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

    function apply(nextScale) {
      if (!size) return;
      if (nextScale !== undefined) scale = nextScale;
      const width = img.naturalWidth * scale;
      const height = img.naturalHeight * scale;
      const maxX = Math.max(0, (width - size) / 2);
      const maxY = Math.max(0, (height - size) / 2);
      x = clamp(x, -maxX, maxX);
      y = clamp(y, -maxY, maxY);
      img.style.width = `${width}px`;
      img.style.height = `${height}px`;
      img.style.left = `${(size - width) / 2 + x}px`;
      img.style.top = `${(size - height) / 2 + y}px`;
      const ratio = scale / base;
      slider.value = ratio.toFixed(2);
      zoomLabel.textContent = `${Math.round(ratio * 100)}%`;
    }

    /* 以 anchor（舞台坐标）为不动点缩放，默认舞台中心 */
    function zoomTo(nextScale, anchor) {
      if (!size) return;
      const target = clamp(nextScale, base, base * 4);
      if (Math.abs(target - scale) < 0.0001) return;
      const ax = anchor ? anchor.x : size / 2;
      const ay = anchor ? anchor.y : size / 2;
      const cx = size / 2 + x;
      const cy = size / 2 + y;
      const nx = (ax - cx) / scale;
      const ny = (ay - cy) / scale;
      scale = target;
      x = ax - nx * scale - size / 2;
      y = ay - ny * scale - size / 2;
      apply();
    }

    let dragging = null;
    stage.addEventListener("pointerdown", (event) => {
      if (!size) return;
      dragging = { id: event.pointerId, x: event.clientX, y: event.clientY };
      stage.setPointerCapture(event.pointerId);
      stage.classList.add("is-dragging");
    });
    stage.addEventListener("pointermove", (event) => {
      if (!dragging || dragging.id !== event.pointerId) return;
      x += event.clientX - dragging.x;
      y += event.clientY - dragging.y;
      dragging.x = event.clientX;
      dragging.y = event.clientY;
      apply();
    });
    const stopDrag = (event) => {
      if (!dragging || dragging.id !== event.pointerId) return;
      dragging = null;
      stage.classList.remove("is-dragging");
      if (stage.hasPointerCapture(event.pointerId)) stage.releasePointerCapture(event.pointerId);
    };
    stage.addEventListener("pointerup", stopDrag);
    stage.addEventListener("pointercancel", stopDrag);
    stage.addEventListener("wheel", (event) => {
      if (!size) return;
      event.preventDefault();
      const rect = stage.getBoundingClientRect();
      zoomTo(scale * Math.exp(-event.deltaY * 0.0016), {
        x: event.clientX - rect.left,
        y: event.clientY - rect.top,
      });
    }, { passive: false });

    slider.addEventListener("input", () => zoomTo(base * Number(slider.value || 1)));
    zoomOut.addEventListener("click", () => zoomTo(scale / 1.15));
    zoomIn.addEventListener("click", () => zoomTo(scale * 1.15));

    okBtn.addEventListener("click", () => {
      if (!size || !img.naturalWidth) return;
      const canvas = document.createElement("canvas");
      canvas.width = 512;
      canvas.height = 512;
      const ctx = canvas.getContext("2d");
      if (!ctx) { toast("当前环境不支持画布裁剪", "error"); return; }
      const sw = size / scale;
      const sx = (img.naturalWidth * scale / 2 - size / 2 - x) / scale;
      const sy = (img.naturalHeight * scale / 2 - size / 2 - y) / scale;
      ctx.imageSmoothingEnabled = true;
      ctx.imageSmoothingQuality = "high";
      ctx.drawImage(img, sx, sy, sw, sw, 0, 0, 512, 512);
      const dataUrl = canvas.toDataURL("image/jpeg", 0.92);
      finish(dataUrl);
      sheet.close();
    });

    img.addEventListener("load", () => {
      size = stage.clientWidth || 0;
      if (!size) { reject(new Error("裁剪区域没有初始化")); sheet.close(); return; }
      base = Math.max(size / img.naturalWidth, size / img.naturalHeight);
      scale = base;
      x = 0;
      y = 0;
      apply();
    });
    img.addEventListener("error", () => {
      toast("图片加载失败，换一张试试", "error");
      sheet.close();
    });
    img.src = objectUrl;
  });
}
