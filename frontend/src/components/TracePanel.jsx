import React from "react";

const ICON = { 加载记忆: "🧠", 输入护栏: "🛡️", 症状抽取: "🔎", 任务拆解: "🗂️", 辨证打分: "⚖️", 图谱扩展: "🕸️", 图谱鉴别: "🕸️",
  安全审查: "⚠️", RAG检索: "📚", 条文溯源: "📜", LLM润色: "✨", 输出护栏: "🛡️" };

/** Agent 执行轨迹：任务拆解 → 工具调用 → 结果，帮助学习者理解系统如何得出结论。 */
export default function TracePanel({ trace }) {
  if (!trace?.length) return <div className="muted">无轨迹</div>;
  const total = trace.reduce((s, t) => s + (t.ms || 0), 0);
  return (
    <div className="trace">
      <ol>
        {trace.map((t, i) => (
          <li key={i} className={t.ok === false ? "fail" : ""}>
            <span className="ico">{ICON[t.step] || "•"}</span>
            <div className="body">
              <div className="row">
                <b>{t.step}</b>
                {t.tool && <code>{t.tool}</code>}
                <span className="ms">{t.ms ? `${t.ms}ms` : ""}</span>
              </div>
              {t.summary && <div className="sum">{t.summary}</div>}
            </div>
          </li>
        ))}
      </ol>
      <div className="muted small">合计工具耗时约 {total}ms</div>
    </div>
  );
}
