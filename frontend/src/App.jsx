import React, { useCallback, useEffect, useRef, useState } from "react";
import { api, chatStream, session } from "./api.js";
import AssistantMessage from "./components/AssistantMessage.jsx";
import AuthModal from "./components/AuthModal.jsx";
import FormulaBrowser from "./components/FormulaBrowser.jsx";
import OntologyBrowser from "./components/OntologyBrowser.jsx";
import PatientForm, { emptyPatient, toPayload } from "./components/PatientForm.jsx";

const EXAMPLES = [
  "发热恶寒，无汗而喘，头痛身痛，脉浮紧",
  "发热汗出恶风，鼻塞，脉浮缓",
  "往来寒热，胸胁苦满，口苦，不想吃饭，心烦想吐，脉弦",
  "手脚冰凉，下利清谷，精神萎靡总想睡觉，脉沉微",
  "桂枝汤和麻黄汤有什么区别？",
];

export default function App() {
  const [user, setUser] = useState(session.user);
  const [convs, setConvs] = useState([]);
  const [convId, setConvId] = useState(null);
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState("");
  const [patient, setPatient] = useState(emptyPatient);
  const [busy, setBusy] = useState(false);
  const [live, setLive] = useState(null);           // 流式中的临时消息 {text, trace}
  const [error, setError] = useState("");
  const [showAuth, setShowAuth] = useState(false);
  const [browser, setBrowser] = useState(null);     // null | {initial}
  const [ontoOpen, setOntoOpen] = useState(false);  // 本体浏览
  const [health, setHealth] = useState(null);
  const [sideOpen, setSideOpen] = useState(false);
  const bottom = useRef(null);
  const abortRef = useRef(null);

  const refreshConvs = useCallback(() => api("/conversations").then((d) => setConvs(d.items)).catch(() => {}), []);
  useEffect(() => { refreshConvs(); }, [refreshConvs, user]);
  useEffect(() => { api("/health").then(setHealth).catch(() => setHealth({ agent: { status: "down" } })); }, []);
  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [messages, live]);

  const openConv = async (id) => {
    setError(""); setSideOpen(false);
    try {
      const d = await api(`/conversations/${id}`);
      setConvId(id);
      setMessages(d.messages.map((m) => ({ id: m.id, role: m.role, content: m.content, reply: m.payload, my_rating: m.my_rating })));
      const p = d.conversation.patient || {};
      setPatient({ ...emptyPatient, ...p, age: p.age ?? "", conditions: p.conditions || [] });
    } catch (e) { setError(e.message); }
  };

  const newChat = () => { setConvId(null); setMessages([]); setLive(null); setError(""); setSideOpen(false); };

  const send = useCallback(async (text) => {
    const q = (text ?? input).trim();
    if (!q || busy) return;
    setInput(""); setError(""); setBusy(true);
    setMessages((m) => [...m, { role: "user", content: q }]);
    setLive({ text: "", trace: [] });
    const ctl = new AbortController();
    abortRef.current = ctl;
    let gotFinal = false;
    try {
      await chatStream({ question: q, conversationId: convId || undefined, patient: toPayload(patient) }, (ev, data) => {
        if (ev === "meta") setConvId(data.conversationId);
        else if (ev === "trace") setLive((l) => ({ ...l, trace: [...(l?.trace || []), data] }));
        else if (ev === "delta") setLive((l) => ({ ...l, text: (l?.text || "") + data.text }));
        else if (ev === "final") {
          gotFinal = true;
          setConvId(data.conversationId);
          setMessages((m) => [...m, { id: data.messageId, role: "assistant", content: data.reply.answer, reply: data.reply }]);
          setLive(null);
        } else if (ev === "error") setError(data.message || "服务异常");
      }, ctl.signal);
      if (!gotFinal && !ctl.signal.aborted) setError((e) => e || "未收到完整回答，请重试");
      refreshConvs();
    } catch (e) {
      if (e.name !== "AbortError") setError(e.message || "请求失败");
    } finally {
      setLive(null); setBusy(false); abortRef.current = null;
    }
  }, [input, busy, convId, patient, refreshConvs]);

  const stop = () => abortRef.current?.abort();

  const delConv = async (id, e) => {
    e.stopPropagation();
    if (!confirm("删除这个咨询记录？")) return;
    await api(`/conversations/${id}`, { method: "DELETE" }).catch(() => {});
    if (id === convId) newChat();
    refreshConvs();
  };

  const logout = () => { session.clear(); setUser(null); newChat(); };
  const wipe = async () => {
    if (!confirm("将删除你的全部咨询记录与学习画像，且无法恢复。继续？")) return;
    await api("/me/data", { method: "DELETE" }).catch((e) => setError(e.message));
    newChat(); refreshConvs();
  };

  const agentDown = health && (health.agent?.status === "down" || !health.db);

  return (
    <div className="app">
      <aside className={`side ${sideOpen ? "open" : ""}`}>
        <div className="brand"><span className="logo">🌿</span><div><b>伤寒方证助手</b><small>DeepSeek · 学习辅助</small></div></div>
        <button className="primary block" onClick={newChat}>＋ 新咨询</button>
        <button className="block" onClick={() => setBrowser({})}>📖 方剂百科</button>
        <button className="block" onClick={() => setOntoOpen(true)}>🧩 本体浏览</button>
        <div className="convs">
          <h6>历史咨询</h6>
          {convs.length === 0 && <div className="muted small pad">还没有记录</div>}
          {convs.map((c) => (
            <div key={c.id} className={`conv ${c.id === convId ? "on" : ""}`} onClick={() => openConv(c.id)} role="button" tabIndex={0}
              onKeyDown={(e) => e.key === "Enter" && openConv(c.id)}>
              <span>{c.title}</span><button className="x" aria-label="删除" onClick={(e) => delConv(c.id, e)}>✕</button>
            </div>
          ))}
        </div>
        <div className="userbox">
          {user ? (<><span>👤 {user.displayName || user.username}</span><button className="link" onClick={logout}>退出</button></>)
            : (<><span className="muted small">游客模式</span><button className="link" onClick={() => setShowAuth(true)}>登录/注册</button></>)}
          <button className="link danger" onClick={wipe} title="删除全部数据">清除我的数据</button>
        </div>
      </aside>

      <main className="main">
        <header className="topbar">
          <button className="menu" onClick={() => setSideOpen(!sideOpen)} aria-label="菜单">☰</button>
          <h1>中医处方学习助手 <small>说明“为什么这样开方”</small></h1>
          <span className={`dot ${agentDown ? "bad" : health ? "good" : ""}`} title={agentDown ? "后端服务不可用" : "服务正常"} />
        </header>

        <div className="banner" role="note">
          ⚠️ 仅供中医初学者学习《伤寒论》方证，<b>不构成诊疗建议</b>，不能替代执业医师；请勿据此自行抓药服药。急危重症请立即就医（120）。
        </div>
        {agentDown && <div className="error">后端或 Agent 服务暂不可用，请稍后重试。</div>}

        <div className="chat" aria-live="polite">
          {messages.length === 0 && !live && (
            <div className="welcome">
              <h2>描述症状，我来讲清“为什么是这个方”</h2>
              <p className="muted">输入症状、舌脉与患者情况；我会给出《伤寒论》方证对应、条文依据、病机方义、易混鉴别与禁忌。你也可以直接追问某首方。</p>
              <div className="examples">{EXAMPLES.map((e) => (<button key={e} onClick={() => send(e)}>{e}</button>))}</div>
            </div>
          )}
          {messages.map((m, i) => m.role === "user" ? (
            <div key={i} className="msg user"><div className="bubble">{m.content}</div></div>
          ) : (
            <AssistantMessage key={m.id ?? i} msg={m} onAsk={send} onPickFormula={(n) => setBrowser({ initial: n })} />
          ))}
          {live && (
            <div className="msg assistant">
              <div className="avatar">🌿</div>
              <div className="bubble">
                <div className="typing">
                  {live.trace.length > 0 && <div className="livetrace">{live.trace.map((t, i) => (<span key={i}>{t.step}{i < live.trace.length - 1 ? " → " : ""}</span>))}</div>}
                  {live.text ? <div className="md"><p>{live.text}</p></div> : <span className="dots">思考中<i>.</i><i>.</i><i>.</i></span>}
                </div>
              </div>
            </div>
          )}
          {error && <div className="error" role="alert">{error}</div>}
          <div ref={bottom} />
        </div>

        <div className="composer">
          <PatientForm value={patient} onChange={setPatient} compact />
          <form onSubmit={(e) => { e.preventDefault(); send(); }}>
            <textarea value={input} rows={2} maxLength={2000} placeholder="例如：发热恶寒，无汗而喘，头痛身痛，脉浮紧（Enter 发送，Shift+Enter 换行）"
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
            {busy ? <button type="button" className="stop" onClick={stop}>停止</button> : <button type="submit" className="primary" disabled={!input.trim()}>发送</button>}
          </form>
        </div>
      </main>

      {showAuth && <AuthModal onClose={() => setShowAuth(false)} onDone={(u) => { setUser(u); setShowAuth(false); newChat(); }} />}
      {browser && <FormulaBrowser initial={browser.initial} onClose={() => setBrowser(null)} onAsk={send} />}
      {ontoOpen && <OntologyBrowser onClose={() => setOntoOpen(false)} onAsk={send} />}
    </div>
  );
}
