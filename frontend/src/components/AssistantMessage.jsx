import React, { useState } from "react";
import { api } from "../api.js";
import GraphView from "./GraphView.jsx";
import FormulaCard from "./FormulaCard.jsx";
import Markdown from "../Markdown.jsx";
import TracePanel from "./TracePanel.jsx";

const RISK = {
  L0: { t: "一般学习", c: "ok" }, L1: { t: "含需注意药味", c: "warn" },
  L2: { t: "高风险/特殊人群", c: "danger" }, L3: { t: "已拦截", c: "danger" },
};
const KIND = { clause: "伤寒论原文", formula: "方剂档案", family: "方族/鉴别", modification: "加减/校注", book: "历代古籍", kg: "知识图谱", web: "联网参考" };

function Evidence({ items }) {
  if (!items?.length) return <div className="muted">无检索证据</div>;
  const hasWeb = items.some((e) => e.kind === "web");
  return (<>
    {hasWeb && <div className="muted small" style={{ marginBottom: 6 }}>标记为“联网参考”的内容来自 DeepSeek 联网检索，未经审校，仅供延伸阅读，不参与方证打分。</div>}
    <ul className="evidence">
      {items.map((e, i) => (
        <li key={i}>
          <div className="meta"><span className={`k k-${e.kind}`}>{KIND[e.kind] || e.kind}</span><b>{e.source}</b>{e.title && <span> · {e.title}</span>}
            {e.kind === "web" && /^https?:\/\//.test(e.ref) && <> · <a href={e.ref} target="_blank" rel="noopener noreferrer nofollow">原文链接</a></>}</div>
          <div className="txt">{e.text.replace(/^【[^】]*】/, "")}</div>
        </li>
      ))}
    </ul>
  </>);
}

function Feedback({ messageId, initial }) {
  const [rating, setRating] = useState(initial || 0);
  const [busy, setBusy] = useState(false);
  const send = async (r) => {
    if (busy) return;
    setBusy(true);
    try {
      await api(`/messages/${messageId}/feedback`, { method: "POST", body: { rating: r } });
      setRating(r);
    } catch { /* 忽略 */ } finally { setBusy(false); }
  };
  if (!messageId) return null;
  return (
    <div className="feedback" aria-label="回答反馈">
      <button className={rating === 1 ? "on" : ""} onClick={() => send(1)} title="有帮助">👍</button>
      <button className={rating === -1 ? "on" : ""} onClick={() => send(-1)} title="不准确">👎</button>
    </div>
  );
}

export default function AssistantMessage({ msg, onAsk, onPickFormula, streaming }) {
  const [tab, setTab] = useState("answer");
  const r = msg.reply || {};
  const risk = RISK[r.risk] || RISK.L0;
  const hasCands = r.candidates?.length > 0 && ["recommend", "compare"].includes(r.intent);
  const tabs = [
    ["answer", "回答"],
    ...(r.evidence?.length ? [["evidence", `证据(${r.evidence.length})`]] : []),
    ...(r.graph?.nodes?.length ? [["graph", "知识图谱"]] : []),
    ...(r.trace?.length ? [["trace", "Agent 轨迹"]] : []),
  ];

  return (
    <div className={`msg assistant ${r.blocked ? "blocked" : ""}`}>
      <div className="avatar">🌿</div>
      <div className="bubble">
        {!streaming && (
          <div className="badges">
            <span className={`badge ${risk.c}`}>{risk.t}</span>
            {r.llm_used && <span className="badge info">LLM润色</span>}
            {r.need_more_info && <span className="badge warn">信息不足</span>}
          </div>
        )}

        {tabs.length > 1 && !streaming && (
          <nav className="tabs">
            {tabs.map(([k, t]) => (<button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{t}</button>))}
          </nav>
        )}

        {tab === "answer" && (
          <>
            {hasCands && !streaming && (
              <div className="cands">
                {r.candidates.slice(0, 3).map((c, i) => (<FormulaCard key={c.name} c={c} rank={i + 1} onAsk={onAsk} defaultOpen={i === 0 && r.candidates.length > 0} />))}
                <div className="muted small">匹配度＝症状与方证的覆盖程度，仅用于教学排序，不代表疗效或诊断。</div>
              </div>
            )}
            {(!hasCands || streaming) && <Markdown text={msg.content} />}
            {hasCands && !streaming && r.follow_up_questions?.length > 0 && (
              <div className="followup">
                <h5>为了进一步确认，请告诉我：</h5>
                <ol>{r.follow_up_questions.map((q, i) => <li key={i}>{q}</li>)}</ol>
              </div>
            )}
            {hasCands && !streaming && (
              <details className="rawtext"><summary>查看完整文字版回答</summary><Markdown text={msg.content} /></details>
            )}
          </>
        )}
        {tab === "evidence" && <Evidence items={r.evidence} />}
        {tab === "graph" && (<><GraphView graph={r.graph} onPickFormula={onPickFormula} /><div className="muted small">点击其他方剂节点可继续探索。实线=组成/主治/属经，虚线=鉴别关系。</div></>)}
        {tab === "trace" && <TracePanel trace={r.trace} />}

        {!streaming && r.suggestions?.length > 0 && tab === "answer" && (
          <div className="suggest">
            {r.suggestions.slice(0, 4).map((s) => (<button key={s} onClick={() => onAsk(s)}>{s}</button>))}
          </div>
        )}
        {!streaming && (
          <div className="foot">
            <Feedback messageId={msg.id} initial={msg.my_rating} />
            {r.disclaimer && <div className="disclaimer">{r.disclaimer}</div>}
          </div>
        )}
      </div>
    </div>
  );
}
