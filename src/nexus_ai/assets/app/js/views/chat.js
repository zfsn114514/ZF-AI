/* 对话视图：会话列（群聊 + 角色）+ 消息流 + 输入区。 */

import { api, streamChat, streamGroupChat } from "../api.js";
import {
  state, currentCharacter, currentGroup, groupMember, selectCharacter, selectGroup,
  loadHistory, loadCharacters, loadGroups, loadGroupHistory, subscribe,
} from "../store.js";
import {
  $, $$, el, icon, avatarHtml, avatarNode, renderMarkdown, escapeHtml, toast, relTime,
  openSheet, confirmSheet, copyText,
} from "../ui.js";
import { splitNarration } from "../narration.js";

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

  // 群聊与角色都得先就位，左列才能一次画对
  await loadCharacters();
  try { await loadGroups(); } catch (_) { state.groups = []; }

  /* ---------- 左列 ---------- */
  const threads = el("aside", { class: "threads" });
  const newGroupBtn = el("button", {
    class: "icon-btn threads__new",
    title: "新建群聊",
    "aria-label": "新建群聊",
    html: icon("plus"),
    onclick: () => openGroupSheet(null),
  });
  const head = el("div", { class: "threads__head" }, [
    el("div", { class: "threads__title" }, [
      el("h2", { text: "对话" }),
      el("span", { class: "threads__count", text: state.groups.length
        ? `${state.groups.length} 个群聊 · ${state.characters.length} 位角色`
        : `${state.characters.length} 位角色` }),
      newGroupBtn,
    ]),
    el("div", { class: "searchbox" }, [
      el("span", { html: icon("search") }),
      el("input", { type: "search", placeholder: "搜索群聊或角色…", "aria-label": "搜索" }),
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
  const micBtn = el("button", {
    class: "composer__btn composer__mic",
    title: "语音输入：点一下开始说话，说完再点一下",
    html: icon("mic"),
  });
  micBtn.addEventListener("click", toggleDictation);
  const sendBtn = el("button", { class: "send", title: "发送", html: icon("send") });
  side.append(memeBtn, micBtn, sendBtn);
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
  let followBottom = true;

  /* ---------- 麦克风听写（识别在本机后端，只回填输入框） ---------- */
  let dictating = false;
  let dictateTimer = null;
  let dictatePrefix = "";
  let dictateWritten = "";

  async function toggleDictation() {
    if (dictating) {
      await endDictation({ stop: true });
      return;
    }
    if (streaming) {
      toast("等这条回复说完再开口", "info", 2600);
      return;
    }
    dictatePrefix = textarea.value;
    if (dictatePrefix && !/\s$/.test(dictatePrefix)) dictatePrefix += " ";
    dictateWritten = textarea.value;
    try {
      const res = await api.dictateStart();
      if (res.state !== "listening") {
        toast(res.error || "麦克风没能启动", "error", 4200);
        return;
      }
    } catch (error) {
      toast(error.message || "麦克风没能启动", "error", 4200);
      return;
    }
    dictating = true;
    micBtn.classList.add("is-recording");
    micBtn.title = "正在听… 再点一下结束";
    clearInterval(dictateTimer);
    dictateTimer = setInterval(pollDictation, 280);
  }

  async function pollDictation() {
    if (!dictating) return;
    let res;
    try {
      res = await api.dictateStatus();
    } catch (_) {
      return;
    }
    if (res.state === "listening") {
      if (res.partial) writeDictation(dictatePrefix + res.partial);
      return;
    }
    if (res.state === "done") {
      if (res.text) writeDictation(dictatePrefix + res.text);
      await endDictation({ stop: false });
      textarea.focus();
      return;
    }
    if (res.state === "error") {
      toast(res.error || "识别失败", "error", 4200);
      await endDictation({ stop: false });
    }
  }

  function writeDictation(value) {
    // 听写期间用户自己改过输入框，就不要拿识别结果覆盖他
    if (textarea.value !== dictateWritten && !textarea.value.startsWith(dictatePrefix)) {
      return;
    }
    textarea.value = value;
    dictateWritten = value;
    autoGrow();
  }

  async function endDictation({ stop = true } = {}) {
    dictating = false;
    clearInterval(dictateTimer);
    dictateTimer = null;
    micBtn.classList.remove("is-recording");
    micBtn.title = "语音输入：点一下开始说话，说完再点一下";
    if (stop) {
      try { await api.dictateStop(); } catch (_) {}
    }
  }

  cleanupFns.push(() => {
    if (dictateTimer) clearInterval(dictateTimer);
    dictateTimer = null;
    dictating = false;
    api.dictateStop().catch(() => {});
  });

  function pinBottomIfFollowing() {
    if (!followBottom) return;
    const top = messages.scrollHeight;
    if (typeof messages.scrollTo === "function") {
      messages.scrollTo({ top, behavior: "instant" });
    } else {
      messages.scrollTop = top;
    }
  }

  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(pinBottomIfFollowing);
    ro.observe(stream);
    ro.observe(messages);
    cleanupFns.push(() => ro.disconnect());
  }

  messages.addEventListener("scroll", () => {
    const gap = messages.scrollHeight - messages.scrollTop - messages.clientHeight;
    followBottom = gap < 80;
  });

  /* ---------- 左列渲染 ---------- */
  function textAvatarStack(group, size = "sm") {
    const wrap = el("span", { class: `avatar-stack avatar-stack--${size}` });
    for (const member of (group.members || []).slice(0, 3)) {
      wrap.append(avatarNode(member.name, { color: member.avatar_color, size }));
    }
    if ((group.members || []).length > 3) {
      wrap.append(el("span", { class: `avatar avatar--${size} avatar-stack__more`, text: `+${group.members.length - 3}` }));
    }
    return wrap;
  }

  function sectionLabel(text, action) {
    const row = el("div", { class: "threads__section" }, [
      el("span", { text }),
      action || null,
    ]);
    return row;
  }

  function renderThreads() {
    list.innerHTML = "";
    const needle = filter.toLowerCase();
    const match = (haystack) => !needle || String(haystack).toLowerCase().includes(needle);

    const groups = state.groups.filter(
      (g) => match(g.name) || (g.members || []).some((m) => match(m.name)),
    );
    if (groups.length) {
      list.append(sectionLabel("群聊"));
      for (const group of groups) {
        const active = group.id === state.currentGroupId;
        const last = group.last_message;
        const node = el("button", { class: `thread-item${active ? " is-active" : ""}` }, [
          textAvatarStack(group),
          el("span", { class: "thread-item__body" }, [
            el("span", { class: "thread-item__top" }, [
              el("span", { class: "thread-item__name", text: group.name }),
              el("span", { class: "thread-item__time", text: last ? relTime(last.created_at) : "" }),
            ]),
            el("span", { class: "thread-item__snippet", text: last
              ? `${last.speaker_name ? `${last.speaker_name}：` : ""}${last.content}`
              : `${(group.members || []).map((m) => m.name).join("、")} 已入群` }),
          ]),
          active ? el("span", { class: "thread-item__badge" }) : null,
        ]);
        node.addEventListener("click", () => {
          if (group.id === state.currentGroupId) return;
          selectGroup(group.id);
          Promise.resolve(renderChat(root)).catch((err) => console.error("切换群聊失败", err));
        });
        list.append(node);
      }
    }

    const characters = state.characters.filter(
      (c) => match(`${c.name}${(c.tags || []).join("")}`),
    );
    if (characters.length) {
      list.append(sectionLabel("角色"));
      for (const character of characters) {
        const active = character.id === state.currentId && !state.currentGroupId;
        const node = el("button", { class: `thread-item${active ? " is-active" : ""}` }, [
          avatarNode(character.name, { url: character.avatar_url, color: character.avatar_color }),
          el("span", { class: "thread-item__body" }, [
            el("span", { class: "thread-item__top" }, [
              el("span", { class: "thread-item__name", text: character.name }),
              el("span", { class: "thread-item__time", text: lastSeen(character) }),
            ]),
            el("span", {
              class: "thread-item__snippet",
              text: character.greeting || character.persona || "开始聊天吧",
            }),
          ]),
          active ? el("span", { class: "thread-item__badge" }) : null,
        ]);
        node.addEventListener("click", () => {
          if (character.id === state.currentId && !state.currentGroupId) return;
          selectCharacter(character.id);
          renderChat(root);
        });
        list.append(node);
      }
    }

    if (!groups.length && !characters.length) {
      list.append(
        el("div", { class: "empty", style: "padding:40px 12px" }, [
          el("div", { class: "empty__orb", style: "width:52px;height:52px" }),
          el("div", { class: "empty__title", text: filter ? "没有匹配的会话" : "还没有角色" }),
          el("div", { class: "empty__hint", text: filter ? "换个关键词试试" : "去「角色」页创建一个吧" }),
        ]),
      );
    }
    // 没有群聊时也给一个入口，避免功能藏起来
    if (!state.groups.length && !filter) {
      list.prepend(
        el("button", {
          class: "thread-item thread-item--ghost",
          onclick: () => openGroupSheet(null),
        }, [
          el("span", { class: "avatar avatar--group", html: icon("plus") }),
          el("span", { class: "thread-item__body" }, [
            el("span", { class: "thread-item__name", text: "新建群聊" }),
            el("span", { class: "thread-item__snippet", text: "把两个及以上的 AI 拉进同一个群" }),
          ]),
        ]),
      );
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
    const group = currentGroup();
    const character = currentCharacter();
    threadHead.innerHTML = "";

    if (group) {
      const names = (group.members || []).map((m) => m.name);
      threadHead.append(
        textAvatarStack(group, "lg"),
        el("div", { class: "thread__ident" }, [
          el("div", { class: "thread__name" }, [
            el("span", { text: group.name }),
            el("span", { class: "tag tag--mint", text: "群聊" }),
          ]),
          el("div", { class: "thread__meta" }, [
            el("span", { html: '<span class="chip chip--mint"><span class="chip__dot"></span>AI 互相可见</span>' }),
            el("span", { text: `${(group.members || []).length} 位成员：${names.join("、")}` }),
          ]),
        ]),
        el("div", { class: "thread__actions" }, [
          el("button", {
            class: "btn btn--sm",
            html: `${icon("edit")}<span>群设置</span>`,
            onclick: () => openGroupSheet(group),
          }),
          el("button", {
            class: "btn btn--sm btn--icon",
            html: icon("refresh"),
            title: "重新加载群聊记录",
            onclick: async () => {
              await loadGroupHistory(group.id, { force: true });
              renderMessages();
            },
          }),
        ]),
      );
      return;
    }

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
            await loadHistory(character.id, { force: true });
            renderMessages();
          },
        }),
      ]),
    );
  }

  /* ---------- 消息渲染 ---------- */
  function renderMessages({ animate = true, keepScroll = false } = {}) {
    stream.innerHTML = "";
    const group = currentGroup();
    if (group) {
      const list = state.groupMessages.get(group.id) || [];
      if (!list.length) {
        stream.append(
          el("div", { class: "empty", style: "padding:90px 20px" }, [
            el("div", { class: "empty__orb" }),
            el("div", { class: "empty__title", text: `${group.name} 的第一句话` }),
            el("div", { class: "empty__hint", text: "群里的每个 AI 都会看到消息，并按自己的想法决定要不要接话。@ 某位成员可以点名叫他先说。" }),
          ]),
        );
        return;
      }
      stream.append(el("div", { class: "dayline" }, [el("span", { text: "今天" })]));
      for (const message of list) stream.append(groupMessageNode(message, animate));
      scrollToBottom(!keepScroll);
      return;
    }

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
    scrollToBottom(!keepScroll);
  }

  /* ---------- 旁白 ---------- */
  function narrationNodes(parts, message, character, animate) {
    const frag = document.createDocumentFragment();
    let speechSeen = 0;
    for (const part of parts) {
      if (part.kind === "narration") {
        const node = el("div", { class: "msg msg--narration" }, [
          el("div", { class: "narration", text: part.text }),
        ]);
        if (!animate) node.style.animation = "none";
        frag.append(node);
        continue;
      }
      const node = messageNode(
        { ...message, content: part.text, streaming: false },
        character,
        animate,
        { speechOnly: true, hideWho: speechSeen > 0 },
      );
      // 同一条消息拆成多段时，只有第一段台词保留 data-id，避免 DOM 里出现重复 id
      if (speechSeen > 0) node.removeAttribute("data-id");
      speechSeen += 1;
      frag.append(node);
    }
    return frag;
  }

  /* 朗读：按钮上实时显示「生成 2/4」和一条进度，别让人以为点坏了 */
  const speechTokens = new WeakMap();
  const speechTimers = new WeakMap();

  async function speakMessage(button, text, characterId) {
    if (!text || button.dataset.busy === "1") return;
    button.dataset.busy = "1";
    try {
      const result = await api.speak(text, characterId || "");
      watchSpeech(button, (result && result.speak_id) || "");
    } catch (error) {
      toast(error.message || "朗读失败", "error", 4200);
    } finally {
      button.dataset.busy = "";
    }
  }

  function watchSpeech(button, speakId) {
    const token = (speechTokens.get(button) || 0) + 1;
    speechTokens.set(button, token);
    clearTimeout(speechTimers.get(button));
    const alive = () => speechTokens.get(button) === token;
    const startedAt = Date.now();

    button.classList.add("is-generating");
    const wrap = button.closest(".msg");
    if (wrap) wrap.classList.add("msg--talking");
    const reset = () => {
      if (!alive()) return;
      clearTimeout(speechTimers.get(button));
      speechTimers.delete(button);
      button.classList.remove("is-generating");
      button.textContent = "朗读";
      button.style.removeProperty("--p");
      if (wrap) wrap.classList.remove("msg--talking");
    };

    const paint = (state) => {
      const total = Number(state.total || 0);
      const index = Number(state.index || 0);
      if (state.phase === "playing") {
        button.textContent = "播放中";
        button.style.setProperty("--p", "100%");
        return;
      }
      if (total > 1) {
        button.textContent = `生成 ${Math.max(1, index)}/${total}`;
        const pct = Math.round((Math.max(0, index - 1) / total) * 100);
        button.style.setProperty("--p", `${Math.max(6, pct)}%`);
        return;
      }
      // 单段（模型后端整段合成）：没有百分比，就报已等待的秒数
      const secs = Math.floor((Date.now() - startedAt) / 1000);
      button.textContent = secs >= 2 ? `生成中 ${secs}s` : "生成中…";
      button.style.setProperty("--p", `${Math.min(92, 8 + secs * 3)}%`);
    };

    const tick = async () => {
      if (!alive()) return;
      let state = null;
      try {
        state = await api.ttsProgress();
      } catch (_) {
        reset();
        return;
      }
      if (!alive()) return;
      if (!state || !state.running) {
        // 后端把失败原因放在 error 里（保留 30 秒），这里必须提示，
        // 否则进度条静默消失、用户以为按钮坏了
        if (state && state.error && (!speakId || !state.speak_id || state.speak_id === speakId)) {
          toast(state.error, "error", 5200);
        }
        reset();
        return;
      }
      if (speakId && state.speak_id && state.speak_id !== speakId) { reset(); return; }
      paint(state);
      speechTimers.set(button, setTimeout(tick, 400));
    };
    speechTimers.set(button, setTimeout(tick, 250));
  }

  function messageNode(message, character, animate = true, opts = {}) {
    const isUser = message.role === "user";
    const isSystem = message.role === "system";

    // 旁白：AI 已经说完的消息里，括号包住的场景/动作单独成段居中显示
    if (!opts.speechOnly && !isUser && !isSystem && !message.streaming && !message.error) {
      const parts = splitNarration(message.content || "");
      if (parts.some((part) => part.kind === "narration")) {
        return narrationNodes(parts, message, character, animate);
      }
    }

    const wrap = el("div", {
      class: `msg ${isUser ? "msg--user" : isSystem ? "msg--system" : "msg--ai"}`,
      "data-id": message.id || "",
    });
    if (!animate) wrap.style.animation = "none";

    if (isSystem) {
      wrap.append(el("div", { class: "msg__bubble", text: message.content }));
      return wrap;
    }

    const who = opts.hideWho
      ? null
      : el("div", { class: "msg__who" }, [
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
          onclick: () => copyText(message.content || "").then((ok) => toast(ok ? "已复制" : "复制失败：剪贴板被其它程序占用，请重试", ok ? "ok" : "error")),
        }),
      );
      if (!isUser && message.content) {
        ops.append(
          el("button", {
            text: "朗读",
            title: "用角色音色朗读这条消息（再点一次重新朗读）",
            onclick: (event) => speakMessage(event.currentTarget, message.content, character.id),
          }),
        );
      }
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

  /* ---------- 群聊消息气泡（带发言人） ---------- */
  function groupMessageNode(message, animate = true) {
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

    const group = currentGroup();
    const member = groupMember(group, message.speaker_id);
    const speakerName = isUser ? "我" : (message.speaker_name || member?.name || "成员");
    const who = el("div", { class: "msg__who" }, [
      isUser ? el("b", { text: "我" }) : el("b", { text: speakerName }),
      el("span", { text: message.timestamp || "" }),
    ]);
    const bubble = el("div", {
      class: `msg__bubble${message.error ? " is-error" : ""}`,
      "data-content": "1",
    });
    if (!message.content && message.streaming) {
      bubble.innerHTML = '<span class="typing"><i></i><i></i><i></i></span>';
    } else {
      bubble.innerHTML = renderMarkdown(message.content || "");
    }
    const body = el("div", { class: "msg__body" }, [who, bubble]);

    if (message.thinking) {
      body.append(
        el("details", { class: "think" }, [
          el("summary", { text: `思考过程 · ${message.thinking.length} 字` }),
          el("div", { class: "think__body", text: message.thinking }),
        ]),
      );
    }
    if (!isUser && !message.streaming) {
      const ops = el("div", { class: "msg__ops" }, [
        el("button", {
          text: "复制",
          onclick: () => copyText(message.content || "").then((ok) => toast(ok ? "已复制" : "复制失败：剪贴板被其它程序占用，请重试", ok ? "ok" : "error")),
        }),
        el("button", {
          text: "朗读",
          title: "用角色音色朗读这条消息",
          onclick: (event) => speakMessage(event.currentTarget, message.content, message.speaker_id),
        }),
        el("button", {
          text: "点名接话",
          onclick: () => {
            textarea.value = `@${speakerName} `;
            autoGrow();
            textarea.focus();
          },
        }),
      ]);
      body.append(ops);
    }

    wrap.append(
      avatarNode(speakerName, {
        url: isUser ? "" : (member?.avatar_url || ""),
        color: isUser
          ? "linear-gradient(135deg,#3b4252,#2a2f3a)"
          : (member?.avatar_color || ""),
        size: "sm",
        cls: "msg__avatar",
      }),
      body,
    );
    return wrap;
  }

  function scrollToBottom(force = true) {
    if (force) followBottom = true;
    pinBottomIfFollowing();
    requestAnimationFrame(() => {
      pinBottomIfFollowing();
      requestAnimationFrame(pinBottomIfFollowing);
    });
  }

  /* ---------- 输入 ---------- */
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

  function nowHHMM() {
    const d = new Date();
    return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  }

  function updatePlaceholderText() {
    textarea.placeholder = currentGroup()
      ? "在群里说点什么…   @ 名字可以点名叫他先说"
      : "说点什么…   Enter 发送 · Shift+Enter 换行";
  }

  /* ---------- 单聊 ---------- */
  async function retryLast() {
    const character = currentCharacter();
    if (!character) return;
    const list = state.messages.get(character.id) || [];
    let lastUser = null;
    for (let i = list.length - 1; i >= 0; i -= 1) {
      if (list[i].role === "user") { lastUser = list[i]; break; }
    }
    if (!lastUser) return;
    while (list.length && list[list.length - 1].role !== "user") list.pop();
    renderMessages();
    await deliver(lastUser.content, { skipUserBubble: true });
  }

  async function deliver(text, { skipUserBubble = false, memeCategory = "", memeName = "", memeUrl = "" } = {}) {
    const character = currentCharacter();
    if (!character || streaming) return;
    const list = state.messages.get(character.id) || [];
    if (!skipUserBubble) {
      list.push({
        id: `local-${Date.now()}`,
        role: "user",
        content: text,
        timestamp: nowHHMM(),
        // 自己刚发出去的表情先本地挂上，不必等历史刷新才看到图。
        attachments: memeUrl ? [{ kind: "image", url: memeUrl, name: memeName }] : [],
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
        memeName,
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

  /* ---------- 群聊 ---------- */
  function groupList(group) {
    let list = state.groupMessages.get(group.id);
    if (!list) {
      list = [];
      state.groupMessages.set(group.id, list);
    }
    return list;
  }

  function addGroupSystemLine(group, text) {
    const list = groupList(group);
    list.push({ id: `sys-${Date.now()}-${Math.random().toString(16).slice(2, 6)}`, role: "system", content: text });
    state.groupMessages.set(group.id, list);
    renderMessages({ animate: false, keepScroll: true });
  }

  async function deliverGroup(text) {
    const group = currentGroup();
    if (!group || streaming) return;
    const list = groupList(group);
    const mine = {
      id: `local-u-${Date.now()}`,
      role: "user",
      content: text,
      timestamp: nowHHMM(),
      speaker_id: "",
      speaker_name: "",
    };
    list.push(mine);
    renderMessages();
    setStreaming(true);
    abort = new AbortController();
    //: 服务端消息 id → 本地消息对象（占位气泡靠它接增量）
    const byId = new Map([[mine.id, mine]]);

    const onEvent = (event, payload) => {
      if (event === "user_message" && payload.message) {
        byId.delete(mine.id);
        Object.assign(mine, payload.message);
        byId.set(mine.id, mine);
        return;
      }
      if (event === "speaker_start" && payload.message) {
        const message = { ...payload.message, streaming: true };
        list.push(message);
        byId.set(message.id, message);
        // 只追加这一个气泡，避免每条 AI 发言都把整屏消息重播一遍动画
        stream.append(groupMessageNode(message, true));
        scrollToBottom(false);
        return;
      }
      if (event === "chunk") {
        const message = byId.get(payload.message_id);
        if (!message) return;
        message.content += payload.text || "";
        const bubble = stream.querySelector(`[data-id="${payload.message_id}"] [data-content]`);
        if (bubble) {
          bubble.innerHTML = renderMarkdown(message.content) + '<span class="caret"></span>';
        }
        scrollToBottom(false);
        return;
      }
      if (event === "message" && payload.message) {
        const incoming = payload.message;
        const index = list.findIndex((item) => item.id === incoming.id);
        const merged = { ...incoming, streaming: false };
        if (index >= 0) list[index] = merged;
        else list.push(merged);
        byId.set(incoming.id, merged);
        const previous = stream.querySelector(`.msg[data-id="${incoming.id}"]`);
        const node = groupMessageNode(merged, false);
        if (previous) previous.replaceWith(node);
        else stream.append(node);
        scrollToBottom(false);
        return;
      }
      if (event === "turn_end") {
        if (!payload.skipped) return;
        const index = list.findIndex((item) => item.id === payload.message_id);
        if (index >= 0) list.splice(index, 1);
        byId.delete(payload.message_id);
        const node = stream.querySelector(`.msg[data-id="${payload.message_id}"]`);
        if (node) node.remove();
        return;
      }
      if (event === "turn_error") {
        const index = list.findIndex(
          (item) => item.id === payload.message_id || (item.speaker_id === payload.speaker_id && !item.content),
        );
        if (index >= 0) {
          const node = stream.querySelector(`.msg[data-id="${list[index].id}"]`);
          if (node) node.remove();
          byId.delete(list[index].id);
          list.splice(index, 1);
        }
        toast(payload.error || "有位成员这次没能说话", "error", 4000);
        return;
      }
      if (event === "idle") {
        addGroupSystemLine(group, "（群里安静了一下，这次没人接话）");
        return;
      }
      if (event === "error") {
        toast(payload.error || "群聊生成失败", "error", 6000);
        addGroupSystemLine(group, `（${payload.error || "群聊生成失败"}）`);
      }
    };

    try {
      await streamGroupChat({ groupId: group.id, text, signal: abort.signal, onEvent });
    } catch (error) {
      if (error.name === "AbortError") {
        for (const message of list) if (message.streaming) message.streaming = false;
        addGroupSystemLine(group, "（已停止生成）");
      } else {
        toast(error.message || String(error), "error", 5000);
        addGroupSystemLine(group, `（发送失败：${error.message || error}）`);
      }
    } finally {
      abort = null;
      setStreaming(false);
      textarea.focus();
      renderMessages({ animate: false, keepScroll: true });
      loadGroups({ force: true }).then(() => renderThreads()).catch(() => {});
    }
  }

  function refreshCharacterStats(characterId) {
    api.characters().then((data) => {
      const fresh = (data.characters || []).find((c) => c.id === characterId);
      if (fresh) Object.assign(state.characters.find((c) => c.id === characterId) || {}, fresh);
      renderThreads();
    }).catch(() => {});
  }

  async function send() {
    const text = textarea.value.trim();
    if (!text || streaming) return;
    if (currentGroup()) {
      textarea.value = "";
      autoGrow();
      await deliverGroup(text);
      return;
    }
    if (!currentCharacter()) { toast("先创建一个角色", "info"); return; }
    textarea.value = "";
    autoGrow();
    await deliver(text);
  }

  /* ---------- 建群 / 群设置 ---------- */
  function openGroupSheet(group) {
    const editing = Boolean(group);
    const selected = new Set(editing ? group.member_ids || [] : []);
    const nameInput = el("input", {
      class: "input",
      placeholder: "群聊名称，比如「深夜茶馆」",
      value: editing ? group.name : "",
      maxlength: "40",
    });
    const roster = el("div", { class: "group-roster" });
    const error = el("div", { class: "group-form__error" });
    const memberLabel = el("div", { class: "group-form__label" });
    const updateMemberLabel = () => {
      memberLabel.textContent = `选择 AI 成员（至少 2 位，已选 ${selected.size} 位）`;
    };
    updateMemberLabel();

    const rows = [];
    for (const character of state.characters) {
      const on = selected.has(character.id);
      const check = el("span", { class: `group-pick__check${on ? " is-on" : ""}`, html: on ? icon("check") : "" });
      const row = el("button", { class: `group-pick${on ? " is-on" : ""}`, type: "button" }, [
        avatarNode(character.name, { url: character.avatar_url, color: character.avatar_color, size: "sm" }),
        el("span", { class: "group-pick__body" }, [
          el("span", { class: "group-pick__name", text: character.name }),
          el("span", { class: "group-pick__desc", text: (character.persona || "没有额外设定").slice(0, 48) }),
        ]),
        check,
      ]);
      row.addEventListener("click", () => {
        if (selected.has(character.id)) {
          selected.delete(character.id);
        } else {
          if (selected.size >= 8) {
            error.textContent = "群成员最多 8 位。";
            return;
          }
          selected.add(character.id);
        }
        const nowOn = selected.has(character.id);
        row.classList.toggle("is-on", nowOn);
        check.classList.toggle("is-on", nowOn);
        check.innerHTML = nowOn ? icon("check") : "";
        error.textContent = "";
        updateMemberLabel();
      });
      rows.push(row);
      roster.append(row);
    }

    const body = el("div", { class: "group-form" }, [
      el("label", { class: "group-form__label", text: "群名称" }),
      nameInput,
      memberLabel,
      roster,
      el("p", { class: "group-form__hint", text: "群里的 AI 会看到所有消息，但每一句都由他们自己判断要不要接话——不一定每个人都会回。" }),
      error,
    ]);

    const footer = el("div", { class: "row", style: "width:100%;gap:8px" });
    const cancel = el("button", { class: "btn btn--ghost", text: "取消" });
    const save = el("button", { class: "btn btn--primary", text: editing ? "保存" : "创建群聊" });
    footer.append(cancel, save);
    if (editing) {
      const remove = el("button", { class: "btn btn--danger", text: "删除群聊", style: "margin-right:auto" });
      footer.prepend(remove);
      remove.addEventListener("click", async () => {
        const sure = await confirmSheet({
          title: "删除群聊",
          message: `确定删除「${group.name}」和群里的全部消息吗？这一步不可撤销。`,
          confirmText: "删除",
          danger: true,
        });
        if (!sure) return;
        try {
          await api.deleteGroup(group.id);
          state.groupMessages.delete(group.id);
          state.currentGroupId = "";
          await loadGroups({ force: true });
          sheet.close();
          toast("群聊已删除");
          renderChat(root);
        } catch (err) {
          toast(err.message || "删除失败", "error");
        }
      });
    }

    const sheet = openSheet({
      title: editing ? "编辑群聊" : "新建群聊",
      sub: editing ? "改名、增减成员，不影响已有记录" : "两位及以上 AI 才能拉群",
      body,
      footer,
      wide: true,
    });
    cancel.addEventListener("click", () => sheet.close());

    save.addEventListener("click", async () => {
      if (selected.size < 2) {
        error.textContent = "群聊至少需要两位 AI 成员。";
        return;
      }
      const fallbackName = `${Array.from(selected)
        .map((id) => state.characters.find((c) => c.id === id)?.name)
        .filter(Boolean)
        .slice(0, 2)
        .join("、")}的小群`;
      const name = nameInput.value.trim() || fallbackName;
      save.disabled = true;
      save.textContent = editing ? "保存中…" : "创建中…";
      try {
        const data = editing
          ? await api.updateGroup(group.id, { name, member_ids: Array.from(selected) })
          : await api.createGroup({ name, member_ids: Array.from(selected) });
        const saved = data.group;
        await loadGroups({ force: true });
        if (!editing) {
          state.groupMessages.delete(saved.id);
          selectGroup(saved.id);
        } else if (state.currentGroupId === saved.id) {
          state.currentGroupId = saved.id;
        }
        sheet.close();
        toast(editing ? "群设置已保存" : `「${saved.name}」已建好`);
        renderChat(root);
      } catch (err) {
        save.disabled = false;
        save.textContent = editing ? "保存" : "创建群聊";
        error.textContent = err.message || "保存失败";
      }
    });

    setTimeout(() => nameInput.focus(), 60);
  }

  /* ---------- 表情 ---------- */
  function memePopHeader(title, onBack) {
    const head = el("div", { class: "meme-pop__head" });
    if (onBack) {
      const back = el("button", { class: "meme-pop__back", title: "返回分类", text: "‹" });
      back.addEventListener("click", onBack);
      head.append(back);
    }
    head.append(el("div", { class: "meme-pop__title", text: title }));
    return head;
  }

  function renderMemeCategories(pop) {
    pop.innerHTML = "";
    pop.append(memePopHeader("表情包"));
    const grid = el("div", { class: "meme-pop__grid" });
    if (!memeCategories.length) {
      grid.append(el("div", { class: "muted", style: "padding:8px;font-size:12px", text: "还没有表情包分类" }));
    }
    for (const category of memeCategories) {
      const item = el("button", {
        class: "meme-pop__item",
        html: `${escapeHtml(category.label)}<small>${category.count} 张</small>`,
      });
      item.addEventListener("click", () => renderMemeImages(pop, category));
      grid.append(item);
    }
    pop.append(grid);
  }

  async function renderMemeImages(pop, category) {
    pop.innerHTML = "";
    pop.append(memePopHeader(category.label, () => renderMemeCategories(pop)));
    const status = el("div", { class: "meme-pop__status", text: "加载中…" });
    pop.append(status);
    let images = [];
    try {
      const data = await api.memeImages(category.key);
      images = data.images || [];
    } catch (err) {
      status.textContent = err.message || "表情加载失败";
      return;
    }
    // 请求返回时面板可能已被关掉或已切到别的分类。
    if (!pop.isConnected || pop.querySelector(".meme-pop__status") !== status) return;
    status.remove();
    if (!images.length) {
      pop.append(el("div", { class: "meme-pop__status", text: "这个分类还是空的" }));
      return;
    }
    const grid = el("div", { class: "meme-pop__images" });
    for (const image of images) {
      // 先选图，再发送：点分类只切换列表，点具体图片才真正发出去。
      const item = el("button", { class: "meme-pop__image", title: image.name });
      item.append(el("img", { src: image.url, alt: image.name, loading: "lazy" }));
      item.addEventListener("click", async () => {
        pop.remove();
        if (currentGroup()) { toast("群聊暂不支持发表情包", "info"); return; }
        await deliver(`[发表情：${category.label}]`, {
          memeCategory: category.key,
          memeName: image.name,
          memeUrl: image.url,
        });
      });
      grid.append(item);
    }
    pop.append(grid);
  }

  async function toggleMemePop() {
    const existing = composerInner.querySelector(".meme-pop");
    if (existing) { existing.remove(); return; }
    if (!memesLoaded) {
      try {
        const data = await api.memeCategories();
        memeCategories = data.categories || [];
        memesLoaded = true;
      } catch (_) {
        try {
          const data = await api.get("/api/state");
          memeCategories = data.memes || [];
          memesLoaded = true;
        } catch (_) { memeCategories = []; }
      }
    }
    // 等待期间用户可能又点了一次开关。
    if (composerInner.querySelector(".meme-pop")) return;
    const pop = el("div", { class: "meme-pop" });
    composerInner.append(pop);
    const close = (event) => {
      if (!pop.contains(event.target) && event.target !== memeBtn) {
        pop.remove();
        document.removeEventListener("mousedown", close);
      }
    };
    setTimeout(() => document.addEventListener("mousedown", close), 0);
    renderMemeCategories(pop);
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
      const group = currentGroup();
      if (group) api.cancelGroup(group.id).catch(() => {});
      else api.cancel(state.currentId).catch(() => {});
    } else {
      send();
    }
  });
  memeBtn.addEventListener("click", toggleMemePop);
  head.querySelector("input").addEventListener("input", (event) => {
    filter = event.target.value.trim();
    renderThreads();
  });

  const unsub = subscribe((type) => {
    if (type === "characters" || type === "groups") renderThreads();
  });
  cleanupFns.push(unsub);

  /* ---------- 启动 ---------- */
  updatePlaceholderText();
  renderThreads();
  renderHead();

  const group = currentGroup();
  if (group) {
    stream.innerHTML = "";
    stream.append(el("div", { class: "skeleton", style: "height:56px;margin-bottom:16px;max-width:60%" }));
    try {
      await loadGroupHistory(group.id);
    } catch (error) {
      toast(`加载群聊记录失败：${error.message}`, "error");
    }
    renderMessages();
  } else {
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
