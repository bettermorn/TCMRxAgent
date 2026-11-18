"""RAG 混合检索：pgvector 稠密检索 + 关键词/BM25 风格稀疏检索 → RRF 融合 → 轻量重排。"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any, Sequence

from .. import db
from ..embedding import embed_one
from ..knowledge.kb import KnowledgeBase
from ..models import Evidence

STOP = set("的了是在和与及或也而其之以于为就都对把被从到一二三四五六七八九十这那有无不")


def _terms(q: str) -> list[str]:
    chars = [c for c in re.findall(r"[\u4e00-\u9fff]", q) if c not in STOP]
    terms = []
    for n in (2, 3, 4):
        for i in range(len(chars) - n + 1):
            terms.append("".join(chars[i:i + n]))
    return list(dict.fromkeys(terms))[:40]


class Retriever:
    def __init__(self, kb: KnowledgeBase):
        self.kb = kb

    # ------------------------------------------------------------------
    def dense(self, query: str, k: int = 12, doc_types: Sequence[str] | None = None) -> list[dict[str, Any]]:
        vec = db.vec_literal(embed_one(query))
        sql = ("SELECT id, doc_type, source, title, ref, content, meta, 1 - (embedding <=> %s::vector) AS score "
               "FROM kb_chunks ")
        params: list[Any] = [vec]
        if doc_types:
            sql += "WHERE doc_type = ANY(%s) "
            params.append(list(doc_types))
        sql += "ORDER BY embedding <=> %s::vector LIMIT %s"
        params += [vec, k]
        return db.fetchall(sql, params)

    def sparse(self, query: str, k: int = 12, doc_types: Sequence[str] | None = None,
               must_terms: Sequence[str] = ()) -> list[dict[str, Any]]:
        terms = list(dict.fromkeys(list(must_terms) + _terms(query)))
        if not terms:
            return []
        # 用 ILIKE 命中数 + 术语长度近似 BM25；术语量级小，SQL 内计算
        score_expr = " + ".join(["(CASE WHEN content ILIKE %s THEN %s ELSE 0 END)"] * len(terms))
        params: list[Any] = []
        for t in terms:
            params += [f"%{t}%", float(len(t))]
        where = "WHERE (" + " OR ".join(["content ILIKE %s"] * len(terms)) + ")"
        params2 = [f"%{t}%" for t in terms]
        sql = f"SELECT id, doc_type, source, title, ref, content, meta, ({score_expr}) AS score FROM kb_chunks {where} "
        full_params = params + params2
        if doc_types:
            sql += "AND doc_type = ANY(%s) "
            full_params.append(list(doc_types))
        sql += "ORDER BY score DESC LIMIT %s"
        full_params.append(k)
        return db.fetchall(sql, full_params)

    # ------------------------------------------------------------------
    def hybrid(self, query: str, k: int = 8, doc_types: Sequence[str] | None = None,
               boost_formulas: Sequence[str] = (), must_terms: Sequence[str] = ()) -> list[Evidence]:
        d = self.dense(query, k * 2, doc_types)
        s = self.sparse(query, k * 2, doc_types, must_terms)
        rrf: dict[int, float] = defaultdict(float)
        rows: dict[int, dict[str, Any]] = {}
        for rank, r in enumerate(d):
            rrf[r["id"]] += 1.0 / (60 + rank)
            rows[r["id"]] = r
        for rank, r in enumerate(s):
            rrf[r["id"]] += 1.0 / (60 + rank)
            rows.setdefault(r["id"], r)
        # 轻量重排：命中指定方剂/术语加分；《伤寒论》原文条文略优先
        boosted = set(boost_formulas)
        for i, r in rows.items():
            bonus = 0.0
            meta = r.get("meta") or {}
            if boosted and (meta.get("formula") in boosted or set(meta.get("formulas", []) or []) & boosted):
                bonus += 0.012
            if r["doc_type"] == "clause":
                bonus += 0.004
            if r["doc_type"] == "book":
                bonus -= 0.002
            rrf[i] += bonus
        ordered = sorted(rrf.items(), key=lambda x: -x[1])[:k]
        out: list[Evidence] = []
        for i, sc in ordered:
            r = rows[i]
            out.append(Evidence(kind=self._kind(r["doc_type"]), source=r["source"], title=r["title"] or "",
                                ref=r["ref"] or "", text=r["content"], score=round(sc * 60, 3)))
        return out

    @staticmethod
    def _kind(doc_type: str) -> str:
        return doc_type if doc_type in ("clause", "formula", "family", "modification", "book") else "book"

    # ------------------------------------------------------------------
    def clause_evidence(self, nos: Sequence[int], formula: str | None = None, limit: int = 4) -> list[Evidence]:
        out: list[Evidence] = []
        for n in list(nos)[:limit]:
            c = self.kb.clauses.get(n)
            if not c:
                continue
            out.append(Evidence(kind="clause", source="伤寒论（宋本）", title=f"第{n}条", ref=str(n),
                                text=f"【{c['channel']}·第{n}条】{c.get('head') or c['text']}", score=1.0))
        return out
