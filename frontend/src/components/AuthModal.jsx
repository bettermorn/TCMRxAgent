import React, { useState } from "react";
import { api, session } from "../api.js";

export default function AuthModal({ onClose, onDone }) {
  const [mode, setMode] = useState("login");
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setErr("");
    setBusy(true);
    try {
      const d = await api(`/auth/${mode}`, { method: "POST", body: { username: u, password: p } });
      session.set(d.token, d.user);
      onDone(d.user);
    } catch (ex) {
      setErr(ex.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal" role="dialog" aria-modal="true" aria-label="登录" onClick={onClose}>
      <form className="dialog" onClick={(e) => e.stopPropagation()} onSubmit={submit}>
        <h3>{mode === "login" ? "登录" : "注册"}</h3>
        <p className="muted small">登录后可在多设备同步咨询记录。游客模式的记录只保存在本浏览器标识下。</p>
        <label>用户名<input autoFocus value={u} onChange={(e) => setU(e.target.value)} minLength={3} maxLength={32} required autoComplete="username" /></label>
        <label>密码<input type="password" value={p} onChange={(e) => setP(e.target.value)} minLength={mode === "register" ? 8 : 1} maxLength={72} required
          autoComplete={mode === "login" ? "current-password" : "new-password"} placeholder={mode === "register" ? "至少 8 位" : ""} /></label>
        {err && <div className="error" role="alert">{err}</div>}
        <div className="row">
          <button type="submit" className="primary" disabled={busy}>{busy ? "请稍候…" : mode === "login" ? "登录" : "注册并登录"}</button>
          <button type="button" className="link" onClick={() => { setMode(mode === "login" ? "register" : "login"); setErr(""); }}>
            {mode === "login" ? "没有账号？注册" : "已有账号？登录"}
          </button>
        </div>
      </form>
    </div>
  );
}
