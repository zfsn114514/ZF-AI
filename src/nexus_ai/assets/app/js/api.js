/* 与本地 Python 后端通信的最小客户端。 */

const TOKEN_KEY = "nexus.token";

function readToken() {
  const url = new URL(location.href);
  const fromUrl = url.searchParams.get("token");
  if (fromUrl) {
    try { sessionStorage.setItem(TOKEN_KEY, fromUrl); } catch (_) {}
    url.searchParams.delete("token");
    history.replaceState(null, "", url.pathname + url.hash);
    return fromUrl;
  }
  try { return sessionStorage.getItem(TOKEN_KEY) || ""; } catch (_) { return ""; }
}

export const token = readToken();

function headers(extra = {}) {
  const h = { "Content-Type": "application/json", ...extra };
  if (token) h["X-Access-Token"] = token;
  return h;
}

async function request(method, path, body) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: headers(),
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    // fetch 只在网络层失败时抛错（后端没起 / 端口不对 / 被代理或防火墙拦掉），
    // 原始信息是英文 "Failed to fetch"，包一层中文说明再往上抛。
    const err = new Error(
      `连不上本地后端服务（${(error && error.message) || error}）`,
    );
    err.network = true;
    throw err;
  }
  const text = await res.text();
  let data = {};
  try { data = text ? JSON.parse(text) : {}; } catch (_) { data = { error: text }; }
  if (!res.ok || data.ok === false) {
    const err = new Error(data.error || `请求失败（HTTP ${res.status}）`);
    err.status = res.status;
    throw err;
  }
  return data;
}

export const api = {
  get: (path) => request("GET", path),
  post: (path, body) => request("POST", path, body ?? {}),
  put: (path, body) => request("PUT", path, body ?? {}),
  patch: (path, body) => request("PATCH", path, body ?? {}),
  del: (path) => request("DELETE", path),

  meta: () => request("GET", "/api/v2/meta"),
  characters: () => request("GET", "/api/v2/characters"),
  saveCharacter: (data, id = "") =>
    request(id ? "PATCH" : "POST", `/api/v2/characters${id ? "/" + encodeURIComponent(id) : ""}`, data),
  deleteCharacter: (id) => request("DELETE", `/api/v2/characters/${encodeURIComponent(id)}`),
  /* 头像：传方形裁剪后的 dataURL（已压缩），clear=true 表示移除。 */
  uploadAvatar: (characterId, image = "", clear = false) =>
    request("POST", "/api/avatar", { character_id: characterId, image, clear }),
  history: (characterId) =>
    request("GET", `/api/history?character_id=${encodeURIComponent(characterId)}`),
  journal: (characterId, limit = 60) =>
    request("GET", `/api/v2/journal?character_id=${encodeURIComponent(characterId)}&limit=${limit}`),
  addJournal: (characterId, content) =>
    request("POST", "/api/v2/journal", { character_id: characterId, content }),
  deleteJournal: (id) => request("DELETE", `/api/v2/journal/${encodeURIComponent(id)}`),
  memories: (characterId, q = "") =>
    request(
      "GET",
      `/api/v2/memories?character_id=${encodeURIComponent(characterId)}${q ? "&q=" + encodeURIComponent(q) : ""}`,
    ),
  addMemory: (data) => request("POST", "/api/v2/memories", data),
  updateMemory: (id, data) => request("PATCH", `/api/v2/memories/${encodeURIComponent(id)}`, data),
  deleteMemory: (id) => request("DELETE", `/api/v2/memories/${encodeURIComponent(id)}`),
  timeline: (characterId) =>
    request("GET", `/api/v2/timeline?character_id=${encodeURIComponent(characterId)}`),
  settings: () => request("GET", "/api/v2/settings"),
  saveSettings: (values) => request("PUT", "/api/v2/settings", { values }),
  providers: () => request("GET", "/api/v2/providers"),
  memeCategories: () => request("GET", "/api/v2/memes"),
  memeImages: (category) => request("GET", `/api/v2/memes?category=${encodeURIComponent(category)}`),
  saveProvider: (data) => request("POST", "/api/v2/providers", data),
  deleteProvider: (id) => request("DELETE", `/api/v2/providers/${encodeURIComponent(id)}`),
  scanModels: (data) => request("POST", "/api/v2/providers/scan", data),
  testProvider: (data) => request("POST", "/api/v2/providers/test", data),
  detectLocalServers: () => request("POST", "/api/v2/providers/detect", {}),
  checkUpdate: () => request("GET", "/api/v2/update/check"),
  openUpdate: (url) => request("POST", "/api/v2/update/open", { url }),
  voiceStatus: () => request("GET", "/api/v2/voice/status"),
  voiceStart: (characterId) => request("POST", "/api/v2/voice/start", { character_id: characterId }),
  voiceStop: () => request("POST", "/api/v2/voice/stop", {}),
  voiceMute: () => request("POST", "/api/v2/voice/mute", {}),
  voiceLaunch: () => request("POST", "/api/v2/voice/launch", {}),
  /* 输入框麦克风：一次性听写，只回填输入框，不自动发送 */
  dictateStart: () => request("POST", "/api/v2/dictate/start", {}),
  dictateStop: () => request("POST", "/api/v2/dictate/stop", {}),
  dictateStatus: () => request("GET", "/api/v2/dictate"),
  /* 气泡朗读（再点一次重新朗读） */
  speak: (text, characterId = "") =>
    request("POST", "/api/v2/tts", { text, character_id: characterId }),
  /* 朗读进度：{running, phase, index, total, elapsed} */
  ttsProgress: () => request("GET", "/api/v2/tts"),
  cancel: (characterId) => request("POST", "/api/cancel", { character_id: characterId }),

  /* ---------------- 群聊 ---------------- */
  groups: () => request("GET", "/api/v2/groups"),
  createGroup: (data) => request("POST", "/api/v2/groups", data),
  updateGroup: (id, data) => request("PATCH", `/api/v2/groups/${encodeURIComponent(id)}`, data),
  deleteGroup: (id) => request("DELETE", `/api/v2/groups/${encodeURIComponent(id)}`),
  groupMessages: (id) => request("GET", `/api/v2/groups/${encodeURIComponent(id)}/messages`),
  cancelGroup: (id) => request("POST", "/api/cancel", { group_id: id }),
};

/**
 * 逐条解析 SSE：把 `event:` / `data:` 帧交给 onEvent(event, payload)。
 * 两个流式接口（单聊 / 群聊）共用，避免各写一份解析器。
 */
async function readSSE(res, onEvent) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index;
    while ((index = buffer.indexOf("\n\n")) >= 0) {
      const raw = buffer.slice(0, index);
      buffer = buffer.slice(index + 2);
      let event = "message";
      const dataLines = [];
      for (const line of raw.split("\n")) {
        if (line.startsWith(":")) continue;
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (!dataLines.length) continue;
      let payload = {};
      try { payload = JSON.parse(dataLines.join("\n")); } catch (_) { continue; }
      onEvent(event, payload);
    }
  }
}

/**
 * 群聊流式对话。
 *
 * 事件：user_message / speaker_start / chunk / message / turn_end /
 *       turn_error / idle / done / error。
 */
export async function streamGroupChat({
  groupId, text, signal,
  onEvent = () => {},
}) {
  const res = await fetch("/api/group-chat", {
    method: "POST",
    headers: headers({ Accept: "text/event-stream" }),
    body: JSON.stringify({ group_id: groupId, text }),
    signal,
  });
  if (!res.ok || !res.body) {
    let message = `发送失败（HTTP ${res.status}）`;
    try {
      const data = await res.json();
      if (data && data.error) message = data.error;
    } catch (_) {}
    throw new Error(message);
  }
  await readSSE(res, onEvent);
  return { cancelled: false };
}

/**
 * 流式对话。
 * @returns {Promise<{cancelled:boolean}>}
 */
export async function streamChat(options) {
  const {
    characterId, text, memeCategory = "", memeName = "",
    onChunk = () => {}, onThinking = () => {}, onDone = () => {}, onError = () => {},
    signal,
  } = options;
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: headers({ Accept: "text/event-stream" }),
    body: JSON.stringify({
      character_id: characterId,
      text,
      meme_category: memeCategory,
      meme_name: memeName,
    }),
    signal,
  });
  if (!res.ok || !res.body) {
    let message = `发送失败（HTTP ${res.status}）`;
    try {
      const data = await res.json();
      if (data && data.error) message = data.error;
    } catch (_) {}
    throw new Error(message);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index;
    while ((index = buffer.indexOf("\n\n")) >= 0) {
      const raw = buffer.slice(0, index);
      buffer = buffer.slice(index + 2);
      let event = "message";
      const dataLines = [];
      for (const line of raw.split("\n")) {
        if (line.startsWith(":")) continue;
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
      }
      if (!dataLines.length) continue;
      let payload = {};
      try { payload = JSON.parse(dataLines.join("\n")); } catch (_) { continue; }
      if (event === "chunk") onChunk(payload.text || "");
      else if (event === "thinking") onThinking(payload.text || "");
      else if (event === "done") onDone(payload.message || null);
      else if (event === "error") onError(payload.error || "生成失败");
    }
  }
  return { cancelled: false };
}
