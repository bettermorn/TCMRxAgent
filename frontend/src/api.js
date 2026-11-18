// 与后台通信的薄封装：身份（JWT 或匿名ID）、JSON 请求、SSE 流式读取。

const TOKEN_KEY = "tcmrx.token";
const ANON_KEY = "tcmrx.anon";
const USER_KEY = "tcmrx.user";

function randomId() {
  const a = new Uint8Array(12);
  crypto.getRandomValues(a);
  return "anon-" + Array.from(a, (b) => b.toString(16).padStart(2, "0")).join("");
}

export const session = {
  get token() { return localStorage.getItem(TOKEN_KEY); },
  get user() { try { return JSON.parse(localStorage.getItem(USER_KEY) || "null"); } catch { return null; } },
  get anonId() {
    let v = localStorage.getItem(ANON_KEY);
    if (!v) { v = randomId(); localStorage.setItem(ANON_KEY, v); }
    return v;
  },
  set(token, user) { localStorage.setItem(TOKEN_KEY, token); localStorage.setItem(USER_KEY, JSON.stringify(user)); },
  clear() { localStorage.removeItem(TOKEN_KEY); localStorage.removeItem(USER_KEY); },
};

function authHeaders() {
  const h = { "content-type": "application/json" };
  if (session.token) h.authorization = `Bearer ${session.token}`;
  else h["x-anonymous-id"] = session.anonId;
  return h;
}

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

export async function api(path, { method = "GET", body } = {}) {
  let res;
  try {
    res = await fetch("/api" + path, { method, headers: authHeaders(), body: body ? JSON.stringify(body) : undefined });
  } catch {
    throw new ApiError("无法连接服务器，请检查网络或稍后重试", 0);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && session.token) session.clear();
    throw new ApiError(data.error || `请求失败（${res.status}）`, res.status);
  }
  return data;
}

/** 解析 SSE 文本块 → [{event, data}] 并返回剩余缓冲。导出以便单测。 */
export function parseSSE(buffer) {
  const events = [];
  let rest = buffer;
  let idx;
  while ((idx = rest.indexOf("\n\n")) >= 0) {
    const block = rest.slice(0, idx);
    rest = rest.slice(idx + 2);
    let event = "message";
    let data = "";
    for (const line of block.split("\n")) {
      if (line.startsWith("event:")) event = line.slice(6).trim();
      else if (line.startsWith("data:")) data += line.slice(5).trim();
    }
    if (data) {
      try { events.push({ event, data: JSON.parse(data) }); } catch { /* 忽略损坏的事件 */ }
    }
  }
  return { events, rest };
}

export async function chatStream(payload, onEvent, signal) {
  let res;
  try {
    res = await fetch("/api/chat/stream", { method: "POST", headers: authHeaders(), body: JSON.stringify(payload), signal });
  } catch (e) {
    if (e.name === "AbortError") throw e;
    throw new ApiError("无法连接服务器，请检查网络或稍后重试", 0);
  }
  if (!res.ok) {
    const d = await res.json().catch(() => ({}));
    throw new ApiError(d.error || `请求失败（${res.status}）`, res.status);
  }
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const { events, rest } = parseSSE(buf);
    buf = rest;
    for (const e of events) onEvent(e.event, e.data);
  }
}
