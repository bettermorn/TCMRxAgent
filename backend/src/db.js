import pg from "pg";
import { config } from "./config.js";

export const pool = new pg.Pool({ connectionString: config.databaseUrl, max: 10 });

let activeUrl = config.databaseUrl;
/** 把连接池切到修正后的地址（如回退了占位角色）。 */
export function setDatabaseUrl(url) {
  if (!url || url === activeUrl) return;
  activeUrl = url;
  pool.options.connectionString = url;   // pg 每次新建 client 时读取 options
}

const quoteIdent = (n) => `"${String(n).replace(/"/g, '""')}"`;

const dbNameOf = (url) => decodeURIComponent(new URL(url).pathname.replace(/^\//, ""));

/** PGUSER 提供的备用角色连接串；与 URL 中角色相同时返回 null。 */
function altUserUrl(url) {
  const user = process.env.PGUSER;
  if (!user) return null;
  const u = new URL(url);
  if (decodeURIComponent(u.username) === user) return null;
  u.username = user;
  u.password = process.env.PGPASSWORD || "";
  return u.toString();
}

/**
 * 目标数据库不存在时自动创建；已存在则跳过。返回是否新建。
 * 先直连目标库：能连上即存在；仅当报 3D000（库不存在）才连维护库建库。
 * 认证失败/网络不通等其它错误原样抛出，不会被误判为“库不存在”。
 * 角色不存在（28000，常因 DATABASE_URL 残留模板占位角色如 tcm）时，用 PGUSER 重试一次。
 * PG_AUTO_CREATE=false 时不做任何事。
 */
export async function ensureDatabase(url = config.databaseUrl) {
  if (!config.pgAutoCreate) return false;

  const probe = async (connStr) => {
    const c = new pg.Client({ connectionString: connStr, connectionTimeoutMillis: 10000 });
    try {
      await c.connect();
      return null;
    } catch (e) {
      return e;
    } finally {
      await c.end().catch(() => {});
    }
  };

  let effective = url;
  let err = await probe(effective);
  if (!err) return setDatabaseUrl(effective), false;

  const roleMissing = err.code === "28000" || /role ".+" does not exist/i.test(err.message);
  if (roleMissing) {
    const alt = altUserUrl(effective);
    if (alt) {
      console.warn("[db] 连接角色不存在，改用 PGUSER 重试；请检查 DATABASE_URL 是否残留占位角色");
      effective = alt;
      err = await probe(effective);
      if (!err) return setDatabaseUrl(effective), false;
    }
  }
  if (err.code !== "3D000") throw err; // 认证失败/网络不通/角色错误：原样报出
  setDatabaseUrl(effective);

  const target = dbNameOf(effective);
  let admin;
  let lastErr;
  for (const maint of [...new Set([config.pgMaintenanceDb, "postgres", "template1"])]) {
    const m = new URL(effective);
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
  if (!admin) {
    const user = decodeURIComponent(new URL(effective).username || "(空)");
    throw new Error(`数据库 ${target} 不存在，且无法以角色 '${user}' 连接维护库以自动创建：${lastErr?.message}`);
  }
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
