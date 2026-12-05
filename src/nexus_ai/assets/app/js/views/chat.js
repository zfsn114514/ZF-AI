/* 对话视图：角色列表 + 消息流 + 输入区。 */

import { api, streamChat } from "../api.js";
import { state, currentCharacter, selectCharacter, loadHistory, loadCharacters, subscribe } from "../store.js";
import {
  $, $$, el, icon, avatarHtml, avatarNode, renderMarkdown, escapeHtml, toast, relTime, openSheet, copyText,
} from "../ui.js";

let cleanupFns = [];

export function disposeChat() {
  for (const fn of cleanupFns) {
    try { fn(); } catch (_) {}
  }
  cleanupFns = [];
}

export async function renderChat(root) {
  disposeChat();
  root.innerHTML = "";
  const view = el("div", { class: "chat" });
  root.append(view);

  /* ---------- 左列 ---------- */
  const threads = el("aside", { class: "threads" });
  const head = el("div", { class: "threads__head" }, [
    el("div", { class: "threads__title" }, [
      el("h2", { text: "对话" }),
      el("span", { text: `${state.characters.length} 位角色` }),
    ]),
    el("div", { class: "searchbox" }, [
      el("span", { html: icon("search") }),
      el("input", { type: "search", placeholder: "搜索角色…", "aria-label": "搜索角色" }),
    ]),
  ]);
  const list = el("div", { class: "threads__list" });
  threads.append(head, list);

  /* ---------- 右列 ---------- */
  const thread = el("section", { class: "thread" });
  const threadHead = el("header", { class: "thread__head" });
  const messages = el("div", { class: "messages", id: "message-scroll" });
  const stream = el("div", { class: "stream" });
  messages.append(stream);

  const composer = el("div", { class: "composer" });
  const composerInner = el("div", { class: "composer__inner" });
  const box = el("div", { class: "composer__box" });
  const textarea = el("textarea", {
    rows: "1",
    placeholder: "说点什么…   Enter 发送 · Shift+Enter 换行",
    "aria-label": "消息输入框",
  });
  const side = el("div", { class: "composer__side" });
  const memeBtn = el("button", { class: "composer__btn", title: "发个表情", html: icon("smile") });
  const sendBtn = el("button", { class: "send", title: "发送", html: icon("send") });
  side.append(memeBtn, sendBtn);
  box.append(textarea, side);
  const hint = el("div", { class: "composer__hint" }, [
    el("span", { html: "<kbd>Enter</kbd> 发送" }),
    el("span", { html: "<kbd>Shift</kbd> + <kbd>Enter</kbd> 换行" }),
    el("span", { class: "grow" }),
    el("span", { class: "composer__count", text: "0" }),
  ]);
  composerInner.append(box, hint);
  composer.append(composerInner);
  thread.append(threadHead, messages, composer);
  view.append(threads, thread);

  /* ---------- 状态 ---------- */
  let filter = "";
  let abort = null;
  let streaming = false;
  let memesLoaded = false;
  let memeCategories = [];

  /* ---------- 左列渲染 ---------- */
  function renderThreads() {
    list.innerHTML = "";
    const items = state.characters.filter(
      (c) => !filter || `${c.name}${c.tags.join("")}`.toLowerCase().includes(filter.toLowerCase()),
    );
    if (!items.length) {
      list.append(
        el("div", { class: "empty", style: "padding:40px 12px" }, [
          el("div", { class: "empty__orb", style: "width:52px;height:52px" }),
          el("div", { class: "empty__title", text: filter ? "没有匹配的角色" : "还没有角色" }),
          el("div", { class: "empty__hint", text: filter ? "换个关键词试试" : "去「角色」页创建一个吧" }),
        ]),
      );
      return;
    }
    for (const character of items) {
      const active = character.id === state.currentId;
      const node = el("button", { class: `thread-item${active ? " is-active" : ""}` }, [
        avatarNode(character.name, { url: character.avatar_url, color: character.avatar_color }),
        el("span", { class: "thread-item__body" }, [
          el("span", { class: "thread-item__top" }, [
            el("span", { class: "thread-item__name", text: character.name }),
            el("span", { class: "thread-item__time", text: lastSeen(character) }),
          ]),
          el("span", { class: "thread-item__snippet", text: character.greeting || character.persona || "开始聊天吧" }),
        ]),
        active ? el("span", { class: "thread-item__badge" }) : null,
      ]);
      node.addEventListener("click", () => {
        if (character.id === state.currentId) return;
        selectCharacter(character.id);
        location.hash = "#/chat";
        renderChat(root);
      });
      list.append(node);
    }
  }

  function lastSeen(character) {
    const list = state.messages.get(character.id);
    if (list && list.length) {
      const last = list[list.length - 1];
      return relTime(last.timestamp);
    }
    return character.relationship?.stage ? stageLabel(character.relationship.stage) : "";
  }

  /* ---------- 会话头 ---------- */
  function renderHead() {
    const character = currentCharacter();
    threadHead.innerHTML = "";
    if (!character) {
      threadHead.append(el("div", { class: "thread__name", text: "还没有角色" }));
      return;
    }
    const rel = character.relationship || {};
    threadHead.append(
      avatarNode(character.name, { url: character.avatar_url, color: character.avatar_color }),
      el("div", { class: "thread__ident" }, [
        el("div", { class: "thread__name", text: character.name }),
        el("div", { class: "thread__meta" }, [
          el("span", { class: "chip chip--mint", html: '<span class="chip__dot"></span>在线' }),
          el("span", { text: rel.stage ? stageLabel(rel.stage) : "初次见面" }),
          character.model_id ? el("span", { class: "faint", text: character.model_id }) : null,
        ]),
      ]),
      el("div", { class: "thread__actions" }, [
        el("button", {
          class: "btn btn--sm",
          html: `${icon("brain")}<span>记忆</span>`,
          onclick: () => { location.hash = "#/memories"; },
        }),
        el("button", {
          class: "btn btn--sm",
          html: `${icon("book")}<span>日记</span>`,
          onclick: () => { location.hash = "#/journal"; },
        }),
        el("button", {
          class: "btn btn--sm btn--icon",
          html: icon("refresh"),
          title: "重新加载对话",
          onclick: async () => {
            if (!character) return;
            await loadHistory(character.id, { force: true });
            renderMessages();
          },
        }),
      ]),
    );
  }

  /* ---------- 消息渲染 ---------- */
  function renderMessages({ animate = true } = {}) {
    stream.innerHTML = "";
    const character = currentCharacter();
    if (!character) return;
    const list = state.messages.get(character.id) || [];
    if (!list.length) {
      stream.append(
        el("div", { class: "empty", style: "padding:90px 20px" }, [
          el("div", { class: "empty__orb" }),
          el("div", { class: "empty__title", text: `和 ${character.name} 的第一句话` }),
          el("div", { class: "empty__hint", text: character.greeting || "打个招呼，故事就开始了。" }),
          character.greeting
            ? el("button", {
                class: "btn btn--sm",
                text: "用这句开场",
                onclick: () => { textarea.value = character.greeting; autoGrow(); textarea.focus(); },
              })
            : null,
        ]),
      );
      return;
    }
    stream.append(
      el("div", { class: "dayline" }, [el("span", { text: "今天" })]),
    );
    for (const message of list) {
      stream.append(messageNode(message, character, animate));
    }
    scrollToBottom(false);
  }

  function messageNode(message, character, animate = true) {
    const isUser = message.role === "user";
    const isSystem = message.role === "system";
    const wrap = el("div", {
      class: `msg ${isUser ? "msg--user" : isSystem ? "msg--system" : "msg--ai"}`,
      "data-id": message.id || "",
    });
    if (!animate) wrap.style.animation = "none";

    if (isSystem) {
      wrap.append(el("div", { class: "msg__bubble", text: message.content }));
      return wrap;
    }

    const who = el("div", { class: "msg__who" }, [
      isUser ? null : el("b", { text: character.name }),
      el("span", { text: message.timestamp || "" }),
    ]);
    const bubble = el("div", {
      class: `msg__bubble${message.error ? " is-error" : ""}`,
      "data-content": "1",
    });
    bubble.innerHTML = renderMarkdown(message.content || "");
    if (!message.content && message.streaming) {
      bubble.innerHTML = '<span class="typing"><i></i><i></i><i></i></span>';
    } else if (!message.content && !message.error) {
      bubble.classList.add("is-empty");
      bubble.innerHTML = '<span class="msg__placeholder">……</span>';
    }

    const body = el("div", { class: "msg__body" }, [who, bubble]);

    if (message.thinking) {
      const details = el("details", { class: "think" }, [
        el("summary", { text: `思考过程 · ${message.thinking.length} 字` }),
        el("div", { class: "think__body", text: message.thinking }),
      ]);
      body.append(details);
    }

    if (message.attachments && message.attachments.length) {
      const grid = el("div", { class: "attachments" });
      for (const attachment of message.attachments) {
        if (!attachment.url) continue;
        grid.append(el("img", { src: attachment.url, alt: attachment.name || "图片", title: attachment.name }));
      }
      body.append(grid);
    }

    if (!message.streaming) {
      const ops = el("div", { class: "msg__ops" });
      ops.append(
        el("button", {
          text: "复制",
          onclick: () => copyText(message.content || "").then(() => toast("已复制")),
        }),
      );
      if (message.error) {
        ops.append(
          el("button", { text: "重试", onclick: () => retryLast() }),
        );
      }
      body.append(ops);
    }

    wrap.append(
      avatarNode(isUser ? "我" : character.name, {
        url: isUser ? "" : character.avatar_url,
        color: isUser ? "linear-gradient(135deg,#3b4252,#2a2f3a)" : character.avatar_color,
        size: "sm",
        cls: "msg__avatar",
      }),
      body,
    );
    return wrap;
  }

  function scrollToBottom(force = true) {
    const nearBottom = messages.scrollHeight - messages.scrollTop - messages.clientHeight < 160;
    if (force || nearBottom) {
      requestAnimationFrame(() => { messages.scrollTop = messages.scrollHeight; });
    }
  }

  /* ---------- 发送 ---------- */
  function autoGrow() {
    textarea.style.height = "auto";
    textarea.style.height = `${Math.min(textarea.scrollHeight, 180)}px`;
    const count = hint.querySelector(".composer__count");
    const length = textarea.value.length;
    count.textContent = String(length);
    count.classList.toggle("is-over", length > 4000);
  }

  function setStreaming(value) {
    streaming = value;
    sendBtn.classList.toggle("is-stop", value);
    sendBtn.innerHTML = value ? icon("stop") : icon("send");
    sendBtn.title = value ? "停止生成" : "发送";
  }

  async function retryLast() {
    const character = currentCharacter();
    if (!character) return;
    const list = state.messages.get(character.id) || [];
    let lastUser = null;
    for (let i = list.length - 1; i >= 0; i -= 1) {
      if (list[i].role === "user") { lastUser = list[i]; break; }
    }
    if (!lastUser) return;
    // 去掉失败的回复，重发上一条用户消息
    while (list.length && list[list.length - 1].role !== "user") list.pop();
    renderMessages();
    await deliver(lastUser.content, { skipUserBubble: true });
  }

  async function deliver(text, { skipUserBubble = false, memeCategory = "" } = {}) {
    const character = currentCharacter();
    if (!character || streaming) return;
    const list = state.messages.get(character.id) || [];
    if (!skipUserBubble) {
      list.push({
        id: `local-${Date.now()}`,
        role: "user",
        content: text,
        timestamp: nowHHMM(),
        attachments: [],
      });
    }
    const reply = {
      id: `local-a-${Date.now()}`,
      role: "assistant",
      content: "",
      timestamp: nowHHMM(),
      thinking: "",
      streaming: true,
      attachments: [],
    };
    list.push(reply);
    state.messages.set(character.id, list);
    renderMessages();
    setStreaming(true);
    abort = new AbortController();

    try {
      await streamChat({
        characterId: character.id,
        text,
        memeCategory,
        signal: abort.signal,
        onChunk: (delta) => {
          reply.content += delta;
          const bubble = stream.querySelector(`[data-id="${reply.id}"] [data-content]`);
          if (bubble) {
            bubble.innerHTML = renderMarkdown(reply.content) + '<span class="caret"></span>';
          }
          scrollToBottom(false);
        },
        onThinking: (delta) => {
          reply.thinking += delta;
          const node = stream.querySelector(`[data-id="${reply.id}"]`);
          if (!node) return;
          let details = node.querySelector(".think");
          if (!details) {
            details = el("details", { class: "think", open: "" }, [
              el("summary", { text: "思考过程" }),
              el("div", { class: "think__body" }),
            ]);
            node.querySelector(".msg__body").insertBefore(details, node.querySelector(".msg__ops, .attachments"));
          }
          details.querySelector(".think__body").textContent = reply.thinking;
        },
        onDone: (message) => {
          if (message) {
            Object.assign(reply, message, { streaming: false });
            if (message.attachments) reply.attachments = message.attachments;
          } else {
            reply.streaming = false;
          }
          renderMessages({ animate: false });
          refreshCharacterStats(character.id);
        },
        onError: (error) => {
          reply.streaming = false;
          reply.error = error;
          if (!reply.content) reply.content = error;
          renderMessages({ animate: false });
          toast(error, "error", 5000);
        },
      });
    } catch (error) {
      if (error.name === "AbortError") {
        reply.streaming = false;
        if (!reply.content) {
          reply.content = "（已停止生成）";
          reply.role = "system";
        }
        renderMessages({ animate: false });
      } else {
        reply.streaming = false;
        reply.error = error.message || String(error);
        if (!reply.content) reply.content = reply.error;
        renderMessages({ animate: false });
        toast(reply.error, "error", 5000);
      }
    } finally {
      abort = null;
      setStreaming(false);
      textarea.focus();
    }
  }

  function nowHHMM() {
    const d = new Date();
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }

  async function refreshCharacterStats(characterId) {
    try {
      const data = await api.characters();
      const fresh = (data.characters || []).find((c) => c.id === characterId);
      if (fresh) Object.assign(state.characters.find((c) => c.id === characterId) || {}, fresh);
      renderThreads();
    } catch (_) {}
  }

  async function send() {
    const text = textarea.value.trim();
    if (!text || streaming) return;
    if (!currentCharacter()) { toast("先创建一个角色", "info"); return; }
    textarea.value = "";
    autoGrow();
    await deliver(text);
  }

  /* ---------- 表情 ---------- */
  async function toggleMemePop() {
    const existing = composerInner.querySelector(".meme-pop");
    if (existing) { existing.remove(); return; }
    if (!memesLoaded) {
      try {
        const data = await api.get("/api/state");
        memeCategories = data.memes || [];
        memesLoaded = true;
      } catch (_) { memeCategories = []; }
    }
    const pop = el("div", { class: "meme-pop" }, [
      el("div", { class: "meme-pop__title", text: "表情包" }),
    ]);
    const grid = el("div", { class: "meme-pop__grid" });
    if (!memeCategories.length) {
      grid.append(el("div", { class: "muted", style: "padding:8px;font-size:12px", text: "还没有表情包分类" }));
    }
    for (const category of memeCategories) {
      grid.append(
        el("button", {
          class: "meme-pop__item",
          html: `${escapeHtml(category.label)}<small>${category.count} 张</small>`,
          onclick: async () => {
            pop.remove();
            await deliver(`[发表情：${category.label}]`, { memeCategory: category.key });
          },
        }),
      );
    }
    pop.append(grid);
    composerInner.append(pop);
    const close = (event) => {
      if (!pop.contains(event.target) && event.target !== memeBtn) {
        pop.remove();
        document.removeEventListener("mousedown", close);
      }
    };
    setTimeout(() => document.addEventListener("mousedown", close), 0);
  }

  /* ---------- 事件 ---------- */
  textarea.addEventListener("input", autoGrow);
  textarea.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      send();
    }
  });
  sendBtn.addEventListener("click", () => {
    if (streaming) {
      if (abort) abort.abort();
      api.cancel(state.currentId).catch(() => {});
    } else {
      send();
    }
  });
  memeBtn.addEventListener("click", toggleMemePop);
  head.querySelector("input").addEventListener("input", (event) => {
    filter = event.target.value.trim();
    renderThreads();
  });

  // 收到别的视图发来的角色切换
  const unsub = subscribe((type) => {
    if (type === "characters") renderThreads();
  });
  cleanupFns.push(unsub);

  /* ---------- 启动 ---------- */
  await loadCharacters();
  renderThreads();
  renderHead();
  const character = currentCharacter();
  if (character) {
    stream.innerHTML = "";
    stream.append(
      el("div", { class: "skeleton", style: "height:56px;margin-bottom:16px;max-width:60%" }),
      el("div", { class: "skeleton", style: "height:56px;margin-left:auto;margin-bottom:16px;max-width:50%" }),
      el("div", { class: "skeleton", style: "height:80px;max-width:70%" }),
    );
    try {
      await loadHistory(character.id);
    } catch (error) {
      toast(`加载历史失败：${error.message}`, "error");
    }
    renderMessages();
  }
  setTimeout(() => textarea.focus(), 80);
  return disposeChat;
}

function stageLabel(stage) {
  const map = {
    stranger: "陌生人",
    acquaintance: "点头之交",
    friend: "朋友",
    close: "挚友",
    intimate: "亲密",
    lover: "恋人",
    rival: "对手",
    enemy: "敌人",
  };
  return map[stage] || stage;
}
