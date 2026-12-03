import React, { useEffect, useMemo, useState } from "react";
import { api } from "../api.js";

/** 本体浏览：概念层（类 / 属性）、示例数据（方剂·条文·药物·症状）、CQ 回归结果。
 *  数据来自 Python Agent 端点（rdflib 解析 ontology/*.ttl），经后台透传。 */

const TABS = [
  { id: "schema", label: "概念层" },
  { id: "data", label: "示例数据" },
  { id: "cq", label: "CQ 验收" },
];
const DATA_TABS = [
  { id: "formulas", label: "方剂" },
  { id: "clauses", label: "条文" },
  { id: "terms", label: "药物 · 症状" },
];

function OntItem({ name, label, comment, extra }) {
  return (
    <div className="ont-item">
      <code>{name}</code>
      <b>{label}</b>
      {extra && <span className="muted small">{extra}</span>}
      {comment && <small>{comment}</small>}
    </div>
  );
}

export default function OntologyBrowser({ onClose, onAsk }) {
  const [tab, setTab] = useState("schema");
  const [dataTab, setDataTab] = useState("formulas");
  const [schema, setSchema] = useState(null);
  const [data, setData] = useState(null);
  const [cq, setCq] = useState(null);
  const [err, setErr] = useState("");
  const [sel, setSel] = useState(null);

  useEffect(() => {
    Promise.allSettled([api("/ontology"), api("/ontology/data"), api("/ontology/cq")]).then(([a, b, c]) => {
      if (a.status === "fulfilled") setSchema(a.value); else setErr(a.reason?.message || "加载失败");
      if (b.status === "fulfilled") setData(b.value);
      if (c.status === "fulfilled") setCq(c.value);
    });
  }, []);

  const formulas = data?.formulas || [];
  const current = useMemo(() => formulas.find((f) => f.name === sel) || formulas[0], [formulas, sel]);

  return (
    <div className="modal wide" role="dialog" aria-modal="true" aria-label="本体浏览" onClick={onClose}>
      <div className="dialog browser" onClick={(e) => e.stopPropagation()}>
        <header>
          <h3>
            🧩 本体浏览{" "}
            <span className="muted small">
              {schema ? `v${schema.version} · 类 ${schema.counts.classes} · 对象属性 ${schema.counts.object_props} · 数据属性 ${schema.counts.data_props} · 示例方剂 ${schema.counts.formulas} 首` : "加载中…"}
            </span>
          </h3>
          <button className="link" onClick={onClose} aria-label="关闭">✕</button>
        </header>

        <div className="tabs">
          {TABS.map((t) => (<button key={t.id} className={tab === t.id ? "on" : ""} onClick={() => setTab(t.id)}>{t.label}</button>))}
        </div>

        {err && <div className="error">{err}</div>}
        {!schema && !err && <div className="muted">加载中…</div>}

        {schema && tab === "schema" && (
          <div className="ont-scroll">
            <div className="ont-sec">
              <h5>类（{schema.classes.length}）</h5>
              {schema.classes.map((c) => <OntItem key={c.name} {...c} />)}
            </div>
            <div className="ont-sec">
              <h5>对象属性（{schema.object_properties.length}）</h5>
              {schema.object_properties.map((p) => (
                <OntItem key={p.name} name={p.name} label={p.label} comment={p.comment}
                  extra={p.domain && p.range ? `${p.domain} → ${p.range}` : undefined} />
              ))}
            </div>
            <div className="ont-sec">
              <h5>数据属性（{schema.data_properties.length}）</h5>
              {schema.data_properties.map((p) => (
                <OntItem key={p.name} name={p.name} label={p.label} comment={p.comment}
                  extra={p.domain ? `domain ${p.domain}` : undefined} />
              ))}
            </div>
          </div>
        )}

        {data && tab === "data" && (
          <div className="browser">
            <div className="tabs">
              {DATA_TABS.map((t) => (<button key={t.id} className={dataTab === t.id ? "on" : ""} onClick={() => setDataTab(t.id)}>{t.label}</button>))}
            </div>
            {dataTab === "formulas" && (
              <div className="cols">
                <aside>
                  <ul className="flist">
                    {formulas.map((f) => (
                      <li key={f.name} className={current?.name === f.name ? "on" : ""} onClick={() => setSel(f.name)}>
                        <b>{f.name}</b><span>第{f.clauses.join("、")}条 · {f.treats.slice(0, 3).join("、")}</span>
                      </li>
                    ))}
                  </ul>
                </aside>
                <main>
                  {current && (
                    <div className="detail">
                      <h2>{current.name} <small>{current.clauses.length ? `第 ${current.clauses.join("、")} 条` : ""}</small></h2>
                      {current.ingredients.length > 0 && (
                        <><h5>组成（原文剂量）</h5>
                        <div className="herbs">
                          {current.ingredients.map((h, i) => (<span className="herb" key={i}>{h.herb}<em>{h.dose || ""}</em></span>))}
                        </div></>
                      )}
                      {current.treats.length > 0 && (<><h5>主治</h5><div className="chips">{current.treats.map((t) => <span className="chip" key={t}>{t}</span>)}</div></>)}
                      {current.modifies && (
                        <h5 className="ont-mod">加减：由 <b>{current.modifies}</b>
                          {current.adds.length > 0 && <>　加 {current.adds.join("、")}</>}
                          {current.removes.length > 0 && <>　去 {current.removes.join("、")}</>}
                        </h5>
                      )}
                      {current.contrasts.length > 0 && (<><h5>鉴别</h5><p className="small">与 {current.contrasts.join("、")} 靠主治症状区分（有汗 / 无汗），不靠名字相似度。</p></>)}
                      {current.contra.length > 0 && (
                        <div className="warn"><h5>禁忌</h5><p className="small">出现「{current.contra.join("；")}」时不可更用此方（条文 63 / 162）。</p></div>
                      )}
                      {current.ingredients.length > 0 && current.ingredients[0].clause && (
                        <p className="small muted">组成与剂量抄自第 {current.ingredients[0].clause} 条原文，未做现代克数换算。</p>
                      )}
                      {current.name === "桂枝加葛根汤" && (
                        <p className="small muted">本条药物表含麻黄，与林亿按语（认为不当有麻黄）不一致：两版并列、不裁决，见"条文"页。</p>
                      )}
                      {current.ingredients.length === 0 && current.modifies && (
                        <p className="small muted">本期示例数据未展开其组成行，用「加减」关系表达（由{current.modifies}{current.removes.length ? `去${current.removes.join("、")}` : ""}{current.adds.length ? `加${current.adds.join("、")}` : ""}）。</p>
                      )}
                      {current.name === "桂枝汤" && onAsk && (
                        <div className="actions"><button className="primary" onClick={() => { onAsk("桂枝汤和麻黄汤有什么区别？"); onClose(); }}>在对话中问这两方的区别</button></div>
                      )}
                    </div>
                  )}
                </main>
              </div>
            )}
            {dataTab === "clauses" && (
              <div className="ont-scroll">
                {data.clauses.map((c) => (
                  <div className="ont-clause" key={c.no}>
                    <b>第 {c.no} 条</b>　{c.text}
                    {c.annotation && <div className="small muted ont-ann">林亿按语（与原文并列，不裁决）：{c.annotation}</div>}
                    {c.mentions.length > 0 && <div className="chips" style={{ marginTop: 4 }}>{c.mentions.map((m) => <span className="chip" key={m}>{m}</span>)}</div>}
                  </div>
                ))}
              </div>
            )}
            {dataTab === "terms" && (
              <div className="ont-sec">
                <h5>药物（{data.herbs.length}）</h5>
                <div className="chips">{data.herbs.map((h) => <span className="herb" key={h}>{h}</span>)}</div>
                <h5>症状 / 证候要点（{data.features.length}）</h5>
                <div className="chips">{data.features.map((f) => <span className="chip" key={f}>{f}</span>)}</div>
                <p className="small muted">原文"啬啬恶寒 / 淅淅恶风"按 CQ 验收口径合并为"恶风寒"；"杏仁"为标准名（条文 63 写法），条文 162 作"杏子"。</p>
              </div>
            )}
          </div>
        )}

        {cq && tab === "cq" && (
          <div className="ont-scroll">
            <div className={`badge ${cq.all_ok ? "ok" : "danger"}`} style={{ marginBottom: 8 }}>
              {cq.all_ok ? "8 条 CQ 全部达标" : "存在未达标项"}
            </div>
            {cq.items.map((c) => (
              <div className="ont-cq" key={c.id}>
                <b>{c.id}</b>　{c.title}
                <span className={`badge ${c.ok ? "ok" : "danger"}`}>{c.ok ? "✓" : "✗"} 命中 {c.hit} / 期望 {c.expected}</span>
                {c.error && <div className="ont-ann small">{c.error}</div>}
                {!c.error && c.rows.length > 0 && (
                  <div className="rows">{c.rows.slice(0, 4).map((r, i) => (<div key={i}>{r.join("　·　")}</div>))}{c.rows.length > 4 && <div>… 共 {c.rows.length} 行</div>}</div>
                )}
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
