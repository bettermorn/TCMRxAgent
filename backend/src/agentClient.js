import { config } from "./config.js";

function headers(extra = {}) {
  const h = { "content-type": "application/json", ...extra };
  if (config.internalKey) h["x-internal-key"] = config.internalKey;
  return h;
}

export class AgentError extends Error {
  constructor(message, status = 502) {
    super(message);
    this.status = status;
  }
}

async function request(path, { method = "GET", body, timeout = config.agentTimeoutMs } = {}) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), timeout);
  try {
    const res = await fetch(config.agentUrl + path, {
      method,
      headers: headers(),
      body: body ? JSON.stringify(body) : undefined,
      signal: ctl.signal,
    });
    if (!res.ok) {
      const txt = await res.text().catch(() => "");
      throw new AgentError(`Agent 返回 ${res.status}：${txt.slice(0, 200)}`, res.status === 422 ? 400 : 502);
    }
    return await res.json();
  } catch (e) {
    if (e instanceof AgentError) throw e;
    if (e.name === "AbortError") throw new AgentError("Agent 响应超时", 504);
    throw new AgentError(`无法连接 Agent 服务：${e.message}`, 503);
  } finally {
    clearTimeout(t);
  }
}

export const agent = {
  health: () => request("/healthz", { timeout: 5000 }),
  ask: (payload) => request("/ask", { method: "POST", body: payload }),
  formulas: (qs = "") => request("/formulas" + qs),
  formula: (name) => request("/formulas/" + encodeURIComponent(name)),
  graph: (name) => request("/graph/" + encodeURIComponent(name)),
  search: (body) => request("/search", { method: "POST", body }),
  resetSession: (id) => request("/session/" + encodeURIComponent(id), { method: "DELETE" }),
  memory: (userId) => request("/memory/" + encodeURIComponent(userId)),
  forget: (userId) => request("/memory/" + encodeURIComponent(userId), { method: "DELETE" }),
  tools: () => request("/tools"),
  ontology: () => request("/ontology"),
  ontologyData: () => request("/ontology/data"),
  ontologyCq: () => request("/ontology/cq"),
  auditVerify: () => request("/audit/verify"),

  /** 流式：把 Agent 的 SSE 逐事件回调给调用方（trace / delta / final / error）。 */
  async askStream(payload, onEvent, signal) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), config.agentTimeoutMs);
    signal?.addEventListener("abort", () => ctl.abort());
    let res;
    try {
      res = await fetch(config.agentUrl + "/ask/stream", {
        method: "POST",
        headers: headers({ accept: "text/event-stream" }),
        body: JSON.stringify(payload),
        signal: ctl.signal,
      });
    } catch (e) {
      clearTimeout(t);
      throw new AgentError(e.name === "AbortError" ? "Agent 响应超时" : `无法连接 Agent 服务：${e.message}`, e.name === "AbortError" ? 504 : 503);
    }
    if (!res.ok || !res.body) {
      clearTimeout(t);
      throw new AgentError(`Agent 返回 ${res.status}`, res.status === 422 ? 400 : 502);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf("\n\n")) >= 0) {
          const block = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          let ev = "message";
          let data = "";
          for (const line of block.split("\n")) {
            if (line.startsWith("event:")) ev = line.slice(6).trim();
            else if (line.startsWith("data:")) data += line.slice(5).trim();
          }
          if (data) {
            try {
              await onEvent(ev, JSON.parse(data));
            } catch (e) {
              if (e?.name === "SyntaxError") continue;
              throw e;
            }
          }
        }
      }
    } finally {
      clearTimeout(t);
    }
  },
};
