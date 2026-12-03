#!/usr/bin/env python3
"""本体验收脚本：SHACL 校验 + CQ 回归查询。

用法：
    python scripts/check_ontology.py [ontology_dir]   # 默认 <仓库根>/ontology

流程（对应 docs/docs-oa/OA-CQ-v0.1.md 的验收规则）：
  1. rdflib 加载 ontology.ttl + data.ttl；
  2. pyshacl 按 shapes.ttl 校验，违规则逐条打印并退出（exit 1）；
  3. 解析 queries.rq（按 "# ===" 头部注释切分），逐条执行，打印每条 CQ 的命中行数，
     与注释里的"期望行数"并排比对；任何一条为 0 行或与期望不符 → exit 1。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from rdflib import Graph
from pyshacl import validate

QUERY_HEADER = re.compile(r"^# ===\s*(CQ-\d+)\s*(.*?)\s*\|\s*期望行数:\s*(\d+)\s*===\s*$")


def load_graphs(base: Path) -> tuple[Graph, Graph, Graph]:
    onto = Graph().parse(base / "ontology.ttl", format="turtle")
    data = Graph().parse(base / "data.ttl", format="turtle")
    shapes = Graph().parse(base / "shapes.ttl", format="turtle")
    # 查询图 = 本体 + 数据；推理图单独传给 pyshacl（保证 domain/range 级错误也能被 SHACL 捕获）
    merged = Graph()
    for t in onto:
        merged.add(t)
    for t in data:
        merged.add(t)
    return merged, onto, shapes


def run_shacl(data: Graph, onto: Graph, shapes: Graph) -> bool:
    conforms, results_graph, results_text = validate(
        data_graph=data, shacl_graph=shapes, ont_graph=onto, inference="rdfs", advanced=True
    )
    if conforms:
        print("SHACL 校验：通过")
        return True
    print("SHACL 校验：未通过")
    print(results_text)
    return False


def parse_queries(path: Path) -> list[tuple[str, str, int]]:
    """按 '# === CQ-xx ... | 期望行数: N ===' 切分 queries.rq。"""
    queries: list[tuple[str, str, int]] = []
    title: tuple[str, int] | None = None
    body: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines() + ["# === EOF ==="]:
        m = QUERY_HEADER.match(line)
        if m:
            if title:
                queries.append((title[0], "\n".join(body), title[1]))
            title = (f"{m.group(1)} {m.group(2)}".strip(), int(m.group(3)))
            body = []
        elif line.strip().startswith("#") or not line.strip():
            continue  # 跳过注释与空行
        elif line.strip() == "# === EOF ===":
            break
        else:
            body.append(line)
    if title:
        queries.append((title[0], "\n".join(body), title[1]))
    return queries


def run_cqs(g: Graph, queries: list[tuple[str, str, int]]) -> bool:
    ok = True
    width = max(len(t[0]) for t in queries) + 2
    for name, qtext, expected in queries:
        try:
            rows = list(g.query(qtext))
            hit = len(rows)
        except Exception as e:  # noqa: BLE001 —— 查询语法/数据问题要原样报出
            print(f"{name:<{width}} 执行失败：{e}")
            ok = False
            continue
        if hit == 0:
            mark = "✗ 零命中"
            ok = False
        elif hit != expected:
            mark = f"⚠ 与期望不符（期望 {expected}）"
            ok = False
        else:
            mark = "✓"
        print(f"{name:<{width}} 命中 {hit} 行（期望 {expected}）{mark}")
    return ok


def main() -> int:
    base = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "ontology"
    for f in ("ontology.ttl", "data.ttl", "shapes.ttl", "queries.rq"):
        if not (base / f).exists():
            print(f"缺少文件：{base / f}")
            return 1
    g, onto, shapes = load_graphs(base)
    if not run_shacl(g, onto, shapes):
        return 1
    print()
    ok = run_cqs(g, parse_queries(base / "queries.rq"))
    print()
    print("CQ 回归：全部通过" if ok else "CQ 回归：存在未达标项（见上）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
