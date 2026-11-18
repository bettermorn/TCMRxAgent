import bcrypt from "bcryptjs";
import jwt from "jsonwebtoken";
import { z } from "zod";
import { Router } from "express";
import { config } from "./config.js";
import { pool } from "./db.js";

export function signToken(user) {
  return jwt.sign({ sub: String(user.id), name: user.username, role: user.role }, config.jwtSecret, {
    expiresIn: config.jwtExpires,
  });
}

/** 解析身份：Bearer JWT → 注册用户；否则（允许匿名时）用 X-Anonymous-Id → 匿名用户。 */
export function identify(req, _res, next) {
  const h = req.headers.authorization || "";
  if (h.startsWith("Bearer ")) {
    try {
      const p = jwt.verify(h.slice(7), config.jwtSecret);
      req.user = { id: p.sub, name: p.name, role: p.role, key: `u:${p.sub}`, anonymous: false };
      return next();
    } catch {
      return next(Object.assign(new Error("登录已过期，请重新登录"), { status: 401 }));
    }
  }
  const anon = String(req.headers["x-anonymous-id"] || "").trim();
  if (config.allowAnonymous && /^[A-Za-z0-9_-]{8,64}$/.test(anon)) {
    req.user = { id: anon, name: "游客", role: "guest", key: `a:${anon}`, anonymous: true };
  }
  next();
}

export function requireUser(req, _res, next) {
  if (!req.user) return next(Object.assign(new Error("需要登录或提供匿名标识"), { status: 401 }));
  next();
}

export function requireAuth(req, _res, next) {
  if (!req.user || req.user.anonymous) return next(Object.assign(new Error("需要登录"), { status: 401 }));
  next();
}

const credSchema = z.object({
  username: z.string().trim().min(3).max(32).regex(/^[A-Za-z0-9_\u4e00-\u9fa5]+$/, "用户名只能包含字母、数字、下划线或汉字"),
  password: z.string().min(8, "密码至少 8 位").max(72),
  displayName: z.string().trim().max(32).optional(),
});

export const authRouter = Router();

authRouter.post("/register", async (req, res, next) => {
  try {
    const body = credSchema.parse(req.body);
    const hash = await bcrypt.hash(body.password, 10);
    const { rows } = await pool.query(
      "INSERT INTO app_users(username,password_hash,display_name) VALUES ($1,$2,$3) ON CONFLICT (username) DO NOTHING RETURNING id, username, role, display_name",
      [body.username, hash, body.displayName || body.username],
    );
    if (!rows.length) return res.status(409).json({ error: "用户名已被占用" });
    const u = rows[0];
    res.status(201).json({ token: signToken(u), user: { id: u.id, username: u.username, displayName: u.display_name, role: u.role } });
  } catch (e) {
    next(e);
  }
});

authRouter.post("/login", async (req, res, next) => {
  try {
    const body = z.object({ username: z.string().trim().min(1).max(64), password: z.string().min(1).max(72) }).parse(req.body);
    const { rows } = await pool.query("SELECT * FROM app_users WHERE username=$1", [body.username]);
    const u = rows[0];
    // 无论用户是否存在都执行一次 bcrypt 比较，避免通过耗时枚举用户名
    const ok = await bcrypt.compare(body.password, u?.password_hash || "$2a$10$invalidinvalidinvalidinvalidinvalidinvalidinvalidinvalidi");
    if (!u || !ok) return res.status(401).json({ error: "用户名或密码错误" });
    res.json({ token: signToken(u), user: { id: u.id, username: u.username, displayName: u.display_name, role: u.role } });
  } catch (e) {
    next(e);
  }
});

authRouter.get("/me", requireUser, (req, res) => {
  res.json({ user: req.user });
});
