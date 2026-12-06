/* ZF AI · 网页端
 * 与桌面端共用同一份角色、历史与语音；这一层只负责界面。
 * 头像、朗读、语音输入、实时语音都走本机后端。
 */
(() => {
  "use strict";

  /* ------------------------------------------------------------------ 工具 */
  const $ = (id) => document.getElementById(id);
  const pad = (n) => String(n).padStart(2, "0");
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const GRADS = [
    "linear-gradient(135deg,#7cb2ff,#b28dff)",
    "linear-gradient(135deg,#6ee7c7,#7cb2ff)",
    "linear-gradient(135deg,#ffb27a,#ff8fa3)",
    "linear-gradient(135deg,#b28dff,#ff8fa3)",
    "linear-gradient(135deg,#8fd3b6,#6ee7c7)",
    "linear-gradient(135deg,#f2a2c0,#b28dff)",
  ];
  const SWATCHES = [
    "linear-gradient(135deg,#7cb2ff,#b28dff)",
    "linear-gradient(135deg,#6ee7c7,#7cb2ff)",
    "linear-gradient(135deg,#ffb27a,#ff8fa3)",
    "#7cb2ff", "#b28dff", "#6ee7c7", "#ffb27a", "#ff8fa3", "#8fd3b6", "#f2a2c0", "#e0a46e",
  ];

  function hashOf(text) {
    let h = 0;
    for (const ch of String(text || "")) h = (h * 31 + ch.codePointAt(0)) >>> 0;
    return h;
  }
  const gradientFor = (name) => GRADS[hashOf(name) % GRADS.length];
  const initial = (name) => (String(name || "?").trim()[0] || "?");
  const escapeHtml = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function parseTs(raw) {
    if (!raw) return null;
    const text = String(raw).trim().replace(" ", "T");
    const date = new Date(text);
    return Number.isNaN(date.getTime()) ? null : date;
  }
  function clockText(raw) {
    const date = parseTs(raw);
    if (!date) return "";
    const now = new Date();
    const sameDay = date.toDateString() === now.toDateString();
    return sameDay ? `${pad(date.getHours())}:${pad(date.getMinutes())}` : `${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  }
  function dayText(raw) {
    const date = parseTs(raw);
    if (!date) return "";
    const now = new Date();
    if (date.toDateString() === now.toDateString()) return "今天";
    const yesterday = new Date(now.getTime() - 86400000);
    if (date.toDateString() === yesterday.toDateString()) return "昨天";
    return `${date.getFullYear()} 年 ${date.getMonth() + 1} 月 ${date.getDate()} 日`;
  }
  const nowIso = () => new Date().toISOString();

  //: 人设大多是 JSON（background / personality / traits），列表里只取一段可读文字
  function personaText(character) {
    const raw = String((character && character.persona) || "").trim();
    if (!raw) return "";
    if (raw.startsWith("{")) {
      try {
        const data = JSON.parse(raw);
        const text = [data.background, data.personality, data.traits, data.style]
          .filter((part) => typeof part === "string" && part.trim())
          .join(" ");
        if (text.trim()) return text.replace(/\s+/g, " ").trim();
      } catch (_) {
        //: 人设 JSON 有时带裸换行、解析不了，按文本清洗一遍
        return raw
          .replace(/\\n/g, " ")
          .replace(/[{}"]/g, " ")
          .replace(/\b[a-zA-Z_]{3,}\s*[:：]/g, " ")
          .replace(/\s+/g, " ")
          .trim();
      }
    }
    return raw.replace(/\s+/g, " ").trim();
  }

  const ICONS = {
    menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/>',
    phone: '<path d="M6.5 4h3l1.5 4-2 1.5a11 11 0 0 0 5.5 5.5L16 13l4 1.5v3a2 2 0 0 1-2.2 2A15 15 0 0 1 4.5 6.2 2 2 0 0 1 6.5 4Z"/>',
    mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>',
    smile: '<circle cx="12" cy="12" r="9"/><path d="M8.5 14.5a4.5 4.5 0 0 0 7 0"/><path d="M9 9.5h.01M15 9.5h.01"/>',
    send: '<path d="M4.5 12 20 4.5 14.5 20l-3-6.5-7-1.5Z"/>',
    stop: '<rect x="6" y="6" width="12" height="12" rx="3"/>',
    speaker: '<path d="M11 5 6.5 9H4v6h2.5L11 19V5Z"/><path d="M15 9.5a4 4 0 0 1 0 5"/><path d="M17.5 7a7.5 7.5 0 0 1 0 10"/>',
    close: '<path d="M6 6l12 12M18 6 6 18"/>',
    down: '<path d="M6 10l6 6 6-6"/>',
    check: '<path d="M5 12.5 10 17l9-10"/>',
    group: '<circle cx="9" cy="8" r="3"/><path d="M3.5 19a5.5 5.5 0 0 1 11 0"/><path d="M16 6.8a3 3 0 0 1 0 5.4"/><path d="M17.4 14.4a5 5 0 0 1 3.1 4.6"/>',
    gear: '<circle cx="12" cy="12" r="3"/><path d="M12 3v2.2M12 18.8V21M4.2 7.5l1.9 1.1M17.9 15.4l1.9 1.1M4.2 16.5l1.9-1.1M17.9 8.6l1.9-1.1"/>',
  };
  const icon = (name) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;

  /* ------------------------------------------------------------------ 状态 */
  const params = new URLSearchParams(location.search);
  let token = params.get("token") || localStorage.getItem("nexus.web.token") || "";
  if (params.get("token")) localStorage.setItem("nexus.web.token", token);

  const state = {
    characters: [],
    groups: [],
    currentId: "",
    currentGroupId: "",
    messages: new Map(), // characterId → [message]
    groupMessages: new Map(), // groupId → [message]
    memes: [],
    filter: "",
    busy: false,
    controller: null,
    followBottom: true,
    audio: null,
    audioUrl: "",
    playingId: "",
    speech: null,
    ttsCache: new Map(),
    recording: null,
    voiceTimer: null,
    voicePolling: false,
    voiceAlive: false,
    profile: null,
    avatarDirty: null,
    charTip: "",
  };

  const els = {
    threads: $("threads"),
    stream: $("stream"),
    messages: $("messages"),
    input: $("input"),
    send: $("send-btn"),
    mic: $("mic-btn"),
    headAvatar: $("head-avatar"),
    headName: $("head-name"),
    headSub: $("head-sub"),
    statusDot: $("status-dot"),
    statusText: $("status-text"),
    jump: $("jump-bottom"),
    count: $("count"),
    recBar: $("rec-bar"),
    recTime: $("rec-time"),
  };

  const current = () => state.characters.find((c) => c.id === state.currentId) || null;
  const currentGroup = () => state.groups.find((g) => g.id === state.currentGroupId) || null;
  const listOf = (id) => state.messages.get(id) || [];
  const groupListOf = (id) => state.groupMessages.get(id) || [];
  //: 群成员接口只带名字/人设，头像要合上本地角色数据，否则群里全是首字色块
  const groupMember = (group, id) => {
    const local = state.characters.find((c) => c.id === id) || null;
    const member = ((group && group.members) || []).find((m) => m.id === id) || null;
    if (local && member) return Object.assign({}, member, local);
    return local || member || null;
  };

  /* ------------------------------------------------------------------ 网络 */
  function withToken(url) {
    if (!token) return url;
    return url + (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(token);
  }
  function headers(extra) {
    const h = Object.assign({}, extra || {});
    if (token) h["X-Access-Token"] = token;
    return h;
  }
  async function api(path, options = {}) {
    const opts = { method: options.method || "GET", headers: headers(options.headers) };
    if (options.body instanceof Blob || options.body instanceof ArrayBuffer) {
      opts.body = options.body;
    } else if (options.body !== undefined) {
      opts.headers["Content-Type"] = "application/json; charset=utf-8";
      opts.body = JSON.stringify(options.body);
    }
    const res = await fetch(withToken(path), opts);
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch (_) { data = null; }
    if (!res.ok) throw new Error((data && (data.error || data.message)) || `请求失败（${res.status}）`);
    return data;
  }

  let toastTimer = null;
  function toast(message, kind = "info", ms = 3200) {
    const node = $("toast");
    node.textContent = message;
    node.style.borderColor = kind === "error" ? "rgba(255,143,163,.5)" : kind === "success" ? "rgba(110,231,199,.45)" : "";
    node.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.add("hidden"), ms);
  }

  /* ------------------------------------------------------------------ 头像 */
  function paintAvatar(node, character, fallbackName) {
    if (!node) return;
    const name = (character && character.name) || fallbackName || "?";
    const url = character && character.avatar_url ? character.avatar_url : "";
    node.innerHTML = "";
    if (url) {
      node.style.background = "#0b0f16";
      const img = document.createElement("img");
      img.alt = name;
      img.decoding = "async";
      img.src = url;
      img.addEventListener("error", () => {
        node.innerHTML = "";
        node.style.background = (character && character.avatar_color) || gradientFor(name);
        node.textContent = initial(name);
      }, { once: true });
      node.append(img);
    } else {
      node.style.background = (character && character.avatar_color) || gradientFor(name);
      node.textContent = initial(name);
    }
  }

  function paintSelf(node) {
    if (!node) return;
    node.innerHTML = "";
    node.style.background = "linear-gradient(135deg,#39445a,#2a3342)";
    node.textContent = "我";
    node.style.fontSize = "12px";
  }

  /* ------------------------------------------------------------------ 左列 */
  function sectionLabel(text, count) {
    const row = document.createElement("div");
    row.className = "threads__section";
    const title = document.createElement("span");
    title.textContent = text;
    row.append(title);
    if (count) {
      const badge = document.createElement("span");
      badge.className = "threads__count";
      badge.textContent = String(count);
      row.append(badge);
    }
    return row;
  }

  //: 列表里的群头像用四宫格拼图，比叠小头像更容易一眼看出「这是一群角色」
  function groupAvatar(group) {
    const wrap = document.createElement("span");
    wrap.className = "avatar-group";
    const all = group.members || [];
    if (!all.length) {
      wrap.classList.add("avatar-group--single");
      wrap.style.background = group.avatar_color || gradientFor(group.name || "群");
      wrap.textContent = initial(group.name || "群");
      return wrap;
    }
    const shown = all.length > 4 ? all.slice(0, 3) : all;
    const extra = all.length - shown.length;
    if (shown.length === 1) wrap.classList.add("avatar-group--single");
    if (shown.length === 2) wrap.classList.add("avatar-group--two");
    if (shown.length === 3 && extra === 0) wrap.classList.add("avatar-group--three");
    for (const member of shown) {
      const tile = document.createElement("i");
      const full = groupMember(group, member.id) || member;
      const url = full.avatar_url || "";
      if (url) {
        tile.style.backgroundImage = 'url("' + String(url).replace(/"/g, "%22") + '")';
      } else {
        tile.style.background = full.avatar_color || gradientFor(full.name || member.name || "群");
        tile.textContent = initial(full.name || member.name || "群");
      }
      wrap.append(tile);
    }
    if (extra > 0) {
      const more = document.createElement("i");
      more.className = "avatar-group__more";
      more.textContent = `+${extra}`;
      wrap.append(more);
    }
    return wrap;
  }

  function avatarStack(group, size = "") {
    const wrap = document.createElement("span");
    wrap.className = "avatar-stack" + (size ? ` avatar-stack--${size}` : "");
    const members = (group.members || []).slice(0, 3);
    if (!members.length) {
      const fallback = document.createElement("span");
      fallback.className = "avatar" + (size ? ` avatar--${size}` : "");
      fallback.style.background = group.avatar_color || gradientFor(group.name || "群");
      fallback.textContent = initial(group.name || "群");
      wrap.append(fallback);
      return wrap;
    }
    for (const member of members) {
      const node = document.createElement("span");
      node.className = "avatar" + (size ? ` avatar--${size}` : "");
      paintAvatar(node, groupMember(group, member.id) || member, member.name);
      wrap.append(node);
    }
    if ((group.members || []).length > 3) {
      const more = document.createElement("span");
      more.className = "avatar avatar--more" + (size ? ` avatar--${size}` : "");
      more.textContent = `+${group.members.length - 3}`;
      wrap.append(more);
    }
    return wrap;
  }

  function groupSnippet(group) {
    const last = group.last_message;
    if (!last) {
      return `${(group.members || []).length} 位成员 · 点进来开聊`;
    }
    const who = last.role === "user" ? "我" : (last.speaker_name || "成员");
    return `${who}：${String(last.content || "").replace(/\s+/g, " ")}`;
  }

  function renderThreads() {
    els.threads.innerHTML = "";
    const keyword = state.filter.trim().toLowerCase();
    const groups = state.groups.filter((g) => !keyword || g.name.toLowerCase().includes(keyword));
    const items = state.characters.filter((c) => !keyword || c.name.toLowerCase().includes(keyword));

    if (groups.length) {
      els.threads.append(sectionLabel("群聊", state.groups.length));
      for (const group of groups) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "thread-item thread-item--group" + (group.id === state.currentGroupId ? " is-active" : "");
        button.dataset.group = group.id;
        button.innerHTML = `
          <span class="thread-item__avatar"></span>
          <span class="thread-item__body">
            <span class="thread-item__top">
              <span class="thread-item__name">${escapeHtml(group.name)}</span>
              <span class="thread-item__time"></span>
            </span>
            <span class="thread-item__snippet"></span>
          </span>`;
        button.querySelector(".thread-item__avatar").replaceWith(groupAvatar(group));
        const last = group.last_message;
        button.querySelector(".thread-item__time").textContent = last ? clockText(last.created_at) : "";
        button.querySelector(".thread-item__snippet").textContent = groupSnippet(group);
        button.addEventListener("click", () => {
          closeNav();
          if (group.id !== state.currentGroupId) selectGroup(group.id);
        });
        els.threads.append(button);
      }
    }

    if (items.length) {
      els.threads.append(sectionLabel("角色", state.characters.length));
      for (const character of items) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "thread-item" + (character.id === state.currentId && !state.currentGroupId ? " is-active" : "");
        button.dataset.id = character.id;
        button.innerHTML = `
          <span class="avatar"></span>
          <span class="thread-item__body">
            <span class="thread-item__top">
              <span class="thread-item__name">${escapeHtml(character.name)}</span>
              <span class="thread-item__time"></span>
            </span>
            <span class="thread-item__snippet"></span>
          </span>`;
        paintAvatar(button.querySelector(".avatar"), character);
        const list = listOf(character.id);
        const last = list.length ? list[list.length - 1] : null;
        const snippet = last
          ? (last.content || (last.attachments && last.attachments.length ? "［图片］" : "")).replace(/\s+/g, " ").slice(0, 40)
          : (personaText(character) || character.greeting || "还没有聊过");
        button.querySelector(".thread-item__time").textContent = last ? clockText(last.timestamp) : "";
        button.querySelector(".thread-item__snippet").textContent = snippet || "还没有聊过";
        button.addEventListener("click", () => {
          closeNav();
          if (character.id !== state.currentId || state.currentGroupId) openCharacter(character.id);
        });
        els.threads.append(button);
      }
    }

    if (!groups.length && !items.length) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.style.padding = "40px 16px";
      empty.innerHTML = `<div class="empty__hint">${
        keyword ? "没有匹配的群聊或角色" : "还没有角色，点右上角「＋」新建一个"
      }</div>`;
      els.threads.append(empty);
    }
  }

  function renderHead() {
    const group = currentGroup();
    const groupBtn = $("group-settings");
    if (groupBtn) groupBtn.classList.toggle("hidden", !group);
    $("voice-btn").classList.toggle("hidden", Boolean(group));
    if (group) {
      els.headAvatar.className = "room-head__stack";
      els.headAvatar.innerHTML = "";
      els.headAvatar.append(avatarStack(group, "lg"));
      els.headName.textContent = group.name;
      const names = (group.members || []).map((m) => m.name);
      els.headSub.textContent = `${names.length} 位成员：${names.join("、")}`;
      document.title = `${group.name} · ZF AI`;
      return;
    }
    els.headAvatar.className = "avatar avatar--lg";
    const character = current();
    if (!character) {
      els.headName.textContent = "还没有角色";
      els.headSub.textContent = "在桌面端或右上角新建一个角色";
      els.headAvatar.innerHTML = "";
      els.headAvatar.style.background = "rgba(255,255,255,.06)";
      document.title = "ZF AI";
      return;
    }
    paintAvatar(els.headAvatar, character);
    els.headName.textContent = character.name;
    els.headSub.textContent = (personaText(character) || character.greeting || "点这里看资料、换头像").slice(0, 60);
    document.title = `${character.name} · ZF AI`;
  }

  /* ------------------------------------------------------------------ 消息 */
  function messageNode(message, { animate = true } = {}) {
    const character = current();
    const ai = message.role !== "user";
    const row = document.createElement("div");
    row.className = "msg " + (ai ? "msg--ai" : "msg--user");
    if (message.id) row.dataset.id = message.id;
    if (!animate) row.style.animation = "none";

    const av = document.createElement("span");
    av.className = "avatar avatar--sm";
    if (ai) paintAvatar(av, character);
    else paintSelf(av);
    row.append(av);

    const body = document.createElement("div");
    body.className = "msg__body";

    const who = document.createElement("div");
    who.className = "msg__who";
    const nameNode = document.createElement("b");
    nameNode.textContent = ai ? (character ? character.name : "角色") : "我";
    who.append(nameNode);
    if (message.timestamp) {
      const time = document.createElement("span");
      time.textContent = clockText(message.timestamp);
      who.append(time);
    }
    body.append(who);

    const bubble = document.createElement("div");
    bubble.className = "bubble";

    if (ai && message.thinking) {
      const details = document.createElement("details");
      details.className = "think";
      const summary = document.createElement("summary");
      summary.textContent = "思考过程";
      const thinkBody = document.createElement("div");
      thinkBody.className = "think__body";
      thinkBody.textContent = message.thinking;
      details.append(summary, thinkBody);
      bubble.append(details);
    }

    const text = document.createElement("div");
    text.className = "text";
    text.textContent = message.content || "";
    if (!message.content) bubble.classList.add("is-empty");
    bubble.append(text);

    if (Array.isArray(message.attachments) && message.attachments.length) {
      const imgs = document.createElement("div");
      imgs.className = "imgs";
      for (const att of message.attachments) {
        if (!att || !att.url) continue;
        const img = document.createElement("img");
        img.src = att.url;
        img.alt = att.name || "图片";
        img.loading = "lazy";
        imgs.append(img);
      }
      if (imgs.children.length) bubble.append(imgs);
    }
    body.append(bubble);

    if (ai && (message.content || "").trim()) {
      const tools = document.createElement("div");
      tools.className = "msg__tools";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tts-btn";
      btn.dataset.tts = "1";
      btn.innerHTML = `${icon("speaker")}<span>朗读</span>`;
      btn.dataset.text = (message.content || "").slice(0, 1200);
      btn.dataset.mid = message.id || "";
      tools.append(btn);
      body.append(tools);
      if (state.playingId && message.id && state.playingId === message.id) {
        btn.classList.add("is-playing");
        btn.querySelector("span").textContent = "停止";
      }
    }

    row.append(body);
    return row;
  }

  function renderMessages({ forceBottom = true, animate = true, onlyTail = false } = {}) {
    if (state.currentGroupId) {
      renderGroupMessages({ forceBottom, animate });
      return;
    }
    const character = current();
    els.stream.innerHTML = "";
    if (!character) {
      els.stream.innerHTML = `<div class="empty"><div class="empty__orb"></div><div class="empty__title">先选一个角色</div><div class="empty__hint">左侧列表里点一个名字开始聊天</div></div>`;
      return;
    }
    const list = listOf(character.id);
    if (!list.length) {
      els.stream.innerHTML = `<div class="empty"><div class="empty__orb"></div><div class="empty__title">和 ${escapeHtml(character.name)} 打个招呼</div><div class="empty__hint">说点什么，或者按住麦克风直接说话</div></div>`;
      return;
    }
    let lastDay = "";
    const frag = document.createDocumentFragment();
    for (const message of list) {
      const day = dayText(message.created_at || message.timestamp);
      if (day && day !== lastDay) {
        lastDay = day;
        const line = document.createElement("div");
        line.className = "dayline";
        line.textContent = day;
        frag.append(line);
      }
      frag.append(messageNode(message, { animate }));
    }
    els.stream.append(frag);
    if (forceBottom) scrollToBottom(true);
    else if (state.followBottom) pinToBottom();
    updateJump();
  }

  /* ------------------------------------------------------------------ 群聊消息 */
  function groupMessageNode(message, { animate = true } = {}) {
    const group = currentGroup();
    const role = message.role || "assistant";
    if (role === "system") {
      const line = document.createElement("div");
      line.className = "msg-system";
      line.textContent = message.content || "";
      if (!animate) line.style.animation = "none";
      return line;
    }
    const mine = role === "user";
    const member = groupMember(group, message.speaker_id);
    const row = document.createElement("div");
    row.className = "msg " + (mine ? "msg--user" : "msg--ai");
    if (message.id) row.dataset.id = message.id;
    if (!animate) row.style.animation = "none";

    const av = document.createElement("span");
    av.className = "avatar avatar--sm";
    if (mine) paintSelf(av);
    else paintAvatar(av, member, message.speaker_name || "成员");
    row.append(av);

    const body = document.createElement("div");
    body.className = "msg__body";
    const who = document.createElement("div");
    who.className = "msg__who";
    const nameNode = document.createElement("b");
    nameNode.textContent = mine ? "我" : (message.speaker_name || (member && member.name) || "成员");
    who.append(nameNode);
    if (message.timestamp) {
      const time = document.createElement("span");
      time.textContent = message.timestamp;
      who.append(time);
    } else if (message.created_at) {
      const time = document.createElement("span");
      time.textContent = clockText(message.created_at);
      who.append(time);
    }
    body.append(who);

    const bubble = document.createElement("div");
    bubble.className = "bubble";
    if (message.thinking) {
      const details = document.createElement("details");
      details.className = "think";
      const summary = document.createElement("summary");
      summary.textContent = "思考过程";
      const thinkBody = document.createElement("div");
      thinkBody.className = "think__body";
      thinkBody.textContent = message.thinking;
      details.append(summary, thinkBody);
      bubble.append(details);
    }
    const text = document.createElement("div");
    text.className = "text";
    text.textContent = message.content || "";
    if (!message.content) text.innerHTML = `<span class="typing"><i></i><i></i><i></i></span>`;
    bubble.append(text);
    body.append(bubble);

    if (!mine && (message.content || "").trim()) {
      const tools = document.createElement("div");
      tools.className = "msg__tools";
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tts-btn";
      btn.textContent = "点名接话";
      btn.title = `把 @${nameNode.textContent} 放进输入框`;
      btn.addEventListener("click", () => {
        els.input.value = `@${nameNode.textContent} `;
        autoGrow();
        els.input.focus();
      });
      tools.append(btn);
      body.append(tools);
    }

    row.append(body);
    return row;
  }

  function renderGroupMessages({ forceBottom = true, animate = true } = {}) {
    const group = currentGroup();
    els.stream.innerHTML = "";
    if (!group) {
      els.stream.innerHTML = `<div class="empty"><div class="empty__orb"></div><div class="empty__title">先选一个群聊</div></div>`;
      return;
    }
    const list = groupListOf(group.id);
    if (!list.length) {
      const names = (group.members || []).map((m) => escapeHtml(m.name)).join("、");
      els.stream.innerHTML = `<div class="empty"><div class="empty__orb"></div><div class="empty__title">${escapeHtml(group.name)}</div><div class="empty__hint">${names} 都在群里，说句话看谁接<br>@ 名字可以指定谁先说</div></div>`;
      return;
    }
    let lastDay = "";
    const frag = document.createDocumentFragment();
    for (const message of list) {
      const day = dayText(message.created_at || message.timestamp);
      if (day && day !== lastDay) {
        lastDay = day;
        const line = document.createElement("div");
        line.className = "dayline";
        line.textContent = day;
        frag.append(line);
      }
      frag.append(groupMessageNode(message, { animate }));
    }
    els.stream.append(frag);
    if (forceBottom) scrollToBottom(true);
    else if (state.followBottom) pinToBottom();
    updateJump();
  }

  function renderGroupTail(message) {
    const existing = message.id ? els.stream.querySelector(`.msg[data-id="${message.id}"]`) : null;
    const node = groupMessageNode(message, { animate: false });
    if (existing) existing.replaceWith(node);
    else els.stream.append(node);
    if (state.followBottom) pinToBottom();
  }

  /* ---- 贴底（内容高度异步定型，必须补） ---- */
  function pinToBottom() {
    if (!state.followBottom) return;
    try { els.messages.scrollTo({ top: els.messages.scrollHeight, behavior: "instant" }); }
    catch (_) { els.messages.scrollTop = els.messages.scrollHeight; }
  }
  function scrollToBottom(force) {
    if (force) state.followBottom = true;
    pinToBottom();
    requestAnimationFrame(() => { pinToBottom(); requestAnimationFrame(pinToBottom); });
  }
  function updateJump() {
    const gap = els.messages.scrollHeight - els.messages.scrollTop - els.messages.clientHeight;
    els.jump.classList.toggle("hidden", gap < 160);
  }

  els.messages.addEventListener("scroll", () => {
    const gap = els.messages.scrollHeight - els.messages.scrollTop - els.messages.clientHeight;
    state.followBottom = gap < 90;
    els.jump.classList.toggle("hidden", gap < 160);
  }, { passive: true });

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(() => { if (state.followBottom) pinToBottom(); });
    ro.observe(els.stream);
  }

  /* ------------------------------------------------------------------ 群聊切换 */
  let groupHistorySeq = 0;

  async function loadGroups() {
    const data = await api("/api/v2/groups");
    state.groups = Array.isArray(data && data.groups) ? data.groups : [];
    return state.groups;
  }

  async function loadGroupHistory(id, { force = false } = {}) {
    if (!id) return;
    if (!state.groupMessages.has(id) || force) {
      const seq = ++groupHistorySeq;
      try {
        const data = await api(`/api/v2/groups/${encodeURIComponent(id)}/messages?limit=200`);
        if (seq !== groupHistorySeq || state.currentGroupId !== id) return;
        const messages = Array.isArray(data && data.messages) ? data.messages : [];
        state.groupMessages.set(id, messages);
        renderGroupMessages({ forceBottom: true, animate: false });
        renderThreads();
      } catch (error) {
        if (seq !== groupHistorySeq || state.currentGroupId !== id) return;
        toast(`读取群聊失败：${error.message}`, "error");
        els.stream.innerHTML = `<div class="empty"><div class="empty__hint">读不到这个群的消息，稍后重试</div></div>`;
      }
    }
  }

  function selectGroup(id) {
    if (!id) return;
    stopSpeaking();
    if (state.busy && state.controller) {
      try { state.controller.abort(); } catch (_) {}
    }
    state.currentGroupId = id;
    state.currentId = "";
    localStorage.setItem("nexus.web.group", id);
    localStorage.removeItem("nexus.web.current");
    updateComposerTip();
    renderThreads();
    renderHead();
    scrollToBottom(true);
    if (!state.groupMessages.has(id)) {
      els.stream.innerHTML = `<div class="empty"><div class="empty__orb"></div><div class="empty__title">正在读取群聊…</div></div>`;
    } else {
      renderGroupMessages({ forceBottom: true, animate: false });
    }
    loadGroupHistory(id);
  }

  function updateComposerTip() {
    const tip = $("composer-tip");
    if (!tip) return;
    if (!state.charTip) state.charTip = tip.textContent;
    const group = currentGroup();
    tip.textContent = group
      ? "群里所有 AI 都能看到消息，但由他们自己决定接不接 · @ 名字可以点名先说"
      : state.charTip;
    els.input.placeholder = group ? "在群里说点什么…  @ 名字可以点名叫他先说" : "说点什么…";
  }

  /* ------------------------------------------------------------------ 角色切换 */
  let historySeq = 0;
  async function openCharacter(id, { force = false } = {}) {
    if (!id) return;
    stopSpeaking();
    if (state.busy && state.controller) {
      try { state.controller.abort(); } catch (_) {}
    }
    state.currentId = id;
    state.currentGroupId = "";
    localStorage.setItem("nexus.web.current", id);
    localStorage.removeItem("nexus.web.group");
    updateComposerTip();
    renderThreads();
    renderHead();
    scrollToBottom(true);
    if (!state.messages.has(id) || force) {
      els.stream.innerHTML = `<div class="empty"><div class="empty__orb"></div><div class="empty__title">正在读取对话…</div></div>`;
    } else {
      renderMessages({ forceBottom: true, animate: false });
    }
    const seq = ++historySeq;
    try {
      const data = await api(`/api/history?character_id=${encodeURIComponent(id)}`);
      if (seq !== historySeq) return;
      const messages = Array.isArray(data && data.messages) ? data.messages : [];
      const character = state.characters.find((c) => c.id === id);
      if (!messages.length && character && character.greeting) {
        messages.push({ id: "greeting", role: "assistant", content: character.greeting, timestamp: nowIso(), attachments: [] });
        messages[0].greeting = true;
      }
      state.messages.set(id, messages);
      renderMessages({ forceBottom: true, animate: false });
    } catch (error) {
      if (seq !== historySeq) return;
      toast(`读取对话失败：${error.message}`, "error");
      els.stream.innerHTML = `<div class="empty"><div class="empty__hint">读不到这个角色的对话，稍后重试</div></div>`;
    }
  }

  /* ------------------------------------------------------------------ 发送 */
  function makeId() { return "local-" + Date.now() + "-" + Math.random().toString(36).slice(2, 7); }

  function createStreamBubble() {
    const character = current();
    const row = document.createElement("div");
    row.className = "msg msg--ai";
    const av = document.createElement("span");
    av.className = "avatar avatar--sm";
    paintAvatar(av, character);
    const body = document.createElement("div");
    body.className = "msg__body";
    const who = document.createElement("div");
    who.className = "msg__who";
    const name = document.createElement("b");
    name.textContent = character ? character.name : "角色";
    who.append(name);
    const bubble = document.createElement("div");
    bubble.className = "bubble";
    const details = document.createElement("details");
    details.className = "think hidden";
    const summary = document.createElement("summary");
    summary.textContent = "思考过程";
    const thinkBody = document.createElement("div");
    thinkBody.className = "think__body";
    details.append(summary, thinkBody);
    bubble.append(details);
    const text = document.createElement("div");
    text.className = "text";
    text.innerHTML = `<span class="typing"><i></i><i></i><i></i></span>`;
    bubble.append(text);
    body.append(who, bubble);
    row.append(av, body);
    els.stream.append(row);
    scrollToBottom(true);

    let content = "";
    let thinking = "";
    return {
      row,
      get content() { return content; },
      get thinking() { return thinking; },
      push(delta) {
        content += delta;
        text.textContent = content;
        bubble.classList.remove("is-empty");
        if (state.followBottom) pinToBottom();
      },
      pushThinking(delta) {
        thinking += delta;
        thinkBody.textContent = thinking;
        details.classList.remove("hidden");
        details.open = true;
        if (state.followBottom) pinToBottom();
      },
      finish(message) {
        const node = messageNode(message, { animate: false });
        row.replaceWith(node);
        if (state.followBottom) pinToBottom();
      },
      fail(textOfError) {
        bubble.innerHTML = `<div class="text" style="color:#ffb3c0">${escapeHtml(textOfError)}</div>`;
      },
    };
  }

  async function readSSE(response, onEvent) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let index;
      while ((index = buffer.indexOf("\n\n")) >= 0) {
        const raw = buffer.slice(0, index);
        buffer = buffer.slice(index + 2);
        let event = "message";
        let data = "";
        for (const line of raw.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) data += line.slice(5).trim();
        }
        if (!data) continue;
        try { onEvent(event, JSON.parse(data)); } catch (_) {}
      }
    }
  }

  async function send(text, memeCategory = "") {
    if (state.currentGroupId) {
      if (state.busy) { stopGeneration(); return; }
      await sendGroup(text);
      return;
    }
    const character = current();
    if (!character) return;
    if (state.busy) { stopGeneration(); return; }
    const content = String(text || "").trim();
    if (!content && !memeCategory) return;

    const list = state.messages.get(character.id) || [];
    if (!state.messages.has(character.id)) state.messages.set(character.id, list);
    const user = {
      id: makeId(),
      role: "user",
      content: content || "",
      timestamp: nowIso(),
      attachments: [],
      pending: true,
    };
    list.push(user);
    els.input.value = "";
    autoGrow();
    renderMessages({ forceBottom: true });
    renderThreads();

    const bubble = createStreamBubble();
    state.busy = true;
    setSendBusy(true);
    const controller = new AbortController();
    state.controller = controller;
    let finished = null;

    try {
      const response = await fetch(withToken("/api/chat"), {
        method: "POST",
        headers: headers({ "Content-Type": "application/json; charset=utf-8" }),
        body: JSON.stringify({ character_id: character.id, text: content, meme_category: memeCategory }),
        signal: controller.signal,
      });
      if (!response.ok || !response.body) {
        let message = `发送失败（${response.status}）`;
        try { const data = await response.json(); if (data && data.error) message = data.error; } catch (_) {}
        throw new Error(message);
      }
      await readSSE(response, (event, payload) => {
        if (event === "chunk" && payload && payload.text) bubble.push(payload.text);
        else if (event === "thinking" && payload && payload.text) bubble.pushThinking(payload.text);
        else if (event === "done" && payload && payload.message) {
          finished = payload.message;
        } else if (event === "error") {
          throw new Error((payload && payload.error) || "生成失败");
        }
      });
      if (!finished) throw new Error("生成中断了，可能超时了");
      const message = finished;
      if (!message.thinking && bubble.thinking) message.thinking = bubble.thinking;
      if (!message.content && bubble.content) message.content = bubble.content;
      user.pending = false;
      list.push(message);
      bubble.finish(message);
      renderThreads();
      if (memeCategory) {
        // 表情包那条在本地没有图片地址，回读一次历史把气泡补全
        try {
          const data = await api(`/api/history?character_id=${encodeURIComponent(character.id)}`);
          if (Array.isArray(data && data.messages)) {
            state.messages.set(character.id, data.messages);
            renderMessages({ forceBottom: true, animate: false });
          }
        } catch (_) {}
      }
    } catch (error) {
      user.pending = false;
      if (error && error.name === "AbortError") {
        bubble.fail("已停止生成");
      } else {
        bubble.fail(error && error.message ? error.message : "发送失败");
        toast(error && error.message ? error.message : "发送失败", "error");
      }
    } finally {
      state.busy = false;
      state.controller = null;
      setSendBusy(false);
      renderThreads();
      if (state.followBottom) scrollToBottom(true);
    }
  }

  /* ------------------------------------------------------------------ 群聊发送 */
  function stampNow() {
    const d = new Date();
    return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function ensureGroupList(group) {
    let list = state.groupMessages.get(group.id);
    if (!list) {
      list = [];
      state.groupMessages.set(group.id, list);
    }
    return list;
  }

  function addGroupSystemLine(group, content) {
    const list = ensureGroupList(group);
    list.push({ id: makeId(), role: "system", content });
    if (state.currentGroupId === group.id) renderGroupMessages({ animate: false });
    if (state.followBottom) pinToBottom();
  }

  async function sendGroup(text) {
    const group = currentGroup();
    if (!group) return;
    const content = String(text || "").trim();
    if (!content) return;

    const list = ensureGroupList(group);
    const mine = {
      id: makeId(),
      role: "user",
      content,
      timestamp: stampNow(),
      speaker_id: "",
      speaker_name: "",
    };
    list.push(mine);
    els.input.value = "";
    autoGrow();
    renderGroupMessages({ forceBottom: true });
    renderThreads();

    state.busy = true;
    setSendBusy(true);
    const controller = new AbortController();
    state.controller = controller;
    const byId = new Map([[mine.id, mine]]);
    let spoke = false;

    const paintChunk = (message) => {
      const node = els.stream.querySelector(`.msg[data-id="${message.id}"] .text`);
      if (node) {
        node.textContent = message.content;
        if (state.followBottom) pinToBottom();
      }
    };

    try {
      const response = await fetch(withToken("/api/group-chat"), {
        method: "POST",
        headers: headers({ "Content-Type": "application/json; charset=utf-8" }),
        body: JSON.stringify({ group_id: group.id, text: content }),
        signal: controller.signal,
      });
      if (!response.ok || !response.body) {
        let message = `发送失败（${response.status}）`;
        try { const data = await response.json(); if (data && data.error) message = data.error; } catch (_) {}
        throw new Error(message);
      }
      await readSSE(response, (event, payload) => {
        if (!payload) return;
        if (event === "user_message" && payload.message) {
          byId.delete(mine.id);
          Object.assign(mine, payload.message);
          byId.set(mine.id, mine);
        } else if (event === "speaker_start" && payload.message) {
          const message = Object.assign({}, payload.message, { streaming: true });
          list.push(message);
          byId.set(message.id, message);
          const node = groupMessageNode(message, { animate: true });
          els.stream.append(node);
          if (state.followBottom) pinToBottom();
        } else if (event === "chunk") {
          const message = byId.get(payload.message_id);
          if (!message) return;
          message.content = (message.content || "") + (payload.text || "");
          paintChunk(message);
        } else if (event === "message" && payload.message) {
          const incoming = Object.assign({}, payload.message, { streaming: false });
          spoke = true;
          const index = list.findIndex((item) => item.id === incoming.id);
          if (index >= 0) list[index] = incoming;
          else list.push(incoming);
          byId.set(incoming.id, incoming);
          renderGroupTail(incoming);
        } else if (event === "turn_end" && payload.skipped) {
          const index = list.findIndex((item) => item.id === payload.message_id);
          if (index >= 0) list.splice(index, 1);
          const node = els.stream.querySelector(`.msg[data-id="${payload.message_id}"]`);
          if (node) node.remove();
        } else if (event === "turn_error") {
          const index = list.findIndex(
            (item) => item.id === payload.message_id || (item.speaker_id === payload.speaker_id && !item.content),
          );
          if (index >= 0) {
            const node = els.stream.querySelector(`.msg[data-id="${list[index].id}"]`);
            if (node) node.remove();
            list.splice(index, 1);
          }
          toast(payload.error || "有位成员这次没能说话", "error", 4000);
        } else if (event === "idle") {
          addGroupSystemLine(group, "（群里安静了一下，这次没人接话）");
          spoke = true;
        } else if (event === "error") {
          toast(payload.error || "群聊生成失败", "error", 6000);
          addGroupSystemLine(group, `（${payload.error || "群聊生成失败"}）`);
        }
      });
      if (!spoke) {
        addGroupSystemLine(group, "（这次没人接话）");
      }
    } catch (error) {
      if (error && error.name === "AbortError") {
        for (let index = list.length - 1; index >= 0; index -= 1) {
          const item = list[index];
          if (item.streaming && !item.content) list.splice(index, 1);
          delete item.streaming;
        }
        addGroupSystemLine(group, "（已停止生成）");
      } else {
        toast(error && error.message ? error.message : "发送失败", "error", 6000);
        addGroupSystemLine(group, `（发送失败：${error && error.message ? error.message : error}）`);
      }
    } finally {
      state.busy = false;
      state.controller = null;
      setSendBusy(false);
      if (state.currentGroupId === group.id) renderGroupMessages({ animate: false, forceBottom: state.followBottom });
      renderThreads();
      if (state.followBottom) scrollToBottom(true);
      loadGroups().then(() => renderThreads()).catch(() => {});
    }
  }

  function stopGeneration() {
    //: 群聊的生成线程在服务端，光断开 SSE 不会停；先登记取消再断开连接
    const groupId = state.currentGroupId;
    if (groupId) {
      api("/api/cancel", { method: "POST", body: { group_id: groupId } }).catch(() => {});
    }
    if (state.controller) {
      try { state.controller.abort(); } catch (_) {}
    }
  }

  function setSendBusy(busy) {
    els.send.classList.toggle("is-stop", busy);
    els.send.innerHTML = busy ? `${icon("stop")}<span>停止</span>` : `${icon("send")}<span>发送</span>`;
    els.mic.disabled = busy;
  }

  /* ------------------------------------------------------------------ 朗读 */
  function resetSpeakButtons() {
    for (const btn of els.stream.querySelectorAll(".tts-btn")) {
      btn.classList.remove("is-loading", "is-playing");
      btn.disabled = false;
      const label = btn.querySelector("span");
      if (label) label.textContent = "朗读";
    }
  }

  function stopSpeaking() {
    const speech = state.speech;
    state.speech = null;
    state.playingId = "";
    if (speech) {
      speech.cancelled = true;
      if (speech.finish) {
        const finish = speech.finish;
        speech.finish = null;
        try { finish(); } catch (_) {}
      }
    }
    resetSpeakButtons();
  }

  //: 长回复整段合成要等很久，这里按句切段：第一段短一点先出声，后续段落大一些
  function splitForSpeech(text) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean) return [];
    const sentences = clean.match(/[^。！？!?；;…\n]+[。！？!?；;…\n]?/g) || [clean];
    const parts = [];
    for (const sentence of sentences) {
      if (sentence.length <= 110) {
        parts.push(sentence);
        continue;
      }
      // 超长句按逗号再切，避免单段太长
      const pieces = sentence.match(/[^，,、]+[，,、]?/g) || [sentence];
      let pieceBuffer = "";
      for (const piece of pieces) {
        if (pieceBuffer && (pieceBuffer + piece).length > 55) {
          parts.push(pieceBuffer);
          pieceBuffer = piece;
        } else {
          pieceBuffer += piece;
        }
      }
      if (pieceBuffer) parts.push(pieceBuffer);
    }

    const chunks = [];
    let buffer = "";
    for (const part of parts) {
      const limit = chunks.length === 0 ? 24 : 110;
      if (buffer && buffer.length + part.length > limit) {
        chunks.push(buffer);
        buffer = part;
      } else {
        buffer += part;
      }
    }
    if (buffer) chunks.push(buffer);
    return chunks.slice(0, 30);
  }

  async function ttsUrl(text) {
    const key = state.currentId + "|" + text;
    const cached = state.ttsCache.get(key);
    if (cached) return cached;
    const options = {
      method: "POST",
      headers: headers({ "Content-Type": "application/json; charset=utf-8" }),
      body: JSON.stringify({ character_id: state.currentId, text }),
    };
    //: 模型语音服务冷启动可能很慢，别让请求无限挂着
    if (typeof AbortSignal !== "undefined" && AbortSignal.timeout) {
      options.signal = AbortSignal.timeout(120000);
    }
    const response = await fetch(withToken("/api/tts"), options);
    if (!response.ok) {
      let message = `朗读失败（${response.status}）`;
      try { const data = await response.json(); if (data && data.error) message = data.error; } catch (_) {}
      throw new Error(message);
    }
    const url = URL.createObjectURL(await response.blob());
    state.ttsCache.set(key, url);
    if (state.ttsCache.size > 40) {
      state.ttsCache.delete(state.ttsCache.keys().next().value);
    }
    return url;
  }

  function playUrl(url, speech) {
    return new Promise((resolve) => {
      const audio = new Audio(url);
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        speech.finish = null;
        try { audio.pause(); } catch (_) {}
        resolve();
      };
      speech.audio = audio;
      speech.finish = finish;
      audio.addEventListener("ended", finish, { once: true });
      audio.addEventListener("error", finish, { once: true });
      audio.play().catch(() => finish());
      if (speech.cancelled) finish();
    });
  }

  async function speak(button) {
    const text = button.dataset.text || "";
    if (!text.trim()) return;
    if (state.speech) {
      const same = state.playingId && state.playingId === button.dataset.mid;
      stopSpeaking();
      if (same) return;
    }

    const chunks = splitForSpeech(text);
    if (!chunks.length) return;
    const speech = { cancelled: false, audio: null, finish: null };
    state.speech = speech;
    state.playingId = button.dataset.mid || "";

    const label = button.querySelector("span");
    button.classList.add("is-loading");
    button.disabled = true;
    if (label) label.textContent = "准备中…";

    let prefetch = null;
    try {
      for (let index = 0; index < chunks.length; index += 1) {
        const url = index === 0 ? await ttsUrl(chunks[0]) : await prefetch;
        if (speech.cancelled) return;
        if (index === 0) {
          button.classList.remove("is-loading");
          button.classList.add("is-playing");
          button.disabled = false;
          if (label) label.textContent = "停止";
        }
        prefetch = index + 1 < chunks.length ? ttsUrl(chunks[index + 1]) : null;
        await playUrl(url, speech);
        if (speech.cancelled) return;
      }
    } catch (error) {
      toast(error.message || "朗读失败", "error", 5000);
    } finally {
      if (state.speech === speech) {
        state.speech = null;
        state.playingId = "";
        resetSpeakButtons();
      }
    }
  }

  els.stream.addEventListener("click", (event) => {
    const button = event.target.closest(".tts-btn");
    if (button) speak(button);
  });

  $("jump-bottom").addEventListener("click", () => scrollToBottom(true));

  /* ------------------------------------------------------------------ 语音输入 */
  function pickMime() {
    const candidates = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
    if (typeof MediaRecorder === "undefined") return "";
    for (const type of candidates) {
      if (MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(type)) return type;
    }
    return "";
  }

  function toPcm16(buffer) {
    const src = buffer.getChannelData(0);
    const srcRate = buffer.sampleRate;
    const targetRate = 16000;
    const ratio = srcRate / targetRate;
    const length = Math.max(1, Math.floor(src.length / ratio));
    const out = new Int16Array(length);
    for (let i = 0; i < length; i += 1) {
      const start = Math.floor(i * ratio);
      const end = Math.min(src.length, Math.floor((i + 1) * ratio));
      let sum = 0;
      let count = 0;
      for (let j = start; j < end; j += 1) { sum += src[j]; count += 1; }
      const value = count ? sum / count : 0;
      out[i] = Math.max(-1, Math.min(1, value)) * 0x7fff;
    }
    return out;
  }

  async function toggleRecording() {
    if (state.recording) { state.recording.stop(); return; }
    if (!window.isSecureContext) {
      toast("浏览器只允许在 HTTPS 或本机地址下录音：手机请用电脑同机的 127.0.0.1 打开，或给站点配 HTTPS", "error", 8000);
      return;
    }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      toast("这个浏览器不支持录音", "error");
      return;
    }
    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (error) {
      toast("拿不到麦克风权限：" + (error.message || "被拒绝"), "error", 5000);
      return;
    }
    const mimeType = pickMime();
    let recorder;
    try {
      recorder = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
    } catch (error) {
      stream.getTracks().forEach((t) => t.stop());
      toast("这个浏览器不能录音：" + (error.message || ""), "error");
      return;
    }

    const chunks = [];
    const startedAt = Date.now();
    let cancelled = false;
    recorder.addEventListener("dataavailable", (event) => { if (event.data && event.data.size) chunks.push(event.data); });

    const handle = {
      stop() {
        if (recorder.state !== "inactive") recorder.stop();
      },
      cancel() {
        cancelled = true;
        if (recorder.state !== "inactive") recorder.stop();
      },
    };
    state.recording = handle;

    els.mic.classList.add("is-recording");
    els.recBar.classList.remove("hidden");
    els.recTime.textContent = "0:00";
    const tick = setInterval(() => {
      const seconds = Math.floor((Date.now() - startedAt) / 1000);
      els.recTime.textContent = `0:${pad(Math.min(59, seconds))}`;
      if (seconds >= 60) handle.stop();
    }, 400);

    recorder.addEventListener("stop", async () => {
      clearInterval(tick);
      stream.getTracks().forEach((t) => t.stop());
      state.recording = null;
      els.mic.classList.remove("is-recording");
      els.recBar.classList.add("hidden");
      if (cancelled) return;
      const blob = new Blob(chunks, { type: recorder.mimeType || mimeType || "audio/webm" });
      if (blob.size < 600) { toast("录音太短了", "info"); return; }
      await transcribe(blob);
    });

    recorder.start(200);
  }

  async function transcribe(blob) {
    const placeholder = "正在识别…";
    const before = els.input.value;
    els.input.placeholder = placeholder;
    els.input.disabled = true;
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const buffer = await ctx.decodeAudioData(await blob.arrayBuffer());
      const pcm = toPcm16(buffer);
      await ctx.close();
      const response = await fetch(withToken("/api/asr?rate=16000"), {
        method: "POST",
        headers: headers({ "Content-Type": "application/octet-stream" }),
        body: pcm.buffer,
      });
      const data = await response.json().catch(() => null);
      if (!response.ok) throw new Error((data && data.error) || `识别失败（${response.status}）`);
      const text = ((data && data.text) || "").trim();
      if (!text) { toast("没听清，再说一次？", "info"); return; }
      els.input.value = (before ? before + " " : "") + text;
      els.input.focus();
      autoGrow();
    } catch (error) {
      toast(error.message || "识别失败", "error", 6000);
    } finally {
      els.input.disabled = false;
      els.input.placeholder = "说点什么…";
    }
  }

  $("rec-cancel").addEventListener("click", () => { if (state.recording) state.recording.cancel(); });

  /* ------------------------------------------------------------------ 实时语音 */
  const VOICE_STATE = {
    idle: { label: "待机中", hint: "点击开始，像打电话一样直接说话" },
    listening: { label: "正在聆听…", hint: "你说话时，人物会听见" },
    thinking: { label: "正在思考…", hint: "稍等，它在组织语言" },
    speaking: { label: "正在说话…", hint: "想插话就直接开口，它会停下来听" },
    error: { label: "出了点问题", hint: "看下面的提示，或重新开始" },
  };

  async function voiceSheetOpen() {
    state.voiceAlive = true;
    const character = current();
    if (character) {
      $("voice-name").textContent = character.name;
      const core = $("voice-orb-core");
      core.innerHTML = "";
      const av = document.createElement("span");
      av.className = "avatar";
      paintAvatar(av, character);
      av.style.border = "0";
      core.append(av);
    }
    await refreshVoice();
    clearInterval(state.voiceTimer);
    state.voiceTimer = setInterval(refreshVoice, 800);
  }

  function voiceSheetClosed() {
    state.voiceAlive = false;
    clearInterval(state.voiceTimer);
    state.voiceTimer = null;
    // 收起面板就断开，避免界面看不到时本机麦克风还在采集
    if ($("voice-toggle").textContent.includes("结束")) {
      api("/api/v2/voice/stop", { method: "POST", body: {} }).catch(() => {});
      $("voice-toggle").textContent = "开始语音对话";
    }
  }

  function renderVoice(status) {
    const stage = $("voice-stage");
    const key = VOICE_STATE[status.state] ? status.state : "idle";
    stage.dataset.state = key;
    $("voice-state").textContent = (VOICE_STATE[key] || VOICE_STATE.idle).label;
    $("voice-hint").textContent = (VOICE_STATE[key] || VOICE_STATE.idle).hint;
    $("voice-orb").style.setProperty("--level", String(status.level || 0));
    $("voice-partial").textContent = status.partial ? `正在识别：${status.partial}` : "";
    const running = Boolean(status.running);
    const toggle = $("voice-toggle");
    toggle.innerHTML = running ? "结束语音对话" : "开始语音对话";
    toggle.className = running ? "ghost-btn" : "primary-btn";
    $("voice-mute").disabled = !running;

    const lines = Array.isArray(status.lines) ? status.lines : [];
    const box = $("voice-lines");
    box.innerHTML = "";
    if (!lines.length && !status.partial) {
      box.innerHTML = `<div class="voice-empty">还没有说话</div>`;
      return;
    }
    const name = (current() && current().name) || "角色";
    for (const line of lines) {
      const role = line.role === "user" ? "user" : "assistant";
      const node = document.createElement("div");
      node.className = `voice-line voice-line--${role}`;
      node.innerHTML = `<div class="voice-line__label">${escapeHtml(role === "user" ? "你" : name)}</div><div class="voice-line__text">${escapeHtml(line.text || "……")}</div>`;
      box.append(node);
    }
    if (status.partial) {
      const node = document.createElement("div");
      node.className = "voice-line voice-line--partial";
      node.innerHTML = `<div class="voice-line__label">正在识别</div><div class="voice-line__text">${escapeHtml(status.partial)}</div>`;
      box.append(node);
    }
    box.scrollTop = box.scrollHeight;
  }

  async function refreshVoice() {
    if (!state.voiceAlive || state.voicePolling) return;
    state.voicePolling = true;
    try {
      const status = await api("/api/v2/voice");
      if (state.voiceAlive) renderVoice(status || {});
    } catch (error) {
      if (state.voiceAlive) {
        $("voice-stage").dataset.state = "error";
        $("voice-state").textContent = "连不上语音服务";
        $("voice-hint").textContent = error.message || "";
      }
    } finally {
      state.voicePolling = false;
    }
  }

  async function voiceAction(action) {
    const character = current();
    if (!character && action === "start") { toast("先选一个角色", "info"); return; }
    try {
      const status = await api(`/api/v2/voice/${action}`, {
        method: "POST",
        body: action === "start" ? { character_id: character.id } : {},
      });
      if (status) renderVoice(status);
    } catch (error) {
      toast(error.message || "语音操作失败", "error", 6000);
    }
  }

  $("voice-toggle").addEventListener("click", async () => {
    const running = $("voice-toggle").textContent.includes("结束");
    await voiceAction(running ? "stop" : "start");
    await refreshVoice();
  });
  $("voice-mute").addEventListener("click", () => voiceAction("mute"));
  $("voice-launch").addEventListener("click", () => voiceAction("launch"));

  /* ------------------------------------------------------------------ 弹层 */
  const openSheets = new Set();
  function openSheet(id) {
    if (openSheets.size) closeAllSheets();
    closeNav();
    $("scrim").classList.remove("hidden");
    $(id).classList.remove("hidden");
    openSheets.add(id);
    if (id === "sheet-voice") voiceSheetOpen();
  }
  function closeSheet(id) {
    $(id).classList.add("hidden");
    openSheets.delete(id);
    if (id === "sheet-voice") voiceSheetClosed();
    if (!openSheets.size) $("scrim").classList.add("hidden");
  }
  function closeAllSheets() {
    for (const id of [...openSheets]) closeSheet(id);
  }
  $("scrim").addEventListener("click", closeAllSheets);
  document.addEventListener("click", (event) => {
    const closer = event.target.closest("[data-close]");
    if (closer) closeSheet(closer.dataset.close);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") { closeAllSheets(); closeNav(); }
  });

  function openNav() { document.body.classList.add("nav-open"); $("scrim").classList.remove("hidden"); }
  function closeNav() { document.body.classList.remove("nav-open"); if (!openSheets.size) $("scrim").classList.add("hidden"); }
  $("menu-btn").addEventListener("click", openNav);

  /* ------------------------------------------------------------------ 群聊设置 */
  let groupEditingId = "";

  function openGroupSheet(group) {
    const editing = Boolean(group);
    groupEditingId = editing ? group.id : "";
    const selected = new Set(editing ? group.member_ids || [] : []);
    $("group-title").textContent = editing ? "编辑群聊" : "新建群聊";
    $("group-sub").textContent = editing
      ? "改名、增减成员，不影响已有聊天记录"
      : "两位及以上 AI 才能拉群，谁接话由他们自己判断";
    $("group-name").value = editing ? group.name : "";
    $("group-error").textContent = "";
    $("group-save").textContent = editing ? "保存" : "创建群聊";
    $("group-delete").classList.toggle("hidden", !editing);

    const label = $("group-member-label");
    const roster = $("group-roster");
    const error = $("group-error");
    roster.innerHTML = "";
    const updateLabel = () => {
      label.textContent = `选择 AI 成员（至少 2 位，已选 ${selected.size} 位）`;
    };
    updateLabel();

    if (!state.characters.length) {
      const hint = document.createElement("div");
      hint.className = "group-hint";
      hint.textContent = "还没有角色，先点右上角「＋」新建角色。";
      roster.append(hint);
    }

    for (const character of state.characters) {
      const on = selected.has(character.id);
      const row = document.createElement("button");
      row.type = "button";
      row.className = "group-pick" + (on ? " is-on" : "");
      row.innerHTML = `
        <span class="avatar avatar--sm"></span>
        <span class="group-pick__body">
          <span class="group-pick__name">${escapeHtml(character.name)}</span>
          <span class="group-pick__desc">${escapeHtml((personaText(character) || "没有额外设定").slice(0, 44))}</span>
        </span>
        <span class="group-pick__check">${on ? icon("check") : ""}</span>`;
      paintAvatar(row.querySelector(".avatar"), character);
      row.addEventListener("click", () => {
        if (selected.has(character.id)) {
          selected.delete(character.id);
        } else if (selected.size >= 8) {
          error.textContent = "群成员最多 8 位。";
          return;
        } else {
          selected.add(character.id);
        }
        const nowOn = selected.has(character.id);
        row.classList.toggle("is-on", nowOn);
        row.querySelector(".group-pick__check").innerHTML = nowOn ? icon("check") : "";
        error.textContent = "";
        updateLabel();
      });
      roster.append(row);
    }

    openSheet("sheet-group");
    setTimeout(() => $("group-name").focus(), 80);
  }

  async function saveGroup() {
    //: 勾选状态在行 class 上，按角色列表顺序还原成员 id
    const picked = [];
    const rows = Array.from(document.querySelectorAll("#group-roster .group-pick"));
    rows.forEach((row, index) => {
      if (row.classList.contains("is-on") && state.characters[index]) picked.push(state.characters[index].id);
    });
    const error = $("group-error");
    if (picked.length < 2) {
      error.textContent = "群聊至少需要两位 AI 成员。";
      return;
    }
    const fallback = `${picked
      .map((id) => (state.characters.find((c) => c.id === id) || {}).name)
      .filter(Boolean)
      .slice(0, 2)
      .join("、")}的小群`;
    const name = $("group-name").value.trim() || fallback;
    const save = $("group-save");
    save.disabled = true;
    save.textContent = groupEditingId ? "保存中…" : "创建中…";
    try {
      const data = groupEditingId
        ? await api(`/api/v2/groups/${encodeURIComponent(groupEditingId)}`, { method: "PATCH", body: { name, member_ids: picked } })
        : await api("/api/v2/groups", { method: "POST", body: { name, member_ids: picked } });
      const saved = (data && data.group) || null;
      await loadGroups();
      closeSheet("sheet-group");
      if (saved) {
        if (!groupEditingId) {
          state.groupMessages.delete(saved.id);
          selectGroup(saved.id);
          toast(`「${saved.name}」已建好`, "success", 2400);
        } else {
          if (state.currentGroupId === saved.id) {
            state.currentGroupId = saved.id;
            renderHead();
            renderGroupMessages({ animate: false });
          }
          renderThreads();
          toast("群设置已保存", "success", 2000);
        }
      }
    } catch (err) {
      error.textContent = err.message || "保存失败";
    } finally {
      save.disabled = false;
      save.textContent = groupEditingId ? "保存" : "创建群聊";
    }
  }

  async function deleteGroup() {
    const group = currentGroup();
    if (!group) return;
    if (!confirm(`确定删除「${group.name}」和群里的全部消息吗？这一步不可撤销。`)) return;
    try {
      await api(`/api/v2/groups/${encodeURIComponent(group.id)}`, { method: "DELETE" });
      state.groupMessages.delete(group.id);
      state.currentGroupId = "";
      localStorage.removeItem("nexus.web.group");
      groupEditingId = "";
      closeSheet("sheet-group");
      await loadGroups();
      const first = state.groups[0];
      if (first) {
        selectGroup(first.id);
      } else if (state.characters[0]) {
        openCharacter(state.characters[0].id);
      } else {
        renderThreads();
        renderHead();
        renderMessages();
      }
      toast("群聊已删除");
    } catch (err) {
      toast(err.message || "删除失败", "error");
    }
  }

  /* ------------------------------------------------------------------ 表情包 */
  function renderMemes() {
    const grid = $("meme-grid");
    grid.innerHTML = "";
    (state.memes || []).forEach((category) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "meme-item";
      button.innerHTML = `<span class="label">${escapeHtml(category.label || category.key)}</span><span class="desc">${escapeHtml(category.description || "")}</span>`;
      button.addEventListener("click", () => {
        closeSheet("sheet-meme");
        send("", category.key);
      });
      grid.append(button);
    });
  }
  $("meme-btn").addEventListener("click", () => openSheet("sheet-meme"));

  /* ------------------------------------------------------------------ 资料 / 头像 */
  function fillPalette(active) {
    const palette = $("palette");
    palette.innerHTML = "";
    for (const color of SWATCHES) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "swatch" + (color === active ? " is-active" : "");
      button.style.background = color;
      button.dataset.color = color;
      button.title = "用作头像底色";
      button.addEventListener("click", () => {
        palette.querySelectorAll(".swatch").forEach((n) => n.classList.remove("is-active"));
        button.classList.add("is-active");
      });
      palette.append(button);
    }
  }

  function paintProfileAvatar(character, previewUrl) {
    const node = $("avatar-pick");
    node.innerHTML = "";
    const url = previewUrl || (character && character.avatar_url) || "";
    if (url) {
      node.style.background = "#0b0f16";
      const img = document.createElement("img");
      img.src = url;
      img.alt = "头像预览";
      node.append(img);
    } else {
      const color = (character && character.avatar_color) || gradientFor((character && character.name) || "?");
      node.style.background = color;
      node.textContent = initial((character && character.name) || "?");
    }
  }

  function openProfile(character) {
    state.profile = { character, isNew: !character };
    state.avatarDirty = null;
    $("profile-title").textContent = character ? "角色资料" : "新建角色";
    $("profile-name").value = character ? character.name : "";
    $("profile-persona").value = character ? character.persona || "" : "";
    $("profile-greeting").value = character ? character.greeting || "" : "";
    fillPalette(character ? character.avatar_color : SWATCHES[0]);
    paintProfileAvatar(character, "");
    $("avatar-clear").textContent = character && character.avatar_url ? "恢复为纯色头像" : "还没有头像图片";
    openSheet("sheet-profile");
    setTimeout(() => $("profile-name").focus(), 60);
  }

  $("open-profile").addEventListener("click", () => {
    if (currentGroup()) { openGroupSheet(currentGroup()); return; }
    const character = current();
    if (!character) { openProfile(null); return; }
    openProfile(character);
  });
  $("new-character").addEventListener("click", () => openProfile(null));

  $("avatar-pick").addEventListener("click", () => $("avatar-file").click());
  $("avatar-file").addEventListener("change", async (event) => {
    const file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (!file) return;
    try {
      const dataUrl = await cropSquare(file, 512);
      state.avatarDirty = dataUrl;
      paintProfileAvatar(state.profile && state.profile.character, dataUrl);
      $("avatar-clear").textContent = "恢复为纯色头像";
    } catch (error) {
      toast("这张图片读不出来：" + (error.message || ""), "error");
    }
  });
  $("avatar-clear").addEventListener("click", () => {
    state.avatarDirty = "";
    const character = state.profile && state.profile.character;
    paintProfileAvatar(character ? Object.assign({}, character, { avatar_url: "" }) : null, "");
    $("avatar-clear").textContent = "已设为纯色";
  });

  function cropSquare(file, size) {
    return new Promise((resolve, reject) => {
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => {
        try {
          const side = Math.min(img.naturalWidth, img.naturalHeight);
          const sx = (img.naturalWidth - side) / 2;
          const sy = (img.naturalHeight - side) / 2;
          const canvas = document.createElement("canvas");
          canvas.width = size;
          canvas.height = size;
          const ctx = canvas.getContext("2d");
          ctx.drawImage(img, sx, sy, side, side, 0, 0, size, size);
          // JPEG 比 PNG 小一个数量级，512 见方通常几十 KB，不会顶到上传上限
          resolve(canvas.toDataURL("image/jpeg", 0.92));
        } catch (error) { reject(error); }
        finally { URL.revokeObjectURL(url); }
      };
      img.onerror = () => { URL.revokeObjectURL(url); reject(new Error("不支持的图片格式")); };
      img.src = url;
    });
  }

  $("profile-save").addEventListener("click", async () => {
    const name = $("profile-name").value.trim();
    if (!name) { toast("名字不能为空", "info"); return; }
    const persona = $("profile-persona").value.trim();
    const greeting = $("profile-greeting").value.trim();
    const active = $("palette").querySelector(".swatch.is-active");
    const color = active ? active.dataset.color : "";
    const saveBtn = $("profile-save");
    saveBtn.disabled = true;
    saveBtn.textContent = "保存中…";
    try {
      let character = state.profile && state.profile.character;
      if (character) {
        await api(`/api/v2/characters/${encodeURIComponent(character.id)}`, {
          method: "PATCH",
          body: { name, persona, greeting, avatar_color: color },
        });
      } else {
        const data = await api("/api/v2/characters", {
          method: "POST",
          body: { name, persona, greeting, avatar_color: color },
        });
        character = data && data.character;
      }
      if (character && state.avatarDirty !== null) {
        const body = state.avatarDirty
          ? { character_id: character.id, image: state.avatarDirty }
          : { character_id: character.id, clear: true };
        await api("/api/avatar", { method: "POST", body });
      }
      await loadState(character ? character.id : state.currentId);
      closeSheet("sheet-profile");
      toast("已保存", "success", 2000);
    } catch (error) {
      toast(error.message || "保存失败", "error", 6000);
    } finally {
      saveBtn.disabled = false;
      saveBtn.textContent = "保存";
    }
  });

  /* ------------------------------------------------------------------ 启动 */
  async function loadState(preferId = "") {
    const data = await api("/api/state");
    state.characters = Array.isArray(data && data.characters) ? data.characters : [];
    state.memes = Array.isArray(data && data.memes) ? data.memes : [];
    renderMemes();
    try { await loadGroups(); } catch (_) { state.groups = []; }
    els.statusDot.className = "dot ok";
    els.statusText.textContent = data && data.web && data.web.lan ? "已连接 · 局域网可访问" : "已连接 · 仅本机";
    const wantedGroup = !preferId
      ? (state.currentGroupId || localStorage.getItem("nexus.web.group") || "")
      : "";
    if (wantedGroup && state.groups.some((g) => g.id === wantedGroup)) {
      renderThreads();
      selectGroup(wantedGroup);
      return;
    }
    const wanted = preferId || state.currentId || localStorage.getItem("nexus.web.current") || "";
    const exists = state.characters.some((c) => c.id === wanted);
    state.currentId = exists ? wanted : (state.characters[0] ? state.characters[0].id : "");
    state.currentGroupId = "";
    updateComposerTip();
    renderThreads();
    renderHead();
    if (state.currentId) await openCharacter(state.currentId, { force: true });
    else renderMessages();
  }

  function autoGrow() {
    const input = els.input;
    input.style.height = "auto";
    input.style.height = Math.min(148, input.scrollHeight) + "px";
    const length = input.value.length;
    els.count.textContent = String(length);
    els.count.classList.toggle("is-over", length > 4000);
  }

  async function silentRefresh() {
    if (document.visibilityState !== "visible" || state.busy) return;
    try {
      const data = await api("/api/state");
      if (!data || !Array.isArray(data.characters)) return;
      const signature = JSON.stringify(data.characters.map((c) => [c.id, c.name, c.avatar_url, c.avatar_color]));
      const before = JSON.stringify(state.characters.map((c) => [c.id, c.name, c.avatar_url, c.avatar_color]));
      if (signature !== before) {
        state.characters = data.characters;
        state.memes = Array.isArray(data.memes) ? data.memes : state.memes;
        renderThreads();
        renderHead();
        renderMemes();
      }
      try {
        const groupsBefore = JSON.stringify(state.groups.map((g) => [g.id, g.name, (g.member_ids || []).join(","), g.last_message && g.last_message.created_at]));
        await loadGroups();
        const groupsAfter = JSON.stringify(state.groups.map((g) => [g.id, g.name, (g.member_ids || []).join(","), g.last_message && g.last_message.created_at]));
        if (groupsBefore !== groupsAfter) renderThreads();
      } catch (_) {}
      if (state.currentGroupId) {
        //: 群聊没有对外接口改动，只补一次历史，避免错过桌面端发的消息
        try {
          const data2 = await api(`/api/v2/groups/${encodeURIComponent(state.currentGroupId)}/messages?limit=200`);
          const list2 = Array.isArray(data2 && data2.messages) ? data2.messages : [];
          if (list2.length > groupListOf(state.currentGroupId).length) {
            state.groupMessages.set(state.currentGroupId, list2);
            renderGroupMessages({ forceBottom: false, animate: false });
            renderThreads();
          }
        } catch (_) {}
        return;
      }
      const id = state.currentId;
      if (!id) return;
      const history = await api(`/api/history?character_id=${encodeURIComponent(id)}`);
      const list = Array.isArray(history && history.messages) ? history.messages : [];
      if (list.length > listOf(id).length) {
        state.messages.set(id, list);
        renderMessages({ forceBottom: false, animate: false });
        renderThreads();
      }
    } catch (_) { /* 静默失败，不影响使用 */ }
  }

  function bind() {
    els.input.addEventListener("input", autoGrow);
    els.input.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        send(els.input.value);
      }
    });
    els.send.addEventListener("click", () => send(els.input.value));
    els.mic.addEventListener("click", toggleRecording);
    $("reload-btn").addEventListener("click", () => {
      if (state.currentGroupId) loadGroupHistory(state.currentGroupId, { force: true });
      else if (state.currentId) openCharacter(state.currentId, { force: true });
    });
    $("new-group").addEventListener("click", () => openGroupSheet(null));
    $("group-settings").addEventListener("click", () => openGroupSheet(currentGroup()));
    $("group-save").addEventListener("click", saveGroup);
    $("group-delete").addEventListener("click", deleteGroup);
    $("voice-btn").addEventListener("click", () => openSheet("sheet-voice"));
    $("search").addEventListener("input", (event) => { state.filter = event.target.value; renderThreads(); });
    window.addEventListener("beforeunload", () => { stopSpeaking(); if (state.recording) state.recording.cancel(); });
    setInterval(silentRefresh, 15000);
  }

  async function boot() {
    bind();
    setSendBusy(false);
    if (!window.isSecureContext) {
      $("composer-tip").textContent = "当前是 HTTP 访问：朗读可用，录音需要 HTTPS（本机 127.0.0.1 除外）";
    }
    $("menu-btn").innerHTML = icon("menu");
    $("reload-btn").innerHTML = icon("refresh");
    $("new-character").innerHTML = icon("plus");
    $("new-group").innerHTML = icon("group");
    $("group-settings").innerHTML = icon("gear");
    $("meme-btn").innerHTML = icon("smile");
    $("mic-btn").innerHTML = icon("mic");
    $("voice-btn").innerHTML = icon("phone") + "<span>语音</span>";
    $("jump-bottom").innerHTML = icon("down");
    document.querySelectorAll(".icon-btn[data-close]").forEach((node) => { node.innerHTML = icon("close"); });
    try {
      await loadState();
    } catch (error) {
      els.statusDot.className = "dot bad";
      els.statusText.textContent = "连接失败";
      els.stream.innerHTML = `<div class="empty"><div class="empty__orb"></div><div class="empty__title">连不上本机软件</div><div class="empty__hint">${escapeHtml(error.message || "")}<br>确认桌面端正在运行，然后刷新页面</div></div>`;
      if (/口令|token|401/i.test(error.message || "")) askToken();
    }
  }

  function askToken() {
    const value = prompt("这个页面设置了访问口令，请输入：");
    if (!value) return;
    token = value.trim();
    localStorage.setItem("nexus.web.token", token);
    location.reload();
  }

  boot();
})();
