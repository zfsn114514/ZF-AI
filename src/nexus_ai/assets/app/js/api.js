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
  cancel: (characterId) => request("POST", "/api/cancel", { character_id: characterId }),
};

/**
 * 流式对话。
 * @returns {Promise<{cancelled:boolean}>}
 */
export async function streamChat(options) {
  const {
    characterId, text, memeCategory = "",
    onChunk = () => {}, onThinking = () => {}, onDone = () => {}, onError = () => {},
    signal,
  } = options;
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: headers({ Accept: "text/event-stream" }),
    body: JSON.stringify({ character_id: characterId, text, meme_category: memeCategory }),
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
