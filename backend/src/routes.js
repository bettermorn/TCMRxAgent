import { randomBytes } from "node:crypto";
import { Router } from "express";
import { z } from "zod";
import { agent } from "./agentClient.js";
import { requireUser } from "./auth.js";
import { pool } from "./db.js";

export const apiRouter = Router();

const patientSchema = z
  .object({
    age: z.number().int().min(0).max(130).nullable().optional(),
    sex: z.enum(["男", "女", "未知"]).optional(),
    pregnant: z.boolean().nullable().optional(),
    conditions: z.array(z.string().max(40)).max(12).optional(),
    notes: z.string().max(300).optional(),
  })
  .optional();

const askSchema = z.object({
  question: z.string().trim().min(1, "问题不能为空").max(2000, "问题过长（最多2000字）"),
  conversationId: z.string().regex(/^[A-Za-z0-9_-]{8,64}$/).optional(),
  patient: patientSchema,
});

const newId = () => randomBytes(8).toString("hex");

async function ownConversation(id, userKey) {
  const { rows } = await pool.query("SELECT * FROM app_conversations WHERE id=$1 AND user_key=$2", [id, userKey]);
  return rows[0] || null;
}

function titleOf(q) {
  const t = q.replace(/\s+/g, " ").trim();
  return t.length > 24 ? t.slice(0, 24) + "…" : t;
}

/** 校验/准备会话：返回 {convId, isNew}。会话不属于当前用户 → 404（不泄露存在性）。 */
async function prepareConversation(user, body) {
  if (body.conversationId) {
    const c = await ownConversation(body.conversationId, user.key);
    if (!c) throw Object.assign(new Error("会话不存在"), { status: 404 });
    return { convId: c.id, isNew: false };
  }
  const id = newId();
  await pool.query("INSERT INTO app_conversations(id,user_key,title,patient) VALUES ($1,$2,$3,$4)", [
    id, user.key, titleOf(body.question), JSON.stringify(body.patient || {}),
  ]);
  return { convId: id, isNew: true };
}

async function persist(convId, question, reply, patient) {
  const client = await pool.connect();
  try {
    await client.query("BEGIN");
    await client.query("INSERT INTO app_messages(conv_id,role,content) VALUES ($1,'user',$2)", [convId, question]);
    const { rows } = await client.query(
      "INSERT INTO app_messages(conv_id,role,content,payload) VALUES ($1,'assistant',$2,$3) RETURNING id",
      [convId, reply.answer, JSON.stringify(reply)],
    );
    await client.query(
      "UPDATE app_conversations SET updated_at=now(), patient = CASE WHEN $2::jsonb = '{}'::jsonb THEN patient ELSE $2::jsonb END WHERE id=$1",
      [convId, JSON.stringify(patient || {})],
    );
    await client.query("COMMIT");
    return rows[0].id;
  } catch (e) {
    await client.query("ROLLBACK");
    throw e;
  } finally {
    client.release();
  }
}

function agentPayload(user, convId, body) {
  return { question: body.question, session_id: convId, user_id: user.key, patient: body.patient || null };
}

// ---------------------------------------------------------------- 问答
apiRouter.post("/chat", requireUser, async (req, res, next) => {
  try {
    const body = askSchema.parse(req.body);
    const { convId } = await prepareConversation(req.user, body);
    const reply = await agent.ask(agentPayload(req.user, convId, body));
    const messageId = await persist(convId, body.question, reply, body.patient);
    res.json({ conversationId: convId, messageId, reply });
  } catch (e) {
    next(e);
  }
});

apiRouter.post("/chat/stream", requireUser, async (req, res, next) => {
  let body;
  let convId;
  try {
    body = askSchema.parse(req.body);
    ({ convId } = await prepareConversation(req.user, body));
  } catch (e) {
    return next(e);
  }
  res.status(200).set({
    "Content-Type": "text/event-stream; charset=utf-8",
    "Cache-Control": "no-cache, no-transform",
    Connection: "keep-alive",
    "X-Accel-Buffering": "no",
  });
  res.flushHeaders?.();
  const send = (ev, data) => res.write(`event: ${ev}\ndata: ${JSON.stringify(data)}\n\n`);
  const ctl = new AbortController();
  res.on("close", () => ctl.abort());
  send("meta", { conversationId: convId });
  let final = null;
  try {
    await agent.askStream(
      agentPayload(req.user, convId, body),
      async (ev, data) => {
        if (ev === "final") {
          final = data;
          return; // 先落库再发 final（带 messageId）
        }
        send(ev, data);
      },
      ctl.signal,
    );
    if (final) {
      const messageId = await persist(convId, body.question, final, body.patient);
      send("final", { conversationId: convId, messageId, reply: final });
    } else {
      send("error", { message: "Agent 未返回结果" });
    }
  } catch (e) {
    send("error", { message: e.message || "服务异常" });
  } finally {
    res.end();
  }
});

// ---------------------------------------------------------------- 会话
apiRouter.get("/conversations", requireUser, async (req, res, next) => {
  try {
    const { rows } = await pool.query(
      "SELECT id,title,patient,created_at,updated_at FROM app_conversations WHERE user_key=$1 ORDER BY updated_at DESC LIMIT 100",
      [req.user.key],
    );
    res.json({ items: rows });
  } catch (e) {
    next(e);
  }
});

apiRouter.get("/conversations/:id", requireUser, async (req, res, next) => {
  try {
    const c = await ownConversation(req.params.id, req.user.key);
    if (!c) return res.status(404).json({ error: "会话不存在" });
    const { rows } = await pool.query(
      `SELECT m.id, m.role, m.content, m.payload, m.created_at,
              (SELECT rating FROM app_feedback f WHERE f.message_id=m.id AND f.user_key=$2) AS my_rating
       FROM app_messages m WHERE m.conv_id=$1 ORDER BY m.id`,
      [c.id, req.user.key],
    );
    res.json({ conversation: c, messages: rows });
  } catch (e) {
    next(e);
  }
});

apiRouter.patch("/conversations/:id", requireUser, async (req, res, next) => {
  try {
    const { title } = z.object({ title: z.string().trim().min(1).max(60) }).parse(req.body);
    const r = await pool.query("UPDATE app_conversations SET title=$3 WHERE id=$1 AND user_key=$2 RETURNING id,title", [req.params.id, req.user.key, title]);
    if (!r.rowCount) return res.status(404).json({ error: "会话不存在" });
    res.json(r.rows[0]);
  } catch (e) {
    next(e);
  }
});

apiRouter.delete("/conversations/:id", requireUser, async (req, res, next) => {
  try {
    const r = await pool.query("DELETE FROM app_conversations WHERE id=$1 AND user_key=$2", [req.params.id, req.user.key]);
    if (!r.rowCount) return res.status(404).json({ error: "会话不存在" });
    await agent.resetSession(req.params.id).catch(() => {});
    res.json({ ok: true });
  } catch (e) {
    next(e);
  }
});

// ---------------------------------------------------------------- 反馈
apiRouter.post("/messages/:id/feedback", requireUser, async (req, res, next) => {
  try {
    const body = z
      .object({ rating: z.union([z.literal(1), z.literal(-1)]), reason: z.string().max(40).optional(), comment: z.string().max(500).optional() })
      .parse(req.body);
    const id = Number(req.params.id);
    if (!Number.isInteger(id)) return res.status(400).json({ error: "无效的消息ID" });
    // 只能给自己会话里的消息反馈
    const own = await pool.query(
      "SELECT m.id FROM app_messages m JOIN app_conversations c ON c.id=m.conv_id WHERE m.id=$1 AND c.user_key=$2 AND m.role='assistant'",
      [id, req.user.key],
    );
    if (!own.rowCount) return res.status(404).json({ error: "消息不存在" });
    await pool.query(
      `INSERT INTO app_feedback(message_id,user_key,rating,reason,comment) VALUES ($1,$2,$3,$4,$5)
       ON CONFLICT (message_id,user_key) DO UPDATE SET rating=EXCLUDED.rating, reason=EXCLUDED.reason, comment=EXCLUDED.comment, created_at=now()`,
      [id, req.user.key, body.rating, body.reason || null, body.comment || null],
    );
    res.json({ ok: true });
  } catch (e) {
    next(e);
  }
});

// ---------------------------------------------------------------- 知识浏览（透传到 Agent）
apiRouter.get("/formulas", async (req, res, next) => {
  try {
    const qs = new URLSearchParams();
    for (const k of ["q", "channel"]) if (typeof req.query[k] === "string") qs.set(k, req.query[k].slice(0, 40));
    res.json(await agent.formulas(qs.size ? "?" + qs : ""));
  } catch (e) {
    next(e);
  }
});
apiRouter.get("/formulas/:name", async (req, res, next) => {
  try {
    res.json(await agent.formula(req.params.name));
  } catch (e) {
    next(e);
  }
});
apiRouter.get("/graph/:name", async (req, res, next) => {
  try {
    res.json(await agent.graph(req.params.name));
  } catch (e) {
    next(e);
  }
});

// ---------------------------------------------------------------- 本体浏览（透传到 Agent，rdflib 解析 ontology/*.ttl）
apiRouter.get("/ontology", async (_req, res, next) => {
  try {
    res.json(await agent.ontology());
  } catch (e) {
    next(e);
  }
});
apiRouter.get("/ontology/data", async (_req, res, next) => {
  try {
    res.json(await agent.ontologyData());
  } catch (e) {
    next(e);
  }
});
apiRouter.get("/ontology/cq", async (_req, res, next) => {
  try {
    res.json(await agent.ontologyCq());
  } catch (e) {
    next(e);
  }
});

// ---------------------------------------------------------------- 学习画像 / 隐私
apiRouter.get("/me/learning", requireUser, async (req, res, next) => {
  try {
    res.json(await agent.memory(req.user.key));
  } catch (e) {
    next(e);
  }
});

apiRouter.delete("/me/data", requireUser, async (req, res, next) => {
  try {
    await pool.query("DELETE FROM app_conversations WHERE user_key=$1", [req.user.key]);
    await agent.forget(req.user.key).catch(() => {});
    res.json({ ok: true });
  } catch (e) {
    next(e);
  }
});

// ---------------------------------------------------------------- 健康
apiRouter.get("/health", async (_req, res) => {
  const out = { backend: "ok", db: false, agent: null };
  try {
    await pool.query("SELECT 1");
    out.db = true;
  } catch {}
  try {
    out.agent = await agent.health();
  } catch (e) {
    out.agent = { status: "down", error: e.message };
  }
  res.status(out.db && out.agent?.status !== "down" ? 200 : 503).json(out);
});
