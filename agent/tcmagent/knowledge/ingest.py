"""知识摄取：解析源文件 → 写入 PostgreSQL（结构化表、知识图谱、RAG 文本块 + pgvector 向量）。

用法：python -m tcmagent.knowledge.ingest [--reset]
"""
from __future__ import annotations

import argparse
import re
import time
from pathlib import Path
from typing import Any, Iterable

from psycopg2.extras import execute_values

from .. import db
from ..config import get_settings
from ..embedding import embed
from .kb import KnowledgeBase, assemble, reset_kb
from .parser import load_all, read_gb

# ----------------------------------------------------------------------------- 知识图谱


def _exact_formulas(kb: KnowledgeBase, text: str) -> list[str]:
    """从文本里按『整词』找方剂名：按长度降序，命中后把该片段遮蔽，避免‘桂枝加附子汤’被误判含‘附子汤’。"""
    masked = text
    found: list[str] = []
    for n in sorted(kb.formulas, key=len, reverse=True):
        if n in masked:
            found.append(n)
            masked = masked.replace(n, "□" * len(n))
    # 保持出现顺序
    return sorted(found, key=lambda n: text.find(n))


# 各方族的基础方（以整理文档中『基础方』栏的第一个方名为准；‘泻心汤’族取半夏泻心汤等）
def _base_formulas(kb: KnowledgeBase, base_text: str) -> list[str]:
    """『基础方』栏形如 “小柴胡汤＝柴胡半斤…” 或 “调胃承气汤＝…；小承气汤＝…”，取每个 ‘＝’ 左侧的方名。"""
    names: list[str] = []
    for seg in re.split(r"[；;]", base_text):
        left = seg.split("＝")[0].strip()
        if left in kb.formulas:
            names.append(left)
    return names


def build_graph(kb: KnowledgeBase) -> tuple[dict[tuple[str, str], dict], list[tuple[tuple[str, str], tuple[str, str], str, float, dict]]]:
    """返回 (nodes, edges)。节点键=(type,name)。"""
    nodes: dict[tuple[str, str], dict] = {}
    edges: list[tuple[tuple[str, str], tuple[str, str], str, float, dict]] = []

    def node(t: str, n: str, **props: Any) -> tuple[str, str]:
        key = (t, n)
        nodes.setdefault(key, {}).update(props)
        return key

    def edge(a, b, rel, w=1.0, **props):
        edges.append((a, b, rel, w, props))

    for ch, info in kb.theory["channels"].items():
        node("Channel", ch, summary=info["summary"], principle=info["principle"])

    for fid, f in kb.features.items():
        node("Feature", fid, cat=f.get("cat", ""))

    for name, f in kb.formulas.items():
        p = f.get("profile", {})
        fn = node("Formula", name, channel=f.get("channel"), pat=p.get("pat"), rule=p.get("rule"), tier=p.get("tier"))
        ch = f.get("channel")
        if ch in kb.theory["channels"]:
            edge(fn, ("Channel", ch), "IN_CHANNEL")
        for h in f["composition"]:
            hn = node("Herb", h["herb"], **{k: v for k, v in kb.herbs.get(h["herb"], {}).items()})
            edge(fn, hn, "COMPOSED_OF", 1.0, dose=h.get("dose"), prep=h.get("prep"))
        for no in f.get("clause_nos", []):
            edge(fn, node("Clause", str(no)), "CITED_IN")
        for feat, w in (p.get("core") or {}).items():
            neg = feat.startswith("!")
            fid = feat.lstrip("!")
            if fid in kb.features:
                edge(fn, ("Feature", fid), "REQUIRES_ABSENT" if neg else "TREATS", float(w))
        for feat, w in (p.get("excl") or {}).items():
            fid = feat.lstrip("!")
            if fid in kb.features:
                edge(fn, ("Feature", fid), "CONTRAINDICATED_FOR", float(w))
        if p.get("mech"):
            edge(fn, node("Pathogenesis", p["mech"]), "CAUSED_BY")
        if p.get("rule"):
            edge(fn, node("Treatment", p["rule"]), "TREATMENT_RULE")

    for fam in kb.families:
        fam_name = fam["title"]
        if not fam.get("rows"):
            continue
        fam_node = node("Family", fam_name, base=fam.get("base", ""))
        base_names = _base_formulas(kb, fam.get("base", ""))
        for b in base_names:
            edge(("Formula", b), fam_node, "BASE_OF_FAMILY")
        for r in fam["rows"]:
            targets = _exact_formulas(kb, r["derived"])
            # 衍生方“由哪个基础方加减”：优先看『相同的方剂组成』栏里直接写出的方名（如“当归四逆汤全方”）
            direct = _exact_formulas(kb, r["shared"])
            bases_for_row = direct if direct else base_names
            # 基础方有多个且行内没点名时，按药味重合度挑最接近的（避免白虎加人参汤被挂到栀子豉汤下）
            if not direct and len(base_names) > 1:
                for t in targets[:1]:
                    tset = kb.herb_set(t)
                    scored = sorted(base_names, key=lambda b: -len(tset & kb.herb_set(b)) / (len(kb.herb_set(b)) or 1))
                    bases_for_row = scored[:1]
            # “X与Y各取一部分”的合方：两个来源都要连上
            merged = _exact_formulas(kb, r["shared"] + r["change"] + r["reason"])
            if any(k in r["change"] + r["shared"] for k in ("合方", "各取", "半量")):
                bases_for_row = list(dict.fromkeys(bases_for_row + [m for m in merged if m in ("桂枝汤", "麻黄汤", "小柴胡汤", "越婢汤")]))
            for t in targets:
                edge(("Formula", t), fam_node, "IN_FAMILY")
                for b in bases_for_row:
                    if b != t:
                        edge(("Formula", t), ("Formula", b), "DERIVED_FROM", 1.0,
                             change=r["change"], reason=r["reason"], symptoms=r["symptoms"])

    for m in kb.modifications:
        fn = ("Formula", m["formula"])
        if fn in nodes:
            edge(fn, node("Modification", f'{m["formula"]}:{m["condition"]}'), "HAS_MODIFICATION", 1.0,
                 condition=m["condition"], action=m["action"], reason=m["reason"])

    for d in kb.theory["differentials"]:
        fs = [n for n in d["formulas"] if ("Formula", n) in nodes]
        for i, a in enumerate(fs):
            for b in fs[i + 1:]:
                edge(("Formula", a), ("Formula", b), "CONTRASTS_WITH", 1.0, key=d["key"], detail=d["detail"], title=d["title"])
                edge(("Formula", b), ("Formula", a), "CONTRASTS_WITH", 1.0, key=d["key"], detail=d["detail"], title=d["title"])
    return nodes, edges


def write_graph(kb: KnowledgeBase) -> tuple[int, int]:
    nodes, edges = build_graph(kb)
    import json

    with db.cursor(dict_rows=False) as cur:
        ids: dict[tuple[str, str], int] = {}
        for (t, n), props in nodes.items():
            cur.execute(
                "INSERT INTO kg_nodes(type,name,props) VALUES (%s,%s,%s) "
                "ON CONFLICT (type,name) DO UPDATE SET props=EXCLUDED.props RETURNING id",
                (t, n, json.dumps(props, ensure_ascii=False)),
            )
            ids[(t, n)] = cur.fetchone()[0]
        rows = []
        for a, b, rel, w, props in edges:
            if a in ids and b in ids:
                rows.append((ids[a], ids[b], rel, w, json.dumps(props, ensure_ascii=False)))
        execute_values(cur, "INSERT INTO kg_edges(src,dst,rel,weight,props) VALUES %s", rows)
    return len(ids), len(rows)


# ----------------------------------------------------------------------------- 文本块


def chunk_text(text: str, size: int = 380, overlap: int = 60) -> list[str]:
    text = re.sub(r"[ \t　]+", " ", text)
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    chunks: list[str] = []
    cur = ""
    for p in paras:
        if len(cur) + len(p) <= size:
            cur = (cur + "\n" + p) if cur else p
        else:
            if cur:
                chunks.append(cur)
            while len(p) > size:
                chunks.append(p[:size])
                p = p[size - overlap:]
            cur = p
    if cur:
        chunks.append(cur)
    return chunks


def book_meta(text: str, fallback: str) -> str:
    m = re.search(r"书名：([^\n]+)", text)
    a = re.search(r"作者：([^\n]+)", text)
    name = m.group(1).strip() if m else fallback
    return f"{name}（{a.group(1).strip()}）" if a and a.group(1).strip() else name


_NOISE = re.compile(r"<目录>[^\n]*|书名：[^\n]*|作者：[^\n]*|朝代：[^\n]*|年份：[^\n]*|\\x|<篇名>[^\n]*")


def clean_book_text(t: str) -> str:
    t = _NOISE.sub("", t)
    t = re.sub(r"[ \t　]+", " ", t)
    return re.sub(r"\n{2,}", "\n", t).strip()


def sections_of(text: str) -> list[tuple[str, str]]:
    """按 <篇名> 切分书籍；返回 [(篇名, 正文)]"""
    parts = re.split(r"<篇名>([^\n]*)\n", text)
    out = []
    if len(parts) < 3:
        return [("", text)]
    for i in range(1, len(parts), 2):
        body = parts[i + 1]
        body = re.sub(r"^(属性|内容)：", "", body.strip())
        out.append((parts[i].strip(), body))
    return out


def build_chunks(kb: KnowledgeBase, corpus_dir: Path | None) -> Iterable[dict[str, Any]]:
    # 1) 《伤寒论》条文
    for no, c in sorted(kb.clauses.items()):
        yield {
            "doc_type": "clause", "source": "伤寒论（宋本）", "title": f"第{no}条",
            "ref": str(no), "content": f"【{c['channel']}·第{no}条】{c['text']}",
            "meta": {"clause_no": no, "channel": c["channel"], "formulas": c.get("formulas", [])},
        }
    # 2) 方剂档案
    for name, f in kb.formulas.items():
        p = f.get("profile", {})
        comp = "、".join(f"{h['herb']}{h['dose'] or ''}" for h in f["composition"])
        txt = (f"【方剂】{name}（{f['channel']}）。组成：{comp}。"
               f"煎服法：{f['decoction']}。")
        if p:
            txt += f"方证：{p.get('pat','')}。病机：{p.get('mech','')}。治法：{p.get('rule','')}。要点：{p.get('tip','')}"
            if p.get("warn"):
                txt += " 注意：" + "；".join(p["warn"])
        yield {"doc_type": "formula", "source": "伤寒论方剂整理", "title": name, "ref": name, "content": txt,
               "meta": {"formula": name, "channel": f["channel"]}}
        for a in f["appearances"]:
            if a["symptom_vernacular"] and a["symptom_vernacular"] != "（同上条）":
                yield {"doc_type": "formula", "source": "伤寒论方剂整理", "title": f"{name}·第{a['clause_no']}条证",
                       "ref": f"{name}#{a['clause_no']}",
                       "content": f"【{name}方证·第{a['clause_no']}条】原文：{a['symptom_orig']} 白话：{a['symptom_vernacular']}",
                       "meta": {"formula": name, "clause_no": a["clause_no"]}}
    # 3) 方族比较
    for fam in kb.families:
        for r in fam["rows"]:
            yield {"doc_type": "family", "source": "伤寒论方剂整理·方族比较", "title": r["derived"], "ref": r["clauses"],
                   "content": f"【{fam['title']}】{r['derived']}：相同组成{r['shared']}；变化{r['change']}；原因：{r['reason']}；症状：{r['symptoms']}（条号{r['clauses']}）",
                   "meta": {"family": fam["title"], "formula": r["derived"]}}
    for m in kb.modifications:
        yield {"doc_type": "modification", "source": "伤寒论方剂整理·方后注加减", "title": m["formula"],
               "ref": str(m["clause_no"]),
               "content": f"【{m['formula']}方后注加减·第{m['clause_no']}条】若{m['condition']}：{m['action']}。理由：{m['reason']}",
               "meta": {"formula": m["formula"]}}
    for a in kb.annotations:
        yield {"doc_type": "modification", "source": "伤寒论·林亿等校注", "title": a["formula"], "ref": str(a["clause_no"]),
               "content": f"【林亿按·{a['formula']}·第{a['clause_no']}条】{a['text']}", "meta": {"formula": a["formula"]}}
    for d in kb.theory["differentials"]:
        yield {"doc_type": "family", "source": "鉴别要点", "title": d["title"], "ref": d["id"],
               "content": f"【鉴别】{d['title']}（关键：{d['key']}）{d['detail']}", "meta": {"formulas": d["formulas"]}}
    # 4) 外部古籍
    if corpus_dir and corpus_dir.exists():
        for fp in sorted(corpus_dir.glob("*.txt")):
            text = read_gb(fp)
            book = book_meta(text, fp.stem.split("-", 1)[-1])
            for title, body in sections_of(text):
                body = clean_book_text(body)
                for i, ch in enumerate(chunk_text(body)):
                    if len(ch) < 30:
                        continue
                    yield {"doc_type": "book", "source": book, "title": title, "ref": f"{title}#{i}",
                           "content": f"【{book}·{title}】{ch}", "meta": {"book": book}}


def write_chunks(chunks: list[dict[str, Any]]) -> int:
    import json

    batch = 128
    total = 0
    for i in range(0, len(chunks), batch):
        part = chunks[i:i + batch]
        vecs = embed([c["content"] for c in part])
        rows = [(c["doc_type"], c["source"], c["title"], c["ref"], c["content"],
                 json.dumps(c["meta"], ensure_ascii=False), db.vec_literal(v)) for c, v in zip(part, vecs)]
        with db.cursor(dict_rows=False) as cur:
            execute_values(
                cur,
                "INSERT INTO kb_chunks(doc_type,source,title,ref,content,meta,embedding) VALUES %s",
                rows, template="(%s,%s,%s,%s,%s,%s::jsonb,%s::vector)")
        total += len(part)
    return total


# ----------------------------------------------------------------------------- 主流程


def run(reset: bool = True, with_corpus: bool = True, verbose: bool = True) -> dict[str, int]:
    import json

    s = get_settings()
    t0 = time.time()
    db.init_schema()
    if reset:
        db.drop_all_knowledge()
    parsed = load_all(s.formula_md, s.shanghan_txt)
    kb = assemble(parsed)

    with db.cursor(dict_rows=False) as cur:
        for name, f in parsed["formulas"].items():
            data = dict(f)
            data["profile"] = kb.formulas[name]["profile"]
            cur.execute("INSERT INTO kb_formulas(name,channel,data) VALUES (%s,%s,%s)",
                        (name, f["channel"], json.dumps(data, ensure_ascii=False)))
        for herb, info in kb.herbs.items():
            cur.execute("INSERT INTO kb_herbs(name,data) VALUES (%s,%s)", (herb, json.dumps(info, ensure_ascii=False)))
        for no, c in parsed["clauses"].items():
            cur.execute("INSERT INTO kb_clauses(no,channel,text,data) VALUES (%s,%s,%s,%s)",
                        (no, c["channel"], c["text"], json.dumps(c, ensure_ascii=False)))
        for key in ("families", "modifications", "annotations", "dose_notes"):
            cur.execute("INSERT INTO kb_meta(key,value) VALUES (%s,%s)", (key, json.dumps(parsed[key], ensure_ascii=False)))
    reset_kb()
    kb = assemble(parsed)

    n_nodes, n_edges = write_graph(kb)
    corpus = Path(s.extra_corpus_dir) if with_corpus else None
    chunks = list(build_chunks(kb, corpus))
    n_chunks = write_chunks(chunks)
    stats = {"formulas": len(kb.formulas), "herbs": len(kb.herbs), "clauses": len(kb.clauses),
             "kg_nodes": n_nodes, "kg_edges": n_edges, "chunks": n_chunks, "seconds": round(time.time() - t0, 1)}
    with db.cursor(dict_rows=False) as cur:
        cur.execute("INSERT INTO kb_meta(key,value) VALUES ('ingest_info',%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value",
                    (json.dumps(stats, ensure_ascii=False),))
    if verbose:
        print("摄取完成：", stats)
    return stats


def main() -> None:
    ap = argparse.ArgumentParser(description="摄取中医知识库到 PostgreSQL")
    ap.add_argument("--no-reset", action="store_true", help="不清空已有知识库")
    ap.add_argument("--no-corpus", action="store_true", help="不摄取 corpus/ 下的额外古籍")
    args = ap.parse_args()
    run(reset=not args.no_reset, with_corpus=not args.no_corpus)


if __name__ == "__main__":
    main()
