// 知识图谱子图可视化（纯 SVG，无第三方依赖）：以方剂为中心的放射布局，按节点类型分扇区着色。
import React, { useMemo } from "react";

const COLORS = {
  Formula: "#b4533c", Herb: "#4a7c59", Feature: "#c28b2c", Channel: "#5b6c9d",
  Pathogenesis: "#8a5a83", Treatment: "#2f7f86", Family: "#7a7a7a", Clause: "#999",
};
const LABELS = { Formula: "方剂", Herb: "药物", Feature: "症状", Channel: "六经", Pathogenesis: "病机", Treatment: "治法", Family: "方族" };
const REL_CN = {
  COMPOSED_OF: "组成", TREATS: "主治", IN_CHANNEL: "属经", DERIVED_FROM: "加减自", CONTRASTS_WITH: "鉴别",
  IN_FAMILY: "同族", CAUSED_BY: "病机", TREATMENT_RULE: "治法",
};

export function layout(graph, w = 560, h = 380) {
  const nodes = graph?.nodes || [];
  if (!nodes.length) return { nodes: [], edges: [] };
  const cx = w / 2, cy = h / 2;
  const focus = nodes.find((n) => n.focus) || nodes[0];
  const others = nodes.filter((n) => n.id !== focus.id);
  const order = ["Herb", "Feature", "Channel", "Pathogenesis", "Treatment", "Family", "Formula"];
  others.sort((a, b) => order.indexOf(a.type) - order.indexOf(b.type));
  const pos = new Map();
  pos.set(focus.id, { x: cx, y: cy });
  const n = others.length;
  const rings = n > 14 ? 2 : 1;
  others.forEach((node, i) => {
    const ring = rings === 2 ? i % 2 : 0;
    const idxInRing = rings === 2 ? Math.floor(i / 2) : i;
    const count = rings === 2 ? Math.ceil(n / 2) : n;
    const ang = (idxInRing / Math.max(count, 1)) * Math.PI * 2 - Math.PI / 2 + (ring ? Math.PI / count : 0);
    const rx = (ring ? 0.46 : 0.36) * w;
    const ry = (ring ? 0.44 : 0.34) * h;
    pos.set(node.id, { x: cx + Math.cos(ang) * rx, y: cy + Math.sin(ang) * ry });
  });
  return {
    nodes: nodes.map((nd) => ({ ...nd, ...pos.get(nd.id) })),
    edges: (graph.edges || []).filter((e) => pos.has(e.source) && pos.has(e.target)).map((e) => ({ ...e, a: pos.get(e.source), b: pos.get(e.target) })),
  };
}

export default function GraphView({ graph, onPickFormula }) {
  const W = 560, H = 380;
  const g = useMemo(() => layout(graph, W, H), [graph]);
  if (!g.nodes.length) return <div className="muted">暂无图谱数据</div>;
  const types = [...new Set(g.nodes.map((n) => n.type))];
  return (
    <div className="graph">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="方剂知识图谱">
        {g.edges.map((e, i) => (
          <g key={i}>
            <line x1={e.a.x} y1={e.a.y} x2={e.b.x} y2={e.b.y} stroke="#cfc6b8" strokeWidth={Math.min(1 + (e.weight || 1) * 0.4, 3)}
              strokeDasharray={e.rel === "CONTRASTS_WITH" ? "4 3" : undefined} />
            <text x={(e.a.x + e.b.x) / 2} y={(e.a.y + e.b.y) / 2} fontSize="8" fill="#a29a8c" textAnchor="middle">{REL_CN[e.rel] || ""}</text>
          </g>
        ))}
        {g.nodes.map((n) => {
          const focus = n.focus;
          const clickable = n.type === "Formula" && !focus && onPickFormula;
          return (
            <g key={n.id} transform={`translate(${n.x},${n.y})`} style={{ cursor: clickable ? "pointer" : "default" }}
              onClick={clickable ? () => onPickFormula(n.label) : undefined}>
              <circle r={focus ? 22 : 13} fill={COLORS[n.type] || "#888"} opacity={focus ? 1 : 0.88} />
              <text y={focus ? 4 : 3} textAnchor="middle" fontSize={focus ? 11 : 9} fill="#fff" fontWeight="600">
                {truncate(n.label, focus ? 5 : 3)}
              </text>
              <title>{`${LABELS[n.type] || n.type}：${n.label}`}</title>
              {!focus && <text y={26} textAnchor="middle" fontSize="9" fill="#5b5346">{truncate(n.label, 8)}</text>}
            </g>
          );
        })}
      </svg>
      <div className="legend">
        {types.map((t) => (<span key={t}><i style={{ background: COLORS[t] || "#888" }} />{LABELS[t] || t}</span>))}
      </div>
    </div>
  );
}

function truncate(s, n) { s = String(s || ""); return s.length > n ? s.slice(0, n) : s; }
