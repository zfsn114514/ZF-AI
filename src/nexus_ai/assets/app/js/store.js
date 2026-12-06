/* 全局状态：角色、当前会话、消息缓存。 */

import { api } from "./api.js";

export const state = {
  meta: null,
  characters: [],
  groups: [],
  currentId: "",
  currentGroupId: "",
  messages: new Map(), // characterId -> message[]
  groupMessages: new Map(), // groupId -> message[]
  memes: [],
};

const listeners = new Set();
export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
export function emit(type, detail) {
  for (const fn of listeners) {
    try { fn(type, detail); } catch (err) { console.error(err); }
  }
}

const CURRENT_KEY = "nexus.character";

export function currentCharacter() {
  return state.characters.find((c) => c.id === state.currentId) || null;
}

export function selectCharacter(id, { silent = false } = {}) {
  if (!id) return;
  state.currentId = id;
  state.currentGroupId = "";
  try { localStorage.setItem(CURRENT_KEY, id); } catch (_) {}
  if (!silent) emit("character", id);
}

/* ---------------- 群聊 ---------------- */
const GROUP_KEY = "nexus.group";

export function currentGroup() {
  return state.groups.find((g) => g.id === state.currentGroupId) || null;
}

export function selectGroup(id, { silent = false } = {}) {
  if (!id) return;
  state.currentGroupId = id;
  state.currentId = "";
  try { localStorage.setItem(GROUP_KEY, id); } catch (_) {}
  if (!silent) emit("group", id);
}

export async function loadGroups({ force = false } = {}) {
  if (state.groups.length && !force) return state.groups;
  const data = await api.groups();
  state.groups = data.groups || [];
  emit("groups");
  return state.groups;
}

export async function loadGroupHistory(groupId, { force = false } = {}) {
  if (!force && state.groupMessages.has(groupId)) return state.groupMessages.get(groupId);
  const data = await api.groupMessages(groupId);
  const messages = data.messages || [];
  state.groupMessages.set(groupId, messages);
  return messages;
}

export function setGroupMessages(groupId, messages) {
  state.groupMessages.set(groupId, messages);
}

export function groupMember(group, id) {
  if (!group) return null;
  return (group.members || []).find((m) => m.id === id) || null;
}

export async function loadCharacters({ force = false } = {}) {
  if (state.characters.length && !force) {
    ensureSelection();
    return state.characters;
  }
  const data = await api.characters();
  state.characters = data.characters || [];
  ensureSelection();
  emit("characters");
  return state.characters;
}

function ensureSelection() {
  // 当前正在群聊时不要替用户"补选"一个角色——那会把群聊切回单聊
  if (state.currentGroupId && state.groups.some((g) => g.id === state.currentGroupId)) {
    return;
  }
  const saved = (() => {
    try { return localStorage.getItem(CURRENT_KEY) || ""; } catch (_) { return ""; }
  })();
  if (state.characters.some((c) => c.id === state.currentId)) return;
  const preferred =
    state.characters.find((c) => c.id === saved) || state.characters[0] || null;
  if (preferred) selectCharacter(preferred.id, { silent: true });
  else state.currentId = "";
}

export async function loadHistory(characterId, { force = false } = {}) {
  if (!force && state.messages.has(characterId)) return state.messages.get(characterId);
  const data = await api.history(characterId);
  const messages = data.messages || [];
  state.messages.set(characterId, messages);
  return messages;
}

export function setMessages(characterId, messages) {
  state.messages.set(characterId, messages);
}

export function touchCharacter(characterId, patch = {}) {
  const character = state.characters.find((c) => c.id === characterId);
  if (!character) return;
  Object.assign(character, patch);
  emit("characters");
}

export function lastMessageOf(characterId) {
  const list = state.messages.get(characterId);
  if (!list || !list.length) return null;
  return list[list.length - 1];
}
