// 后台集成测试：使用真实 PostgreSQL（TEST_DATABASE_URL / DATABASE_URL）+ 桩 Agent（本地 HTTP），无需启动 Python 服务。
import assert from "node:assert/strict";
import http from "node:http";
import { after, before, describe, it } from "node:test";

const DB = process.env.TEST_DATABASE_URL || process.env.DATABASE_URL;
if (!DB) {
  console.log("跳过：未设置 TEST_DATABASE_URL");
  process.exit(0);
}

// ---------------- 桩 Agent
const calls = [];
const stub = http.createServer((req, res) => {
  let body = "";
  req.on("data", (c) => (body += c));
  req.on("end", () => {
    const json = body ? JSON.parse(body) : {};
    calls.push({ method: req.method, url: req.url, json, key: req.headers["x-internal-key"] });
    if (req.url === "/healthz") return res.end(JSON.stringify({ status: "ok", db: true }));
    if (req.url === "/ask" && req.method === "POST") {
      if (json.question.includes("boom")) {
        res.statusCode = 500;
        return res.end("boom");
      }
      return res.setHeader("content-type", "application/json").end(
        JSON.stringify({ session_id: json.session_id, intent: "recommend", answer: `ANSWER:${json.question}`, candidates: [{ name: "桂枝汤" }], evidence: [], trace: [] }),
      );
    }
    if (req.url === "/ask/stream") {
      res.writeHead(200, { "content-type": "text/event-stream" });
      res.write(`event: trace\ndata: ${JSON.stringify({ step: "输入护栏" })}\n\n`);
      res.write(`event: delta\ndata: ${JSON.stringify({ text: "AN" })}\n\n`);
      res.write(`event: delta\ndata: ${JSON.stringify({ text: "SWER" })}\n\n`);
      res.write(`event: final\ndata: ${JSON.stringify({ session_id: json.session_id, intent: "recommend", answer: "ANSWER", candidates: [], evidence: [] })}\n\n`);
      return res.end();
    }
    if (req.url.startsWith("/session/")) return res.end(JSON.stringify({ ok: true }));
    if (req.url.startsWith("/memory/")) return res.end(JSON.stringify({ ok: true, studied: [] }));
    if (req.url.startsWith("/formulas")) return res.end(JSON.stringify({ count: 1, items: [{ name: "桂枝汤" }] }));
    if (req.url === "/ontology") return res.end(JSON.stringify({ version: "v0.1", counts: { classes: 5 }, classes: [] }));
    if (req.url === "/ontology/data") return res.end(JSON.stringify({ formulas: [] }));
    if (req.url === "/ontology/cq") return res.end(JSON.stringify({ all_ok: true, items: [] }));
    res.statusCode = 404;
    res.end("{}");
  });
});

let base;
let server;
let pool;

before(async () => {
  await new Promise((r) => stub.listen(0, "127.0.0.1", r));
  process.env.DATABASE_URL = DB;
  process.env.AGENT_URL = `http://127.0.0.1:${stub.address().port}`;
  process.env.INTERNAL_KEY = "k-test";
  process.env.JWT_SECRET = "test-secret";
  process.env.STATIC_DIR = "/nonexistent";
  process.env.RATE_LIMIT_PER_MIN = "1000";
  const { createApp } = await import("../src/app.js");
  const db = await import("../src/db.js");
  pool = db.pool;
  await db.initDb();
  await pool.query("TRUNCATE app_feedback, app_messages, app_conversations, app_users RESTART IDENTITY CASCADE");
  server = createApp().listen(0);
  base = `http://127.0.0.1:${server.address().port}`;
});

after(async () => {
  server.close();
  stub.close();
  await pool.end();
});

const j = (path, { method = "GET", body, headers = {} } = {}) =>
  fetch(base + path, { method, headers: { "content-type": "application/json", ...headers }, body: body ? JSON.stringify(body) : undefined });

const ANON_A = { "x-anonymous-id": "anon-aaaaaaaa" };
const ANON_B = { "x-anonymous-id": "anon-bbbbbbbb" };

describe("认证", () => {
  it("注册 / 登录 / me", async () => {
    let r = await j("/api/auth/register", { method: "POST", body: { username: "alice", password: "password123" } });
    assert.equal(r.status, 201);
    const { token } = await r.json();
    assert.ok(token);
    r = await j("/api/auth/register", { method: "POST", body: { username: "alice", password: "password123" } });
    assert.equal(r.status, 409);
    r = await j("/api/auth/login", { method: "POST", body: { username: "alice", password: "password123" } });
    assert.equal(r.status, 200);
    r = await j("/api/auth/login", { method: "POST", body: { username: "alice", password: "wrongpass" } });
    assert.equal(r.status, 401);
    r = await j("/api/auth/login", { method: "POST", body: { username: "nobody", password: "wrongpass" } });
    assert.equal(r.status, 401);
    r = await j("/api/auth/me", { headers: { authorization: `Bearer ${token}` } });
    assert.equal((await r.json()).user.name, "alice");
  });

  it("弱密码/非法用户名被拒", async () => {
    let r = await j("/api/auth/register", { method: "POST", body: { username: "bob", password: "short" } });
    assert.equal(r.status, 400);
    r = await j("/api/auth/register", { method: "POST", body: { username: "a b!", password: "password123" } });
    assert.equal(r.status, 400);
  });

  it("无效 token → 401；无身份访问会话 → 401", async () => {
    let r = await j("/api/conversations", { headers: { authorization: "Bearer garbage" } });
    assert.equal(r.status, 401);
    r = await j("/api/conversations");
    assert.equal(r.status, 401);
  });
});

describe("问答与会话", () => {
  let convId;
  let msgId;
  it("匿名用户可问答，落库，转发内部密钥与 user_id", async () => {
    const r = await j("/api/chat", { method: "POST", headers: ANON_A, body: { question: "发热恶风汗出", patient: { age: 30, sex: "男" } } });
    assert.equal(r.status, 200);
    const d = await r.json();
    convId = d.conversationId;
    msgId = d.messageId;
    assert.equal(d.reply.answer, "ANSWER:发热恶风汗出");
    const call = calls.filter((c) => c.url === "/ask").at(-1);
    assert.equal(call.key, "k-test");
    assert.equal(call.json.user_id, "a:anon-aaaaaaaa");
    assert.equal(call.json.session_id, convId);
    assert.equal(call.json.patient.age, 30);
  });

  it("同一会话继续追问，历史包含 4 条", async () => {
    let r = await j("/api/chat", { method: "POST", headers: ANON_A, body: { question: "它有什么禁忌", conversationId: convId } });
    assert.equal(r.status, 200);
    r = await j(`/api/conversations/${convId}`, { headers: ANON_A });
    const d = await r.json();
    assert.equal(d.messages.length, 4);
    assert.equal(d.messages[1].role, "assistant");
    assert.equal(d.conversation.title, "发热恶风汗出");
  });

  it("会话隔离：其他用户读/写/删 → 404", async () => {
    let r = await j(`/api/conversations/${convId}`, { headers: ANON_B });
    assert.equal(r.status, 404);
    r = await j("/api/chat", { method: "POST", headers: ANON_B, body: { question: "x", conversationId: convId } });
    assert.equal(r.status, 404);
    r = await j(`/api/conversations/${convId}`, { method: "DELETE", headers: ANON_B });
    assert.equal(r.status, 404);
  });

  it("参数校验：空问题/超长/非法会话ID", async () => {
    let r = await j("/api/chat", { method: "POST", headers: ANON_A, body: { question: "  " } });
    assert.equal(r.status, 400);
    r = await j("/api/chat", { method: "POST", headers: ANON_A, body: { question: "x".repeat(2001) } });
    assert.equal(r.status, 400);
    r = await j("/api/chat", { method: "POST", headers: ANON_A, body: { question: "ok", conversationId: "../etc" } });
    assert.equal(r.status, 400);
    r = await j("/api/chat", { method: "POST", headers: ANON_A, body: { question: "ok", patient: { age: 999 } } });
    assert.equal(r.status, 400);
  });

  it("非法 JSON → 400", async () => {
    const r = await fetch(base + "/api/chat", { method: "POST", headers: { "content-type": "application/json", ...ANON_A }, body: "{bad" });
    assert.equal(r.status, 400);
  });

  it("Agent 出错 → 502，且不产生半截会话消息", async () => {
    const before = (await pool.query("SELECT count(*)::int n FROM app_messages")).rows[0].n;
    const r = await j("/api/chat", { method: "POST", headers: ANON_A, body: { question: "boom" } });
    assert.ok([502, 503].includes(r.status));
    const after = (await pool.query("SELECT count(*)::int n FROM app_messages")).rows[0].n;
    assert.equal(after, before);
  });

  it("流式：meta → trace → delta → final(含 messageId)", async () => {
    const r = await j("/api/chat/stream", { method: "POST", headers: ANON_A, body: { question: "流式测试" } });
    assert.equal(r.status, 200);
    const txt = await r.text();
    for (const ev of ["event: meta", "event: trace", "event: delta", "event: final"]) assert.ok(txt.includes(ev), ev);
    const finalLine = txt.split("\n\n").find((b) => b.startsWith("event: final"));
    const data = JSON.parse(finalLine.split("data: ")[1]);
    assert.ok(data.messageId && data.conversationId);
  });

  it("反馈：只能评价自己会话的 assistant 消息；可修改", async () => {
    let r = await j(`/api/messages/${msgId}/feedback`, { method: "POST", headers: ANON_A, body: { rating: 1 } });
    assert.equal(r.status, 200);
    r = await j(`/api/messages/${msgId}/feedback`, { method: "POST", headers: ANON_A, body: { rating: -1, reason: "不准确", comment: "x" } });
    assert.equal(r.status, 200);
    const { rows } = await pool.query("SELECT rating FROM app_feedback WHERE message_id=$1", [msgId]);
    assert.equal(rows.length, 1);
    assert.equal(rows[0].rating, -1);
    r = await j(`/api/messages/${msgId}/feedback`, { method: "POST", headers: ANON_B, body: { rating: 1 } });
    assert.equal(r.status, 404);
    r = await j(`/api/messages/${msgId}/feedback`, { method: "POST", headers: ANON_A, body: { rating: 5 } });
    assert.equal(r.status, 400);
  });

  it("重命名与删除；删除会通知 Agent 清会话", async () => {
    let r = await j(`/api/conversations/${convId}`, { method: "PATCH", headers: ANON_A, body: { title: "新标题" } });
    assert.equal((await r.json()).title, "新标题");
    r = await j(`/api/conversations/${convId}`, { method: "DELETE", headers: ANON_A });
    assert.equal(r.status, 200);
    assert.ok(calls.some((c) => c.method === "DELETE" && c.url === `/session/${convId}`));
    r = await j(`/api/conversations/${convId}`, { headers: ANON_A });
    assert.equal(r.status, 404);
  });

  it("删除我的全部数据", async () => {
    await j("/api/chat", { method: "POST", headers: ANON_B, body: { question: "q1 数据" } });
    const r = await j("/api/me/data", { method: "DELETE", headers: ANON_B });
    assert.equal(r.status, 200);
    const { rows } = await pool.query("SELECT count(*)::int n FROM app_conversations WHERE user_key='a:anon-bbbbbbbb'");
    assert.equal(rows[0].n, 0);
    assert.ok(calls.some((c) => c.method === "DELETE" && c.url.startsWith("/memory/")));
  });
});

describe("其他", () => {
  it("启动时自动建库：不存在则创建，存在则跳过，端口不通则原样报错", async () => {
    const { ensureDatabase } = await import("../src/db.js");
    const u = new URL(DB);
    u.pathname = "/tcmrx_node_auto_" + Date.now();
    assert.equal(await ensureDatabase(u.toString()), true);
    assert.equal(await ensureDatabase(u.toString()), false);
    const adminUrl = new URL(DB);
    adminUrl.pathname = "/postgres";
    const { default: pgmod } = await import("pg");
    const c = new pgmod.Client({ connectionString: adminUrl.toString() });
    await c.connect();
    await c.query(`DROP DATABASE "${u.pathname.slice(1)}"`);
    await c.end();
    const bad = new URL(DB);
    bad.port = "1";
    await assert.rejects(() => ensureDatabase(bad.toString()));
  });

  it("知识浏览透传（无需登录）", async () => {
    const r = await j("/api/formulas?q=桂枝");
    assert.equal(r.status, 200);
    assert.equal((await r.json()).items[0].name, "桂枝汤");
  });

  it("本体浏览透传（无需登录）", async () => {
    const r = await j("/api/ontology");
    assert.equal(r.status, 200);
    assert.equal((await r.json()).version, "v0.1");
    const d = await j("/api/ontology/data");
    assert.equal(d.status, 200);
    assert.ok("formulas" in (await d.json()));
    const cq = await (await j("/api/ontology/cq")).json();
    assert.equal(cq.all_ok, true);
  });

  it("健康检查", async () => {
    const r = await j("/api/health");
    assert.equal(r.status, 200);
    assert.equal((await r.json()).agent.status, "ok");
  });

  it("未知接口 404 JSON", async () => {
    const r = await j("/api/nope");
    assert.equal(r.status, 404);
    assert.ok((await r.json()).error);
  });

  it("安全响应头", async () => {
    const r = await j("/api/health");
    assert.equal(r.headers.get("x-powered-by"), null);
    assert.ok(r.headers.get("x-content-type-options"));
  });
});
