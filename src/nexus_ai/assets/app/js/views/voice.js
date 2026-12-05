/* 语音视图：网页只做「遥控器 + 字幕」，麦克风与识别在本机 Python 后端。 */

import { api } from "../api.js";
import { state, loadCharacters, selectCharacter } from "../store.js";
import { el, icon, avatarNode, gradientFor, toast } from "../ui.js";

const STATE_META = {
  idle: { label: "待机中", hint: "点击开始，像打电话一样直接说话" },
  listening: { label: "正在聆听…", hint: "你说话时，人物会听见" },
  thinking: { label: "正在思考…", hint: "稍等一下，它在组织语言" },
  speaking: { label: "正在说话…", hint: "想插话就直接开口，它会停下来听" },
  error: { label: "出了点问题", hint: "查看下面的提示，或重新开始" },
};

const ROLE_LABEL = { user: "你", assistant: "角色", system: "提示" };

export async function renderVoice(root) {
  root.innerHTML = "";
  await loadCharacters({ force: true });

  if (!state.characters.length) {
    root.append(
      el("div", { class: "empty", style: "height:100%" }, [
        el("div", { class: "empty__orb" }),
        el("div", { class: "empty__title", text: "还没有角色" }),
        el("div", { class: "empty__hint", text: "先到「角色」页创建一个角色，再回来语音对话。" }),
      ]),
    );
    return () => {};
  }

  let character = state.characters.find((c) => c.id === state.currentId) || state.characters[0];
  let characterId = character.id;
  let running = false;
  let currentState = "idle";
  let lastError = "";
  let alive = true;
  let timer = null;
  let polling = false;
  let signature = "";

  const page = el("div", { class: "page voice-page" });
  const head = el("div", { class: "page__head" }, [
    el("div", { class: "page__title" }, [
      el("div", { class: "page__eyebrow", text: "REALTIME VOICE" }),
      el("h1", { html: "听见<em>彼此</em>" }),
      el("div", { class: "page__sub", text: "麦克风与语音识别在本机运行；网页只负责开始、停止和字幕。" }),
    ]),
    el("div", { class: "page__tools" }, [
      el("button", {
        class: "btn btn--ghost btn--sm",
        html: `${icon("sparkle")}<span>本地语音模型</span>`,
        title: "启动本机 Qwen3-TTS（可选）",
        onclick: launchLocal,
      }),
    ]),
  ]);

  const body = el("div", { class: "page__body voice-body" });

  /* ---------------- 左侧：语音舞台 ---------------- */
  const stage = el("section", { class: "voice-stage", "data-state": "idle" });
  stage.append(el("div", { class: "voice-stage__aurora", "aria-hidden": "true" }));

  const charSelect = el("select", { class: "voice-select", "aria-label": "选择角色" });
  for (const item of state.characters) {
    charSelect.append(el("option", { value: item.id, text: item.name }));
  }
  charSelect.value = characterId;
  charSelect.addEventListener("change", onPickCharacter);

  const statusChip = el("span", { class: "chip voice-chip" }, [
    el("span", { class: "chip__dot" }),
    el("span", { class: "voice-chip__text", text: "待机中" }),
  ]);

  const top = el("div", { class: "voice-stage__top" }, [
    statusChip,
    el("div", { class: "voice-stage__pick" }, [
      el("span", { class: "voice-stage__pick-label", text: "和谁通话" }),
      charSelect,
    ]),
  ]);

  const orb = el("div", { class: "voice-orb", style: "--level:0" }, [
    el("span", { class: "voice-orb__halo" }),
    el("span", { class: "voice-orb__wave voice-orb__wave--1" }),
    el("span", { class: "voice-orb__wave voice-orb__wave--2" }),
    el("span", { class: "voice-orb__wave voice-orb__wave--3" }),
    el("span", { class: "voice-orb__core" }),
  ]);
  const avatar = avatarNode(character.name, {
    url: character.avatar_url || "",
    color: character.avatar_color || gradientFor(character.name),
    size: "xl",
  });
  orb.querySelector(".voice-orb__core").append(avatar);

  const nameNode = el("div", { class: "voice-stage__name", text: character.name });
  const stateNode = el("div", { class: "voice-stage__state", text: "待机中" });
  const hintNode = el("div", { class: "voice-stage__hint", text: STATE_META.idle.hint });
  const metaNode = el("div", { class: "voice-meta" }, [
    el("span", { html: `${icon("mic")}<b>本机麦克风</b>` }),
    el("span", { html: `${icon("pulse")}<b>实时识别</b>` }),
    el("span", { class: "voice-mode", html: `${icon("sparkle")}<b>Speech to Speech</b>` }),
  ]);
  const partialNode = el("div", { class: "voice-stage__partial", text: "" });
  const launchNode = el("div", { class: "voice-stage__launch", text: "" });

  const startBtn = el("button", {
    class: "btn btn--primary voice-action",
    html: `${icon("phone")}<span>开始语音对话</span>`,
    onclick: toggle,
  });
  const muteBtn = el("button", {
    class: "btn voice-action",
    html: `${icon("stop")}<span>停止朗读</span>`,
    onclick: mute,
  });
  muteBtn.disabled = true;

  const controls = el("div", { class: "voice-controls" }, [startBtn, muteBtn]);

  const center = el("div", { class: "voice-stage__center" }, [
    orb, nameNode, stateNode, hintNode, metaNode, partialNode, launchNode,
  ]);

  stage.append(top, center, controls);

  /* ---------------- 右侧：对话记录 ---------------- */
  const lineRoot = el("div", { class: "voice-lines" });
  const emptyNode = el("div", { class: "voice-transcript__empty" }, [
    el("div", { class: "voice-transcript__empty-icon", html: icon("mic") }),
    el("div", { text: "还没有说话" }),
    el("small", { text: "点左边的「开始语音对话」，然后直接开口。" }),
  ]);
  lineRoot.append(emptyNode);

  const transcript = el("section", { class: "voice-transcript" }, [
    el("div", { class: "voice-transcript__head" }, [
      el("div", { class: "voice-transcript__title", html: `${icon("chat")}<span>对话记录</span>` }),
      el("span", { class: "voice-transcript__count", text: "0 句" }),
    ]),
    lineRoot,
  ]);

  body.append(stage, transcript);
  page.append(head, body);
  root.append(page);

  function updateCharacter(next) {
    character = next;
    characterId = next.id;
    nameNode.textContent = next.name;
    orb.querySelector(".voice-orb__core").innerHTML = "";
    orb.querySelector(".voice-orb__core").append(
      avatarNode(next.name, {
        url: next.avatar_url || "",
        color: next.avatar_color || gradientFor(next.name),
        size: "xl",
      }),
    );
  }

  async function onPickCharacter(event) {
    const next = state.characters.find((c) => c.id === event.target.value);
    if (!next) return;
    if (running) {
      try { await api.voiceStop(); } catch (_) {}
      running = false;
      apply({ running: false, state: "idle", lines: [] });
      toast("已切换角色，请重新开始语音对话", "info", 3000);
    }
    selectCharacter(next.id);
    updateCharacter(next);
  }

  function setState(nextState) {
    currentState = nextState in STATE_META ? nextState : "idle";
    const meta = STATE_META[currentState];
    stage.dataset.state = currentState;
    statusChip.className = `chip voice-chip voice-chip--${currentState}`;
    statusChip.querySelector(".voice-chip__text").textContent = meta.label;
    stateNode.textContent = meta.label;
    hintNode.textContent = meta.hint;
    startBtn.innerHTML = running
      ? `${icon("stop")}<span>结束语音对话</span>`
      : `${icon("phone")}<span>开始语音对话</span>`;
    startBtn.classList.toggle("btn--danger", running);
    muteBtn.disabled = !running;
  }

  function renderLines(lines, partial) {
    const sig = JSON.stringify([lines, partial]);
    if (sig === signature) return;
    signature = sig;
    lineRoot.innerHTML = "";
    if (!lines.length && !partial) {
      lineRoot.append(emptyNode);
      transcript.querySelector(".voice-transcript__count").textContent = "0 句";
      return;
    }
    for (const line of lines) {
      const role = line.role || "assistant";
      const label = role === "assistant" ? character.name : ROLE_LABEL[role] || "提示";
      const node = el("div", { class: `voice-line voice-line--${role}` }, [
        el("div", { class: "voice-line__label", text: label }),
        el("div", { class: "voice-line__text", text: line.text || "……" }),
      ]);
      lineRoot.append(node);
    }
    if (partial) {
      lineRoot.append(
        el("div", { class: "voice-line voice-line--partial" }, [
          el("div", { class: "voice-line__label", text: "正在识别" }),
          el("div", { class: "voice-line__text", text: partial }),
        ]),
      );
    }
    transcript.querySelector(".voice-transcript__count").textContent = `${lines.length} 句`;
    requestAnimationFrame(() => { lineRoot.scrollTop = lineRoot.scrollHeight; });
  }

  function apply(status) {
    running = Boolean(status.running);
    currentState = status.state || "idle";
    orb.style.setProperty("--level", String(status.level || 0));
    setState(currentState);
    partialNode.textContent = status.partial ? `正在识别：${status.partial}` : "";
    partialNode.classList.toggle("is-visible", Boolean(status.partial));
    launchNode.textContent = status.launching
      ? status.launch_message || "正在启动本地语音模型…"
      : status.launch_message || "";
    launchNode.classList.toggle("is-visible", Boolean(status.launching || status.launch_message));

    const modeNode = metaNode.querySelector(".voice-mode b");
    if (modeNode) modeNode.textContent = status.mode === "turn" ? "轮流对话" : "Speech to Speech";

    const error = status.error || "";
    if (error && error !== lastError) {
      lastError = error;
      toast(error, "error", 7000);
    }
    if (!error) lastError = "";
    renderLines(Array.isArray(status.lines) ? status.lines : [], status.partial || "");
  }

  async function refresh() {
    if (!alive || polling) return;
    polling = true;
    try {
      const status = await api.voiceStatus();
      if (alive) apply(status);
    } catch (error) {
      if (alive) {
        setState("error");
        hintNode.textContent = `无法连接本机语音服务：${error.message}`;
      }
    } finally {
      polling = false;
    }
  }

  function startPolling(interval = 700) {
    if (timer) clearInterval(timer);
    timer = setInterval(refresh, interval);
  }

  async function toggle() {
    if (running) {
      running = false;
      setState("idle");
      try { await api.voiceStop(); } catch (error) { toast(error.message, "error"); }
      await refresh();
      return;
    }
    startBtn.disabled = true;
    try {
      const status = await api.voiceStart(characterId);
      apply(status);
      if (status.error) toast(status.error, "error", 7000);
      else toast(`已接通 ${character.name}`, "success", 2200);
    } catch (error) {
      setState("error");
      toast(error.message, "error", 7000);
    } finally {
      startBtn.disabled = false;
    }
  }

  async function mute() {
    try { await api.voiceMute(); } catch (error) { toast(error.message, "error"); }
  }

  async function launchLocal() {
    try {
      const status = await api.voiceLaunch();
      apply(status);
      toast("正在检查本机 Qwen3-TTS…", "info", 2600);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  setState("idle");
  await refresh();
  startPolling();

  return () => {
    alive = false;
    if (timer) clearInterval(timer);
    // 离开语音页就断开，避免界面看不到时麦克风还在采集。
    api.voiceStop().catch(() => {});
  };
}
