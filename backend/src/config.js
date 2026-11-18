import path from "node:path";
import { fileURLToPath } from "node:url";
import dotenv from "dotenv";

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, "../..");

// 优先级：进程环境变量 > .env > config.env（dotenv 默认不覆盖已存在的变量）
for (const f of [".env", "config.env"]) dotenv.config({ path: path.join(root, f), quiet: true });

/** 由 DATABASE_URL 或 PG* 变量得到连接串。注意 PGDATABASE 可能是其他项目遗留的库名，这里只认 TCM_PGDATABASE。 */
function resolveDatabaseUrl() {
  if (process.env.DATABASE_URL) return process.env.DATABASE_URL;
  const user = encodeURIComponent(process.env.PGUSER || "postgres");
  const pass = process.env.PGPASSWORD ? ":" + encodeURIComponent(process.env.PGPASSWORD) : "";
  const host = process.env.PGHOST || "localhost";
  const port = process.env.PGPORT || "5432";
  const db = encodeURIComponent(process.env.TCM_PGDATABASE || "tcmrx");
  return `postgresql://${user}${pass}@${host}:${port}/${db}`;
}

export const config = {
  port: Number(process.env.BACKEND_PORT || process.env.PORT || 3001),
  databaseUrl: resolveDatabaseUrl(),
  pgAutoCreate: (process.env.PG_AUTO_CREATE ?? "true") !== "false",
  pgMaintenanceDb: process.env.PG_MAINTENANCE_DB || "postgres",
  agentUrl: (process.env.AGENT_URL || "http://localhost:8000").replace(/\/$/, ""),
  internalKey: process.env.INTERNAL_KEY || "",
  jwtSecret: process.env.JWT_SECRET || "dev-only-change-me",
  jwtExpires: process.env.JWT_EXPIRES || "7d",
  corsOrigins: (process.env.CORS_ORIGINS || "http://localhost:5173").split(",").map((s) => s.trim()),
  agentTimeoutMs: Number(process.env.AGENT_TIMEOUT_MS || 60000),
  rateLimitPerMin: Number(process.env.RATE_LIMIT_PER_MIN || 30),
  allowAnonymous: (process.env.ALLOW_ANONYMOUS ?? "true") !== "false",
  staticDir: process.env.STATIC_DIR || path.resolve(here, "../../frontend/dist"),
  isProd: process.env.NODE_ENV === "production",
};

if (config.isProd && config.jwtSecret === "dev-only-change-me") {
  throw new Error("生产环境必须设置 JWT_SECRET");
}
