"""本体加载与查询（rdflib，只读）。

加载仓库根目录 `ontology/` 下的 ontology.ttl / data.ttl / queries.rq，
为 API 提供三块内容：
  summary()      概念层：类、对象属性、数据属性（中文 label / comment / domain / range）
  data()         示例数据：方剂（组成·剂量·主治·加减·鉴别·禁忌）、药物、症状、条文
  cq_results()   逐条执行 CQ 回归查询（queries.rq），返回命中行数与明细行

设计卡边界在此同样生效：原文剂量原样返回（"三两"），绝不做现代换算。
"""
from __future__ import annotations

import functools
import json
import os
import re
from pathlib import Path
from typing import Any

from rdflib import Graph, Namespace
from rdflib.namespace import OWL, RDF, RDFS

TCM = Namespace("https://tcmrx.example.org/ontology#")

# 概念层的固定展示顺序
CLASS_ORDER = ["Formula", "Ingredient", "Herb", "Feature", "Clause"]


def _base() -> Path:
    d = os.environ.get("ONTOLOGY_DIR")
    return Path(d) if d else Path(__file__).resolve().parents[3] / "ontology"


def _local(term: Any) -> str:
    """IRI → 本地名（# 后半段）；字面量原样返回。"""
    s = str(term)
    return s.split("#")[-1].split("/")[-1]


def _labels(g: Graph, node: Any) -> list[str]:
    return [str(l) for l in g.objects(node, RDFS.label)]


def _one(g: Graph, node: Any, pred: Any) -> str | None:
    for o in g.objects(node, pred):
        return _local(o)
    return None


def _each(g: Graph, node: Any, pred: Any) -> list[str]:
    """node 经 pred 指向的所有实体的首个中文 label，平铺为一维有序列表。"""
    return sorted(
        str(next(g.objects(o, RDFS.label), o))
        for o in g.objects(node, pred)
    )


@functools.lru_cache(maxsize=1)
def _graph() -> Graph:
    base = _base()
    g = Graph()
    g.parse(base / "ontology.ttl", format="turtle")
    g.parse(base / "data.ttl", format="turtle")
    return g


@functools.lru_cache(maxsize=1)
def _queries() -> list[tuple[str, str, int, str]]:
    """解析 queries.rq → [(编号, 标题, 期望行数, SPARQL 文本)]。"""
    header = re.compile(r"^# ===\s*(CQ-\d+)\s*(.*?)\s*\|\s*期望行数:\s*(\d+)\s*===\s*$")
    text = (_base() / "queries.rq").read_text(encoding="utf-8")
    out: list[tuple[str, str, int, str]] = []
    cur: tuple[str, str, int] | None = None
    body: list[str] = []
    for line in text.splitlines():
        m = header.match(line)
        if m:
            if cur:
                out.append((*cur, "\n".join(body)))
            cur = (m.group(1), m.group(2), int(m.group(3)))
            body = []
        elif not line.strip().startswith("#") and line.strip():
            body.append(line)
    if cur:
        out.append((*cur, "\n".join(body)))
    return out


def _version(g: Graph) -> str | None:
    for o in g.objects(None, OWL.versionInfo):
        return str(o)
    return None


# ---------------------------------------------------------------- 概念层

def summary() -> dict[str, Any]:
    g = _graph()

    def _classes() -> list[dict[str, Any]]:
        items = []
        for c in g.subjects(RDF.type, OWL.Class):
            name = _local(c)
            items.append({
                "name": name,
                "label": _labels(g, c)[0] if _labels(g, c) else name,
                "comment": str(next(g.objects(c, RDFS.comment), "")),
            })
        items.sort(key=lambda x: (CLASS_ORDER.index(x["name"]) if x["name"] in CLASS_ORDER else 99))
        return items

    def _props(*types: Any) -> list[dict[str, Any]]:
        items = []
        for p in g.subjects(RDF.type, *types):
            items.append({
                "name": _local(p),
                "label": _labels(g, p)[0] if _labels(g, p) else _local(p),
                "domain": _one(g, p, RDFS.domain),
                "range": _one(g, p, RDFS.range),
                "comment": str(next(g.objects(p, RDFS.comment), "")),
            })
        items.sort(key=lambda x: x["name"])
        return items

    return {
        "version": _version(g),
        "counts": {
            "classes": len(list(g.subjects(RDF.type, OWL.Class))),
            "object_props": len(list(g.subjects(RDF.type, OWL.ObjectProperty))),
            "data_props": len(list(g.subjects(RDF.type, OWL.DatatypeProperty))),
            "formulas": len(list(g.subjects(RDF.type, TCM.Formula))),
            "clauses": len(list(g.subjects(RDF.type, TCM.Clause))),
        },
        "classes": _classes(),
        "object_properties": _props(OWL.ObjectProperty, OWL.SymmetricProperty),
        "data_properties": _props(OWL.DatatypeProperty),
    }


# ---------------------------------------------------------------- 示例数据

def data() -> dict[str, Any]:
    g = _graph()

    def _ingredients(formula: Any) -> list[dict[str, Any]]:
        rows = []
        for i in g.subjects(TCM.ingredientOf, formula):
            herb = g.value(i, TCM.ingredientHerb)
            dose = g.value(i, TCM.originalDose)
            src = g.value(i, TCM.sourceClause)
            no = g.value(src, TCM.clauseNumber) if src else None
            rows.append({
                "herb": str(g.value(herb, RDFS.label) or herb),
                "dose": str(dose) if dose else None,
                "clause": int(no) if no is not None else None,
            })
        rows.sort(key=lambda r: r["herb"])
        return rows

    formulas = []
    for f in sorted(g.subjects(RDF.type, TCM.Formula), key=lambda x: _local(x)):
        clauses = []
        for c in g.objects(f, TCM.citedIn):
            no = g.value(c, TCM.clauseNumber)
            if no is not None:
                clauses.append(int(no))
        formulas.append({
            "name": str(g.value(f, RDFS.label) or _local(f)),
            "clauses": sorted(clauses),
            "treats": _each(g, f, TCM.treats),
            "modifies": next((str(g.value(m, RDFS.label)) for m in g.objects(f, TCM.modifies)), None),
            "adds": _each(g, f, TCM.addsHerb),
            "removes": _each(g, f, TCM.removesHerb),
            "contrasts": _each(g, f, TCM.contrastsWith),
            "contra": _each(g, f, TCM.contraIndicatedFor),
            "ingredients": _ingredients(f),
        })
    formulas.sort(key=lambda x: (x["name"] != "桂枝汤", x["name"]))

    clauses = []
    for c in sorted(g.subjects(RDF.type, TCM.Clause), key=lambda x: int(g.value(x, TCM.clauseNumber) or 0)):
        no = g.value(c, TCM.clauseNumber)
        text = g.value(c, TCM.originalText)
        if text is None:
            continue  # 仅登记条号、不载原文的条文（如 CQ-08 的主治条文）不进展示列表
        clauses.append({
            "no": int(no),
            "text": str(text),
            "annotation": str(next(g.objects(c, TCM.annotationText), "")) or None,
            "mentions": _each(g, c, TCM.mentionsFeature),
        })

    return {
        "formulas": formulas,
        "herbs": sorted(str(l) for h in g.subjects(RDF.type, TCM.Herb) for l in g.objects(h, RDFS.label)),
        "features": sorted(str(l) for x in g.subjects(RDF.type, TCM.Feature) for l in g.objects(x, RDFS.label)),
        "clauses": clauses,
    }


# ---------------------------------------------------------------- CQ 回归

def cq_results() -> dict[str, Any]:
    g = _graph()
    items = []
    all_ok = True
    for cid, title, expected, qtext in _queries():
        try:
            rows = [tuple(str(v) for v in row) for row in g.query(qtext)]
            hit, error = len(rows), None
        except Exception as e:  # noqa: BLE001 —— 查询失败要原样呈现
            rows, hit, error = [], 0, str(e)[:200]
        ok = error is None and hit == expected
        all_ok = all_ok and ok
        items.append({"id": cid, "title": title, "expected": expected, "hit": hit, "ok": ok, "error": error, "rows": rows[:20]})
    return {"all_ok": all_ok, "items": items}
