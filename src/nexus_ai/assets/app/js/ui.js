/* 通用 UI 工具：DOM、图标、头像、Markdown、Toast、模态。 */

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") node.className = value;
    else if (key === "html") node.innerHTML = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) node.setAttribute(key, "");
    else node.setAttribute(key, value);
  }
  for (const child of [].concat(children)) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}

export function escapeHtml(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/* ---------------- 图标 ---------------- */
const ICONS = {
  chat: '<path d="M20.5 11.6c0 4.2-3.8 7.6-8.5 7.6-1 0-2-.2-2.9-.5L4 21l1.3-4.3A7.3 7.3 0 0 1 3.5 11.6C3.5 7.4 7.3 4 12 4s8.5 3.4 8.5 7.6Z"/>',
  users: '<path d="M16 19v-1.5a3.5 3.5 0 0 0-3.5-3.5h-5A3.5 3.5 0 0 0 4 17.5V19"/><circle cx="10" cy="8" r="3.2"/><path d="M20 19v-1.4a3.4 3.4 0 0 0-2.6-3.3M15.6 5.2a3.2 3.2 0 0 1 0 5.6"/>',
  book: '<path d="M5 4.5A1.5 1.5 0 0 1 6.5 3H19v18H6.5A1.5 1.5 0 0 1 5 19.5v-15Z"/><path d="M5 17.5A1.5 1.5 0 0 1 6.5 16H19"/><path d="M9 7h6"/>',
  brain: '<path d="M9.5 4a2.5 2.5 0 0 0-2.5 2.5c-1.7.3-3 1.8-3 3.6 0 .9.3 1.7.9 2.3A3.4 3.4 0 0 0 8 15.4c.3 1.4 1.5 2.4 3 2.4h.5V4.8A1 1 0 0 0 10.5 4h-1Z"/><path d="M14.5 4A2.5 2.5 0 0 1 17 6.5c1.7.3 3 1.8 3 3.6 0 .9-.3 1.7-.9 2.3a3.4 3.4 0 0 1-3.1 3c-.3 1.4-1.5 2.4-3 2.4h-.5V4.8A1 1 0 0 1 13.5 4h1Z"/><path d="M12 18v2.5"/>',
  pulse: '<path d="M3 12h3.5l2-5 3 10 2.5-7 1.7 4H21"/>',
  sliders: '<path d="M4 7h8M16 7h4M4 17h4M12 17h8"/><circle cx="14" cy="7" r="2.2"/><circle cx="10" cy="17" r="2.2"/>',
  mic: '<rect x="9" y="3.5" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3M8.5 21h7"/>',
  volume: '<path d="M11 5 6.5 9H3.5v6h3L11 19V5Z"/><path d="M15.4 8.6a5 5 0 0 1 0 6.8"/><path d="M18.4 6a8.6 8.6 0 0 1 0 12"/>',
  phone: '<path d="M7.2 3.8 4.6 5.4c-1 .6-1.4 1.8-1 2.9 2.2 5.8 6.3 9.9 12.1 12.1 1.1.4 2.3 0 2.9-1l1.6-2.6c.5-.8.2-1.9-.6-2.4l-3.2-1.9c-.7-.4-1.6-.3-2.2.3l-1.1 1.1a16.8 16.8 0 0 1-4.9-4.9l1.1-1.1c.6-.6.7-1.5.3-2.2L8.8 4.4c-.4-.8-1.5-1.1-2.3-.6Z"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m16.2 16.2 4.3 4.3"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  send: '<path d="M4.5 12 20 4.5 15.5 20l-3.8-6.2L4.5 12Z"/>',
  close: '<path d="m6 6 12 12M18 6 6 18"/>',
  more: '<circle cx="5" cy="12" r="1.4"/><circle cx="12" cy="12" r="1.4"/><circle cx="19" cy="12" r="1.4"/>',
  smile: '<circle cx="12" cy="12" r="8.5"/><path d="M9 10h.01M15 10h.01M8.8 14.2c.8 1 1.9 1.6 3.2 1.6s2.4-.6 3.2-1.6"/>',
  trash: '<path d="M4 7h16M9 7V5.5A1.5 1.5 0 0 1 10.5 4h3A1.5 1.5 0 0 1 15 5.5V7M6.5 7l.8 12a1.6 1.6 0 0 0 1.6 1.5h6.2a1.6 1.6 0 0 0 1.6-1.5l.8-12"/>',
  edit: '<path d="M4 20h4L20 8l-4-4L4 16v4Z"/><path d="m14.5 5.5 4 4"/>',
  check: '<path d="m5 12.5 4.5 4.5L19 7"/>',
  refresh: '<path d="M20 11a8 8 0 1 0-2.3 6.3"/><path d="M20 5v6h-6"/>',
  chevron: '<path d="m9 6 6 6-6 6"/>',
  sparkle: '<path d="M12 3.5 13.8 9l5.7 1.8-5.7 1.8L12 18.5l-1.8-5.9L4.5 10.8 10.2 9 12 3.5Z"/><path d="M19 16.5 19.7 18l1.5.7-1.5.7-.7 1.5-.7-1.5-1.5-.7 1.5-.7.7-1.5Z"/>',
  link: '<path d="M10 14a4 4 0 0 0 5.7 0l2.6-2.6a4 4 0 1 0-5.7-5.7L11 7.3"/><path d="M14 10a4 4 0 0 0-5.7 0l-2.6 2.6a4 4 0 1 0 5.7 5.7l1.6-1.6"/>',
  copy: '<rect x="9" y="9" width="11" height="11" rx="2.2"/><path d="M15 5.5A1.5 1.5 0 0 0 13.5 4H6a2 2 0 0 0-2 2v7.5A1.5 1.5 0 0 0 5.5 15"/>',
  stop: '<rect x="7" y="7" width="10" height="10" rx="2"/>',
  arrow: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  quote: '<path d="M9 6c-2.8 0-5 2.2-5 5v7h6v-6H6.2C6.4 9.7 7.5 8.4 9 8V6Z"/><path d="M20 6c-2.8 0-5 2.2-5 5v7h6v-6h-3.8c.2-2.3 1.3-3.6 2.8-4V6Z"/>',
};

export function icon(name, cls = "") {
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ICONS.sparkle}</svg>`;
}

/* ---------------- 头像 ---------------- */
const GRADIENTS = [
  ["#6ee7c7", "#3b82f6"],
  ["#7cb2ff", "#b28dff"],
  ["#ffb27a", "#ff8fa3"],
  ["#b28dff", "#ff8fa3"],
  ["#6ee7c7", "#a3e635"],
  ["#60a5fa", "#22d3ee"],
  ["#f0abfc", "#818cf8"],
  ["#fbbf24", "#fb7185"],
];

function hash(text) {
  let h = 0;
  const s = String(text || "");
  for (let i = 0; i < s.length; i += 1) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return h;
}

export function gradientFor(seed) {
  const [a, b] = GRADIENTS[hash(seed) % GRADIENTS.length];
  return `linear-gradient(135deg, ${a}, ${b})`;
}

export function avatarHtml(name, { url = "", color = "", size = "", cls = "" } = {}) {
  const classes = ["avatar", size ? `avatar--${size}` : "", cls].filter(Boolean).join(" ");
  const bg = color || gradientFor(name);
  const initial = String(name || "?").trim().slice(0, 1).toUpperCase();
  if (url) {
    return `<span class="${classes}" style="background:${bg}"><img src="${escapeHtml(url)}" alt="${escapeHtml(name)}" loading="lazy" /></span>`;
  }
  return `<span class="${classes}" style="background:${bg}">${escapeHtml(initial)}</span>`;
}

/** 返回可直接 append 的头像节点。 */
export function avatarNode(name, options = {}) {
  const holder = document.createElement("span");
  holder.innerHTML = avatarHtml(name, options);
  return holder.firstElementChild;
}

/* ---------------- Markdown ---------------- */
export function renderMarkdown(source) {
  let text = String(source ?? "").replace(/\r\n/g, "\n");
  const blocks = [];
  text = text.replace(/```([\w-]*)\n([\s\S]*?)```/g, (_m, lang, code) => {
    blocks.push(`<pre><code data-lang="${escapeHtml(lang)}">${escapeHtml(code.replace(/\n$/, ""))}</code></pre>`);
    return `\u0000B${blocks.length - 1}\u0000`;
  });

  let html = escapeHtml(text);
  html = html.replace(/`([^`\n]+)`/g, "<code>$1</code>");
  html = html.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/(^|[\s（(])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  html = html.replace(/~~([^~\n]+)~~/g, "<del>$1</del>");
  html = html.replace(
    /\[([^\]]+)\]\((https?:[^)\s]+)\)/g,
    '<a href="$2" target="_blank" rel="noreferrer noopener">$1</a>',
  );
  html = html.replace(
    /(^|[\s(])(https?:\/\/[^\s<)]+[^\s<).,，。])/g,
    '$1<a href="$2" target="_blank" rel="noreferrer noopener">$2</a>',
  );

  const lines = html.split("\n");
  const out = [];
  let list = null;
  let para = [];
  const flushPara = () => {
    if (para.length) {
      out.push(`<p>${para.join("<br />")}</p>`);
      para = [];
    }
  };
  const closeList = () => {
    if (list) {
      out.push(`</${list}>`);
      list = null;
    }
  };

  for (const raw of lines) {
    const line = raw.trimEnd();
    if (!line.trim()) {
      flushPara();
      closeList();
      continue;
    }
    if (/^\u0000B\d+\u0000$/.test(line.trim())) {
      flushPara();
      closeList();
      out.push(line.trim());
      continue;
    }
    const heading = line.match(/^(#{1,4})\s+(.*)$/);
    if (heading) {
      flushPara();
      closeList();
      const level = Math.min(heading[1].length + 1, 4);
      out.push(`<h${level}>${heading[2]}</h${level}>`);
      continue;
    }
    if (/^(-{3,}|\*{3,})$/.test(line.trim())) {
      flushPara();
      closeList();
      out.push("<hr />");
      continue;
    }
    const quote = line.match(/^&gt;\s?(.*)$/);
    if (quote) {
      flushPara();
      closeList();
      out.push(`<blockquote>${quote[1]}</blockquote>`);
      continue;
    }
    const ul = line.match(/^\s*[-*·]\s+(.*)$/);
    const ol = line.match(/^\s*\d+[.、)]\s+(.*)$/);
    if (ul || ol) {
      flushPara();
      const wanted = ul ? "ul" : "ol";
      if (list !== wanted) {
        closeList();
        list = wanted;
        out.push(`<${wanted}>`);
      }
      out.push(`<li>${(ul || ol)[1]}</li>`);
      continue;
    }
    closeList();
    para.push(line);
  }
  flushPara();
  closeList();

  let result = out.join("");
  result = result.replace(/\u0000B(\d+)\u0000/g, (_m, index) => blocks[Number(index)] || "");
  return result;
}

/* ---------------- Toast ---------------- */
let toastRoot = null;
export function toast(message, type = "ok", timeout = 3200) {
  toastRoot = toastRoot || document.getElementById("toast-root");
  if (!toastRoot) return;
  const node = el("div", { class: `toast toast--${type}` }, [
    el("span", { class: "toast__dot" }),
    el("span", { text: message }),
  ]);
  toastRoot.append(node);
  const remove = () => {
    if (!node.isConnected) return;
    node.classList.add("is-out");
    setTimeout(() => node.remove(), 320);
  };
  setTimeout(remove, timeout);
  node.addEventListener("click", remove);
  return remove;
}

/* ---------------- 模态 ---------------- */
export function openSheet({ title, sub = "", body = null, footer = null, wide = false, onClose = null }) {
  const root = document.getElementById("overlay-root");
  const overlay = el("div", { class: "overlay", role: "dialog", "aria-modal": "true" });
  const sheet = el("div", { class: `sheet${wide ? " sheet--wide" : ""}` });
  const head = el("div", { class: "sheet__head" }, [
    el("div", {}, [
      el("div", { class: "sheet__title", text: title }),
      sub ? el("div", { class: "sheet__sub", text: sub }) : null,
    ]),
    el("button", { class: "icon-btn", html: icon("close"), "aria-label": "关闭" }),
  ]);
  const bodyNode = el("div", { class: "sheet__body" });
  if (body instanceof Node) bodyNode.append(body);
  else if (typeof body === "string") bodyNode.innerHTML = body;
  sheet.append(head, bodyNode);
  if (footer) {
    const foot = el("div", { class: "sheet__foot" });
    if (footer instanceof Node) foot.append(footer);
    else foot.innerHTML = footer;
    sheet.append(foot);
  }
  overlay.append(sheet);
  root.append(overlay);

  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    overlay.remove();
    document.removeEventListener("keydown", onKey);
    if (onClose) onClose();
  };
  const onKey = (event) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      close();
    }
  };
  document.addEventListener("keydown", onKey);
  head.querySelector("button").addEventListener("click", close);
  overlay.addEventListener("mousedown", (event) => {
    if (event.target === overlay) close();
  });
  return { close, root: overlay, body: bodyNode, sheet };
}

export function confirmSheet({ title, message, confirmText = "确认", danger = false }) {
  return new Promise((resolve) => {
    const body = el("p", { class: "muted", text: message, style: "line-height:1.8" });
    const footer = el("div", { class: "row" });
    const cancel = el("button", { class: "btn btn--ghost", text: "取消" });
    const ok = el("button", {
      class: `btn ${danger ? "btn--danger" : "btn--primary"}`,
      text: confirmText,
    });
    footer.append(cancel, ok);
    const sheet = openSheet({ title, body, footer, onClose: () => resolve(false) });
    cancel.addEventListener("click", () => { sheet.close(); });
    ok.addEventListener("click", () => {
      resolve(true);
      sheet.close();
    });
  });
}

export function debounce(fn, wait = 220) {
  let timer = 0;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

export function relTime(value) {
  if (!value) return "";
  const text = String(value);
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) {
    const today = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    const now = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;
    if (text === now) return "今天";
    return text.slice(5).replace("-", "/");
  }
  const date = new Date(text);
  if (Number.isNaN(date.getTime())) return text;
  const diff = (Date.now() - date.getTime()) / 1000;
  if (diff < 60) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  if (diff < 86400 * 7) return `${Math.floor(diff / 86400)} 天前`;
  return `${date.getMonth() + 1}/${date.getDate()}`;
}

export function copyText(text) {
  const value = String(text ?? "");
  // 桌面壳（QtWebEngine / WebView2）里 navigator.clipboard 常年被裁，
  // 先让本地后端写系统剪贴板，后端不在（纯浏览器打开网页）再退回浏览器 API。
  return backendCopy(value).then((ok) => (ok ? true : browserCopy(value)));
}

function backendCopy(text) {
  let token = "";
  try { token = sessionStorage.getItem("nexus.token") || ""; } catch (_) {}
  const payload = { "Content-Type": "application/json" };
  if (token) payload["X-Access-Token"] = token;
  return fetch("/api/v2/clipboard", {
    method: "POST",
    headers: payload,
    body: JSON.stringify({ text }),
  })
    .then((res) => (res.ok ? res.json() : null))
    .then((data) => Boolean(data) && data.ok !== false)
    .catch(() => false);
}

function browserCopy(text) {
  try {
    const run = navigator.clipboard?.writeText(text);
    if (run && run.then) return run.then(() => true).catch(() => fallbackCopy(text));
  } catch (_) {}
  return Promise.resolve(fallbackCopy(text));
}

function fallbackCopy(text) {
  const area = document.createElement("textarea");
  area.value = text;
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.append(area);
  area.focus();
  area.select();
  let ok = false;
  try { ok = document.execCommand("copy") === true; } catch (_) { ok = false; }
  area.remove();
  return ok;
}
