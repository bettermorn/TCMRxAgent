import fs from "node:fs";
import path from "node:path";
import cors from "cors";
import express from "express";
import helmet from "helmet";
import rateLimit from "express-rate-limit";
import { ZodError } from "zod";
import { authRouter, identify } from "./auth.js";
import { config } from "./config.js";
import { apiRouter } from "./routes.js";

export function createApp() {
  const app = express();
  app.disable("x-powered-by");
  app.set("trust proxy", 1);
  app.use(helmet({ contentSecurityPolicy: false }));
  app.use(cors({ origin: config.corsOrigins, credentials: false, allowedHeaders: ["content-type", "authorization", "x-anonymous-id"] }));
  app.use(express.json({ limit: "64kb" }));
  app.use(identify);

  // 问答接口限流（成本与滥用保护）；以用户为键，否则按 IP
  const chatLimiter = rateLimit({
    windowMs: 60_000,
    limit: config.rateLimitPerMin,
    standardHeaders: true,
    legacyHeaders: false,
    keyGenerator: (req) => req.user?.key || req.ip,
    message: { error: "请求过于频繁，请稍后再试" },
  });
  const authLimiter = rateLimit({ windowMs: 60_000, limit: 20, standardHeaders: true, legacyHeaders: false, message: { error: "尝试次数过多，请稍后再试" } });

  app.use("/api/chat", chatLimiter);
  app.use("/api/auth", authLimiter, authRouter);
  app.use("/api", apiRouter);

  // 前端静态文件（生产构建后由 Node 托管；开发时由 Vite 提供）
  if (fs.existsSync(config.staticDir)) {
    app.use(express.static(config.staticDir));
    app.get(/^\/(?!api\/).*/, (_req, res) => res.sendFile(path.join(config.staticDir, "index.html")));
  }

  app.use("/api", (_req, res) => res.status(404).json({ error: "接口不存在" }));

  // eslint-disable-next-line no-unused-vars
  app.use((err, _req, res, _next) => {
    if (err instanceof ZodError) {
      return res.status(400).json({ error: err.issues[0]?.message || "参数错误", issues: err.issues.map((i) => ({ path: i.path.join("."), message: i.message })) });
    }
    if (err?.type === "entity.parse.failed") return res.status(400).json({ error: "请求体不是合法的 JSON" });
    if (err?.type === "entity.too.large") return res.status(413).json({ error: "请求体过大" });
    const status = err.status || 500;
    if (status >= 500) console.error("[error]", err);
    res.status(status).json({ error: status >= 500 && config.isProd ? "服务内部错误" : err.message || "服务内部错误" });
  });
  return app;
}
