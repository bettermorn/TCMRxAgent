import React, { useState } from "react";

const LEVEL = { high: "较高", medium: "中等", low: "较低" };
const TIER_TAG = { caution: ["高风险", "danger"], reference: ["仅文献", "muted"], advanced: ["进阶", "info"] };
const KIND_ICON = { hit: "✓", partial: "≈", conflict: "✗", excl: "⚠", miss: "?" };

/** 单个候选方剂卡片：置信度、症状—方证对应、病机治法、方义、条文依据、鉴别、禁忌。 */
export default function FormulaCard({ c, rank, onAsk, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen);
  const pct = Math.round((c.confidence || 0) * 100);
  const tag = TIER_TAG[c.tier];
  const hits = (c.matched || []).filter((m) => m.kind === "hit" || m.kind === "partial");
  const bad = (c.matched || []).filter((m) => m.kind === "conflict" || m.kind === "excl");

  return (
    <article className={`fcard level-${c.level}`}>
      <header onClick={() => setOpen(!open)} role="button" tabIndex={0} aria-expanded={open}
        onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && setOpen(!open)}>
        <div className="rank">{rank}</div>
        <div className="title">
          <h4>{c.name} {tag && <span className={`tag ${tag[1]}`}>{tag[0]}</span>}</h4>
          <div className="sub">{c.channel} · {c.pattern}</div>
        </div>
        <div className="conf" title="辨证覆盖率（非疗效概率）">
          <div className="bar"><i style={{ width: `${pct}%` }} /></div>
          <span>匹配度{LEVEL[c.level]} {pct}%</span>
        </div>
        <span className="chev">{open ? "▾" : "▸"}</span>
      </header>

      {open && (
        <div className="body">
          {hits.length > 0 && (
            <section>
              <h5>为什么考虑此方 <small>症状—方证对应</small></h5>
              <ul className="match">
                {hits.slice(0, 10).map((m, i) => (
                  <li key={i} className={m.kind}><span className="ic">{KIND_ICON[m.kind]}</span><b>{m.feature}</b><span>{m.note}</span></li>
                ))}
              </ul>
            </section>
          )}

          {c.clauses?.length > 0 && (
            <section>
              <h5>《伤寒论》条文依据</h5>
              {c.clauses.slice(0, 2).map((x) => (
                <blockquote key={x.no}><b>第{x.no}条</b>　{x.text}</blockquote>
              ))}
            </section>
          )}

          <section className="two">
            <div><h5>病机</h5><p>{c.mechanism || "—"}</p></div>
            <div><h5>治法</h5><p>{c.rule || "—"}</p></div>
          </section>

          <section>
            <h5>组成 <small>原文剂量，不作现代换算</small></h5>
            <div className="herbs">
              {(c.composition || []).map((h, i) => (
                <span key={i} className="herb" title={(h.prep || []).join("，")}>
                  {h.herb}<em>{h.dose || ""}</em>
                </span>
              ))}
            </div>
            {c.roles && Object.keys(c.roles).length > 0 && (
              <ul className="roles">
                {Object.entries(c.roles).slice(0, 7).map(([k, v]) => (<li key={k}><b>{k}</b>　{v}</li>))}
              </ul>
            )}
          </section>

          {(bad.length > 0 || c.missing?.length > 0) && (
            <section className="gap">
              {bad.length > 0 && (<><h5>不太吻合之处</h5><ul>{bad.map((m, i) => <li key={i}>{m.note}</li>)}</ul></>)}
              {c.missing?.length > 0 && (<><h5>还需确认</h5><p>{c.missing.join("、")}</p></>)}
            </section>
          )}

          {c.differentials?.length > 0 && (
            <section>
              <h5>易混方剂鉴别</h5>
              {c.differentials.map((d, i) => (<p key={i}><b>{d.title}</b>：{d.detail}</p>))}
            </section>
          )}

          {c.tip && <section className="tip"><b>用方要点：</b>{c.tip}</section>}

          {c.warnings?.length > 0 && (
            <section className="warn">
              <h5>禁忌与注意</h5>
              <ul>{c.warnings.map((w, i) => <li key={i}>{w}</li>)}</ul>
            </section>
          )}

          <footer className="actions">
            <button onClick={() => onAsk(`为什么用${c.name}？`)}>讲讲方义</button>
            <button onClick={() => onAsk(`${c.name}怎么加减？`)}>加减变化</button>
            <button onClick={() => onAsk(`${c.name}有哪些禁忌？`)}>禁忌</button>
            <button onClick={() => onAsk(`${c.name}的条文出处？`)}>出处</button>
          </footer>
        </div>
      )}
    </article>
  );
}
