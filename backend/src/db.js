import pg from "pg";
import { config } from "./config.js";

export const pool = new pg.Pool({ connectionString: config.databaseUrl, max: 10 });

const quoteIdent = (n) => `"${String(n).replace(/"/g, '""')}"`;

/**
 * 目标数据库不存在时自动创建；已存在则跳过。返回是否新建。
 * 先直连目标库：能连上即存在；仅当报 3D000（库不存在）才连维护库建库。
 * 认证失败/网络不通等其它错误原样抛出，不会被误判为“库不存在”。
 * PG_AUTO_CREATE=false 时不做任何事。
 */
export async function ensureDatabase(url = config.databaseUrl) {
  if (!config.pgAutoCreate) return false;
  const u = new URL(url);
  const target = decodeURIComponent(u.pathname.replace(/^\//, ""));
  const probe = new pg.Client({ connectionString: url, connectionTimeoutMillis: 10000 });
  try {
    await probe.connect();
    return false;
  } catch (e) {
    if (e.code !== "3D000") throw e;
  } finally {
    await probe.end().catch(() => {});
  }

  let admin;
  let lastErr;
  for (const maint of [...new Set([config.pgMaintenanceDb, "postgres", "template1"])]) {
    const m = new URL(url);
    m.pathname = "/" + maint;
    const c = new pg.Client({ connectionString: m.toString(), connectionTimeoutMillis: 10000 });
    try {
      await c.connect();
      admin = c;
      break;
    } catch (e) {
      lastErr = e;
      await c.end().catch(() => {});
    }
  }
  if (!admin) throw new Error(`数据库 ${target} 不存在，且无法连接维护库以自动创建：${lastErr?.message}`);
  try {
    const { rowCount } = await admin.query("SELECT 1 FROM pg_database WHERE datname=$1::text", [target]);
    if (rowCount) return false;
    await admin.query(`CREATE DATABASE ${quoteIdent(target)}`);
    console.log(`[db] 数据库不存在，已自动创建：${target}`);
    return true;
  } catch (e) {
    if (e.code === "42P04") return false; // 并发启动时被别的进程抢先创建
    if (e.code === "42501") throw new Error(`账号没有 CREATEDB 权限，请手动执行：createdb ${target}`);
    throw e;
  } finally {
    await admin.end().catch(() => {});
  }
}

const SCHEMA = `
CREATE TABLE IF NOT EXISTS app_users (
  id            BIGSERIAL PRIMARY KEY,
  username      TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  display_name  TEXT,
  role          TEXT NOT NULL DEFAULT 'student',
  created_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS app_conversations (
  id          TEXT PRIMARY KEY,                -- 与 Agent 的 session_id 一致
  user_key    TEXT NOT NULL,                   -- u:<id> 或 a:<anonymousId>
  title       TEXT NOT NULL DEFAULT '新的咨询',
  patient     JSONB NOT NULL DEFAULT '{}',
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS app_conv_user ON app_conversations (user_key, updated_at DESC);

CREATE TABLE IF NOT EXISTS app_messages (
  id          BIGSERIAL PRIMARY KEY,
  conv_id     TEXT NOT NULL REFERENCES app_conversations(id) ON DELETE CASCADE,
  role        TEXT NOT NULL,                   -- user | assistant
  content     TEXT NOT NULL,
  payload     JSONB NOT NULL DEFAULT '{}',     -- Agent 完整回复（候选、证据、图谱、轨迹…）
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS app_msg_conv ON app_messages (conv_id, id);

CREATE TABLE IF NOT EXISTS app_feedback (
  id          BIGSERIAL PRIMARY KEY,
  message_id  BIGINT NOT NULL REFERENCES app_messages(id) ON DELETE CASCADE,
  user_key    TEXT NOT NULL,
  rating      SMALLINT NOT NULL CHECK (rating IN (-1, 1)),
  reason      TEXT,
  comment     TEXT,
  created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (message_id, user_key)
);
`;

export async function initDb() {
  await ensureDatabase();
  await pool.query(SCHEMA);
}

export async function closeDb() {
  await pool.end();
}
