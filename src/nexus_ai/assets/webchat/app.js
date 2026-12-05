/* ZF AI 网页聊天前端（无依赖，靠 SSE 逐字显示） */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const els = {
    list: $("character-list"),
    messages: $("messages"),
    input: $("input"),
    send: $("send-btn"),
    name: $("character-name"),
    tag: $("character-tag"),
    avatar: $("avatar"),
    statusDot: $("status-dot"),
    statusText: $("status-text"),
    sheet: $("meme-sheet"),
    grid: $("meme-grid"),
    scrim: $("scrim"),
    toast: $("toast"),
    hint: $("hint"),
  };

  const store = {
    get(k, d) { try { return localStorage.getItem(k) ?? d; } catch { return d; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch {} },
  };

  const params = new URLSearchParams(location.search);
  const queryToken = params.get("token") || "";
  if (queryToken) {
    store.set("nexus.web.token", queryToken);
    // 把口令从地址栏里拿掉，刷新仍可用
    const clean = new URL(location.href);
    clean.searchParams.delete("token");
    history.replaceState(null, "", clean.pathname + clean.search);
  }

  const state = {
    tokenRequired: false,
    characters: [],
    memes: [],
    current: null,
    streaming: false,
    abort: null,
    lastSignature: "",
  };

  const palette = ["#6ea8fe", "#9b8cff", "#3fb950", "#d29922", "#ff7b72", "#39c5bb", "#c084fc", "#f0883e"];

  function colorFor(c) {
    const raw = (c && c.avatar_color) || "";
    if (/^#[0-9a-f]{6}$/i.test(raw)) return raw;
    let h = 0;
    const s = (c && (c.id || c.name)) || "?";
    for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 997;
    return palette[h % palette.length];
  }

  function withToken(url) {
    const token = store.get("nexus.web.token", "");
    if (!token) return url;
    return url + (url.includes("?") ? "&" : "?") + "token=" + encodeURIComponent(token);
  }

  async function api(path, options = {}) {
    const res = await fetch(withToken(path), {
      ...options,
      headers: { "Content-Type": "application/json", "X-Access-Token": store.get("nexus.web.token", ""), ...(options.headers || {}) },
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 401) throw new Error("需要访问口令");
    if (!res.ok) throw new Error(data.error || `请求失败（${res.status}）`);
    return data;
  }

  function toast(msg) {
    els.toast.textContent = msg;
    els.toast.classList.remove("hidden");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => els.toast.classList.add("hidden"), 3600);
  }

  function setStatus(text, kind) {
    els.statusText.textContent = text;
    els.statusDot.className = "dot" + (kind ? " " + kind : "");
  }

  function askToken(message) {
    const input = prompt(message || "这个网页需要访问口令（软件「设置 → 网页聊天」里可以看到）：", "");
    if (input) {
      store.set("nexus.web.token", input.trim());
      location.reload();
    }
  }

  function nearBottom() {
    const el = els.messages;
    return el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  }
  function scrollToBottom() {
    els.messages.scrollTop = els.messages.scrollHeight;
  }

  // ------------------------------------------------------------------
  // 渲染
  // ------------------------------------------------------------------
  function renderCharacters() {
    els.list.innerHTML = "";
    state.characters.forEach((c) => {
      const li = document.createElement("li");
      li.dataset.id = c.id;
      if (state.current && c.id === state.current.id) li.classList.add("active");
      const av = document.createElement("div");
      av.className = "mini-avatar";
      av.style.background = colorFor(c);
      av.textContent = (c.name || "?").trim().charAt(0) || "?";
      const box = document.createElement("div");
      box.style.minWidth = "0";
      const name = document.createElement("div");
      name.className = "name";
      name.textContent = c.name;
      const desc = document.createElement("div");
      desc.className = "desc";
      desc.textContent = c.persona || (c.tags || []).join(" · ") || "点击聊天";
      box.append(name, desc);
      li.append(av, box);
      li.onclick = () => selectCharacter(c.id);
      els.list.append(li);
    });
  }

  function bubbleRow(role, content, attachments, meta) {
    const row = document.createElement("div");
    row.className = "row " + (role === "user" ? "user" : "ai");
    const bubble = document.createElement("div");
    bubble.className = "bubble";
    const text = document.createElement("span");
    text.className = "text";
    text.textContent = content || "";
    bubble.append(text);
    const imgs = document.createElement("div");
    imgs.className = "imgs";
    (attachments || []).forEach((a) => {
      if (!a || !a.url) return;
      const img = document.createElement("img");
      img.src = a.url;
      img.alt = a.name || "图片";
      img.loading = "lazy";
      imgs.append(img);
    });
    if (imgs.children.length) bubble.append(imgs);
    if (meta) {
      const m = document.createElement("span");
      m.className = "meta";
      m.textContent = meta;
      bubble.append(m);
    }
    row.append(bubble);
    els.messages.append(row);
    return { row, bubble, text, imgs };
  }

  function renderMessages(messages) {
    els.messages.innerHTML = "";
    if (!messages.length && state.current) {
      if (state.current.greeting) {
        bubbleRow("assistant", state.current.greeting, [], "开场白");
      } else {
        const empty = document.createElement("div");
        empty.className = "hint";
        empty.textContent = "还没有聊天记录，说句话开始吧";
        els.messages.append(empty);
      }
      return;
    }
    messages.forEach((m) => {
      if (m.role === "assistant" && !m.content && !(m.attachments || []).length) return;
      bubbleRow(m.role, m.content, m.attachments, "");
    });
    scrollToBottom();
  }

  function signature(messages) {
    return `${messages.length}:${messages[messages.length - 1]?.id || ""}`;
  }

  async function loadHistory(cid, { silent = false } = {}) {
    try {
      const data = await api(`/api/history?character_id=${encodeURIComponent(cid)}`);
      const messages = data.messages || [];
      const sig = signature(messages);
      if (silent && sig === state.lastSignature) return;
      const stick = nearBottom();
      const prevTop = els.messages.scrollTop;
      const prevHeight = els.messages.scrollHeight;
      state.lastSignature = sig;
      renderMessages(messages);
      if (stick) scrollToBottom();
      else els.messages.scrollTop = prevTop + (els.messages.scrollHeight - prevHeight);
    } catch (err) {
      if (!silent) toast(err.message);
    }
  }

  // ------------------------------------------------------------------
  // 角色
  // ------------------------------------------------------------------
  async function selectCharacter(cid) {
    if (state.streaming) return;
    const c = state.characters.find((x) => x.id === cid);
    if (!c) return;
    state.current = c;
    store.set("nexus.web.character", cid);
    renderCharacters();
    els.name.textContent = c.name;
    els.tag.textContent = c.persona || (c.tags || []).join(" · ") || "在线";
    els.avatar.textContent = c.name.trim().charAt(0) || "?";
    els.avatar.style.background = colorFor(c);
    document.body.classList.remove("nav-open");
    els.scrim.classList.add("hidden");
    state.lastSignature = "";
    await loadHistory(cid);
    els.input.focus();
  }

  // ------------------------------------------------------------------
  // 发送
  // ------------------------------------------------------------------
  function setStreaming(on) {
    state.streaming = on;
    els.send.textContent = on ? "停止" : "发送";
    els.send.classList.toggle("stop", on);
  }

  function parseSSE(buffer, onEvent) {
    let idx;
    while ((idx = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      let event = "message";
      const dataLines = [];
      block.split("\n").forEach((line) => {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      });
      if (!dataLines.length) continue;
      try {
        onEvent(event, JSON.parse(dataLines.join("\n")));
      } catch {}
    }
    return buffer;
  }

  async function send(text, memeCategory) {
    if (state.streaming) return;
    const c = state.current;
    if (!c) return toast("先选择一个角色");
    const content = (text || "").trim();
    if (!content && !memeCategory) return;

    const stick = nearBottom();
    bubbleRow("user", content || "（发了一张表情包）", [], "");
    if (stick) scrollToBottom();
    els.input.value = "";
    autoGrow();
    setStreaming(true);

    let live = bubbleRow("assistant", "", [], "");
    live.text.innerHTML = '<span class="typing"><i></i><i></i><i></i></span>';
    live.text.parentElement.classList.add("streaming");
    scrollToBottom();

    const controller = new AbortController();
    state.abort = controller;
    let buffer = "";
    let gotChunk = false;

    try {
      const res = await fetch(withToken("/api/chat"), {
        method: "POST",
        signal: controller.signal,
        headers: {
          "Content-Type": "application/json",
          "X-Access-Token": store.get("nexus.web.token", ""),
        },
        body: JSON.stringify({
          character_id: c.id,
          text: content,
          meme_category: memeCategory || "",
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.error || `发送失败（${res.status}）`);
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder("utf-8");
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        buffer = parseSSE(buffer, (event, data) => {
          if (event === "chunk") {
            if (!gotChunk) {
              gotChunk = true;
              live.text.textContent = "";
            }
            live.text.textContent += data.text || "";
            if (nearBottom()) scrollToBottom();
          } else if (event === "error") {
            toast(data.error || "生成失败");
          }
        });
      }
    } catch (err) {
      if (err.name !== "AbortError") {
        toast(err.message || "连接中断");
        if ((err.message || "").includes("口令")) askToken(err.message);
      }
    } finally {
      state.abort = null;
      setStreaming(false);
      await loadHistory(c.id, { silent: false });
    }
  }

  function cancel() {
    if (!state.streaming || !state.current) return;
    if (state.abort) state.abort.abort();
    api("/api/cancel", {
      method: "POST",
      body: JSON.stringify({ character_id: state.current.id }),
    }).catch(() => {});
  }

  // ------------------------------------------------------------------
  // 表情包
  // ------------------------------------------------------------------
  function openSheet() {
    els.grid.innerHTML = "";
    if (!state.memes.length) {
      const p = document.createElement("div");
      p.className = "hint";
      p.textContent = "软件里还没有可用的表情包资源";
      els.grid.append(p);
    }
    state.memes.forEach((m) => {
      const btn = document.createElement("button");
      btn.className = "meme-item";
      btn.type = "button";
      const label = document.createElement("div");
      label.className = "label";
      label.textContent = `# ${m.label}`;
      const desc = document.createElement("div");
      desc.className = "desc";
      desc.textContent = `${m.description || ""}（${m.count} 张）`;
      btn.append(label, desc);
      btn.onclick = () => {
        closeSheet();
        send(els.input.value, m.key);
      };
      els.grid.append(btn);
    });
    els.sheet.classList.remove("hidden");
    els.scrim.classList.remove("hidden");
  }
  function closeSheet() {
    els.sheet.classList.add("hidden");
    if (!document.body.classList.contains("nav-open")) els.scrim.classList.add("hidden");
  }

  function autoGrow() {
    els.input.style.height = "auto";
    els.input.style.height = Math.min(els.input.scrollHeight, 132) + "px";
  }

  // ------------------------------------------------------------------
  // 初始化
  // ------------------------------------------------------------------
  async function boot() {
    try {
      const data = await api("/api/state");
      state.characters = data.characters || [];
      state.memes = data.memes || [];
      state.tokenRequired = !!(data.web && data.web.token_required);
      setStatus(`已连接 · ${data.web && data.web.lan ? "局域网可见" : "仅本机"}`, "ok");
      els.hint.textContent = `ZF AI ${data.version || ""} · 对话与桌面端共用同一份历史`;
      renderCharacters();
      if (!state.characters.length) {
        els.name.textContent = "还没有角色";
        els.tag.textContent = "请先在桌面软件里创建一个人格";
        return;
      }
      const saved = store.get("nexus.web.character", "");
      const target = state.characters.find((c) => c.id === saved) || state.characters[0];
      await selectCharacter(target.id);
    } catch (err) {
      setStatus(err.message.includes("口令") ? "需要口令" : "连接失败", "bad");
      toast(err.message);
      els.name.textContent = "打不开";
      els.tag.textContent = err.message;
      if (err.message.includes("口令")) askToken(err.message);
    }

    setInterval(() => {
      if (!state.current || state.streaming) return;
      loadHistory(state.current.id, { silent: true });
    }, 10000);
  }

  els.send.onclick = () => (state.streaming ? cancel() : send(els.input.value, ""));
  els.input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      send(els.input.value, "");
    }
  });
  els.input.addEventListener("input", autoGrow);
  $("meme-btn").onclick = openSheet;
  $("meme-btn-top").onclick = openSheet;
  $("meme-close").onclick = closeSheet;
  els.scrim.onclick = () => {
    closeSheet();
    document.body.classList.remove("nav-open");
    els.scrim.classList.add("hidden");
  };
  $("menu-btn").onclick = () => {
    document.body.classList.add("nav-open");
    els.scrim.classList.remove("hidden");
  };

  boot();
})();
