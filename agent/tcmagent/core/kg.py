"""知识图谱查询（基于 PostgreSQL 的 kg_nodes / kg_edges）。

提供：
  - formula_subgraph(name)   方剂 → 组成/主治/六经/条文/衍生/鉴别 的子图（供前端可视化）
  - derivations(name)        方族推导：由哪个基础方加减而来，变化的药与原因
  - contrasts(a, b)          两方鉴别
  - multi_hop_candidates(features)  通过 症状→方剂 反向边做多跳扩展（同族/鉴别方）
"""
from __future__ import annotations

from typing import Any, Iterable

from .. import db


def _node_id(type_: str, name: str) -> int | None:
    r = db.fetchone("SELECT id FROM kg_nodes WHERE type=%s AND name=%s", (type_, name))
    return r["id"] if r else None


def derivations(formula: str) -> list[dict[str, Any]]:
    nid = _node_id("Formula", formula)
    if not nid:
        return []
    rows = db.fetchall(
        "SELECT n.name AS base, e.props FROM kg_edges e JOIN kg_nodes n ON n.id=e.dst "
        "WHERE e.src=%s AND e.rel='DERIVED_FROM'", (nid,))
    out = []
    for r in rows:
        p = r["props"] or {}
        out.append({"base": r["base"], "change": p.get("change", ""), "reason": p.get("reason", ""), "symptoms": p.get("symptoms", "")})
    return out


def derived_children(formula: str) -> list[dict[str, Any]]:
    nid = _node_id("Formula", formula)
    if not nid:
        return []
    rows = db.fetchall(
        "SELECT n.name AS derived, e.props FROM kg_edges e JOIN kg_nodes n ON n.id=e.src "
        "WHERE e.dst=%s AND e.rel='DERIVED_FROM'", (nid,))
    return [{"derived": r["derived"], **(r["props"] or {})} for r in rows]


def contrasts(formula: str) -> list[dict[str, Any]]:
    nid = _node_id("Formula", formula)
    if not nid:
        return []
    rows = db.fetchall(
        "SELECT n.name AS other, e.props FROM kg_edges e JOIN kg_nodes n ON n.id=e.dst "
        "WHERE e.src=%s AND e.rel='CONTRASTS_WITH'", (nid,))
    seen, out = set(), []
    for r in rows:
        p = r["props"] or {}
        key = (r["other"], p.get("title"))
        if key in seen:
            continue
        seen.add(key)
        out.append({"other": r["other"], "title": p.get("title", ""), "key": p.get("key", ""), "detail": p.get("detail", "")})
    return out


def contrast_between(a: str, b: str) -> list[dict[str, Any]]:
    ia, ib = _node_id("Formula", a), _node_id("Formula", b)
    if not ia or not ib:
        return []
    rows = db.fetchall("SELECT props FROM kg_edges WHERE src=%s AND dst=%s AND rel='CONTRASTS_WITH'", (ia, ib))
    return [r["props"] for r in rows]


def modifications(formula: str) -> list[dict[str, Any]]:
    nid = _node_id("Formula", formula)
    if not nid:
        return []
    rows = db.fetchall("SELECT props FROM kg_edges WHERE src=%s AND rel='HAS_MODIFICATION'", (nid,))
    return [r["props"] for r in rows]


def family_siblings(formula: str, limit: int = 8) -> list[str]:
    nid = _node_id("Formula", formula)
    if not nid:
        return []
    rows = db.fetchall(
        "SELECT DISTINCT n2.name FROM kg_edges e1 "
        "JOIN kg_edges e2 ON e2.dst=e1.dst AND e2.rel IN ('IN_FAMILY','BASE_OF_FAMILY') "
        "JOIN kg_nodes n2 ON n2.id=e2.src "
        "WHERE e1.src=%s AND e1.rel IN ('IN_FAMILY','BASE_OF_FAMILY') AND n2.id<>%s LIMIT %s", (nid, nid, limit))
    return [r["name"] for r in rows]


def feature_formulas(features: Iterable[str], limit: int = 20) -> list[dict[str, Any]]:
    """多个特征 → 反向找方剂（按 TREATS 权重累加），作为图谱侧的候选来源。"""
    feats = list(features)
    if not feats:
        return []
    rows = db.fetchall(
        "SELECT f.name AS formula, sum(e.weight) AS w, count(*) AS n, array_agg(ft.name) AS feats "
        "FROM kg_edges e JOIN kg_nodes f ON f.id=e.src AND f.type='Formula' "
        "JOIN kg_nodes ft ON ft.id=e.dst AND ft.type='Feature' "
        "WHERE e.rel='TREATS' AND ft.name = ANY(%s) GROUP BY f.name ORDER BY w DESC LIMIT %s", (feats, limit))
    return rows


def formula_subgraph(formula: str, max_nodes: int = 40) -> dict[str, Any]:
    nid = _node_id("Formula", formula)
    if not nid:
        return {"nodes": [], "edges": []}
    rows = db.fetchall(
        "SELECT e.rel, e.weight, e.props, s.id AS sid, s.type AS stype, s.name AS sname, d.id AS did, d.type AS dtype, d.name AS dname "
        "FROM kg_edges e JOIN kg_nodes s ON s.id=e.src JOIN kg_nodes d ON d.id=e.dst "
        "WHERE (e.src=%s OR e.dst=%s) AND e.rel IN ('COMPOSED_OF','TREATS','IN_CHANNEL','DERIVED_FROM','CONTRASTS_WITH','IN_FAMILY','CAUSED_BY','TREATMENT_RULE','CONTRAINDICATED_FOR')",
        (nid, nid))
    nodes: dict[int, dict[str, Any]] = {nid: {"id": nid, "type": "Formula", "label": formula, "focus": True}}
    edges: list[dict[str, Any]] = []
    # 控制规模：特征只取权重高的
    rows.sort(key=lambda r: -float(r["weight"] or 0))
    feat_count = 0
    for r in rows:
        other_type = r["dtype"] if r["sid"] == nid else r["stype"]
        if other_type == "Feature" and r["rel"] == "TREATS":
            feat_count += 1
            if feat_count > 8:
                continue
        if other_type == "Feature" and r["rel"] == "CONTRAINDICATED_FOR":
            continue
        for i, t, n in ((r["sid"], r["stype"], r["sname"]), (r["did"], r["dtype"], r["dname"])):
            if i not in nodes and len(nodes) < max_nodes:
                nodes[i] = {"id": i, "type": t, "label": n}
        if r["sid"] in nodes and r["did"] in nodes:
            edges.append({"source": r["sid"], "target": r["did"], "rel": r["rel"], "weight": float(r["weight"] or 1)})
    return {"nodes": list(nodes.values()), "edges": edges}
