import React, { useEffect, useState } from "react";
import { api } from "../api.js";
import GraphView from "./GraphView.jsx";

/** 方剂百科：按六经/关键词浏览 112 首方，查看组成、条文、方族来历、鉴别。 */
export default function FormulaBrowser({ onClose, onAsk, initial }) {
  const [q, setQ] = useState("");
  const [channel, setChannel] = useState("");
  const [list, setList] = useState({ items: [], channels: [], loading: true });
  const [sel, setSel] = useState(initial || null);
  const [detail, setDetail] = useState(null);
  const [graph, setGraph] = useState(null);
  const [err, setErr] = useState("");

  useEffect(() => {
    const t = setTimeout(() => {
      const qs = new URLSearchParams();
      if (q) qs.set("q", q);
      if (channel) qs.set("channel", channel);
      api("/formulas" + (qs.size ? "?" + qs : "")).then((d) => setList({ ...d, loading: false })).catch((e) => { setErr(e.message); setList((l) => ({ ...l, loading: false })); });
    }, 200);
    return () => clearTimeout(t);
  }, [q, channel]);

  useEffect(() => {
    if (!sel) return;
    setDetail(null); setGraph(null);
    api("/formulas/" + encodeURIComponent(sel)).then(setDetail).catch((e) => setErr(e.message));
    api("/graph/" + encodeURIComponent(sel)).then(setGraph).catch(() => {});
  }, [sel]);

  return (
    <div className="modal wide" role="dialog" aria-modal="true" aria-label="方剂百科" onClick={onClose}>
      <div className="dialog browser" onClick={(e) => e.stopPropagation()}>
        <header>
          <h3>方剂百科 <span className="muted small">《伤寒论》{list.loading ? "…" : (list.count ?? list.items.length)} 首</span></h3>
          <button className="link" onClick={onClose} aria-label="关闭">✕</button>
        </header>
        <div className="cols">
          <aside>
            <input placeholder="搜索方名 / 药名 / 证候" value={q} onChange={(e) => setQ(e.target.value)} />
            <div className="chips">
              <button className={!channel ? "chip on" : "chip"} onClick={() => setChannel("")}>全部</button>
              {list.channels.map((c) => (<button key={c} className={channel === c ? "chip on" : "chip"} onClick={() => setChannel(c)}>{c.replace("病", "")}</button>))}
            </div>
            <ul className="flist">
              {list.items.map((f) => (
                <li key={f.name} className={sel === f.name ? "on" : ""} onClick={() => setSel(f.name)}>
                  <b>{f.name}</b><span>{f.pattern}</span>
                </li>
              ))}
              {list.loading && <li className="muted">加载中…</li>}
              {!list.loading && list.items.length === 0 && <li className="muted">没有匹配的方剂</li>}
            </ul>
          </aside>
          <main>
            {err && <div className="error">{err}</div>}
            {!sel && <div className="muted">请在左侧选择一首方剂</div>}
            {sel && !detail && <div className="muted">加载中…</div>}
            {detail && (
              <div className="detail">
                <h2>{detail.name} <small>{detail.channel}</small></h2>
                <p><b>方证：</b>{detail.profile.pat}　<b>治法：</b>{detail.profile.rule}</p>
                <p><b>病机：</b>{detail.profile.mech}</p>
                <div className="herbs">{detail.composition.map((h, i) => (<span className="herb" key={i}>{h.herb}<em>{h.dose || ""}</em></span>))}</div>
                {detail.decoction && <p className="small"><b>煎服法：</b>{detail.decoction}</p>}
                {detail.clauses?.slice(0, 3).map((c) => (<blockquote key={c.no}><b>第{c.no}条</b>　{c.text.slice(0, 160)}{c.text.length > 160 ? "…" : ""}</blockquote>))}
                {detail.derivations?.length > 0 && (<><h5>方族来历</h5>{detail.derivations.map((d, i) => (<p key={i} className="small">由 <b>{d.base}</b> 加减：{d.change}（{d.reason}）</p>))}</>)}
                {detail.children?.length > 0 && (<><h5>变方</h5><p className="small">{detail.children.map((d) => d.derived).join("、")}</p></>)}
                {detail.profile.warn?.length > 0 && (<div className="warn"><h5>禁忌与注意</h5><ul>{detail.profile.warn.map((w, i) => <li key={i}>{w}</li>)}</ul></div>)}
                {graph && <GraphView graph={graph} onPickFormula={setSel} />}
                <div className="actions">
                  <button className="primary" onClick={() => { onAsk(`为什么用${detail.name}？`); onClose(); }}>在对话中讲讲这首方</button>
                </div>
              </div>
            )}
          </main>
        </div>
      </div>
    </div>
  );
}
