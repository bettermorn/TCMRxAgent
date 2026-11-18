"""运行期知识库：从 PostgreSQL（或首次直接从源文件）加载到内存，供 Agent 的各工具使用。

设计：结构化知识（方剂/药物/条文/画像）体量小（约 10^2~10^3 级），常驻内存；
大体量的古籍文本块与向量放在 PostgreSQL + pgvector 中做 RAG 检索。
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from typing import Any

from .. import db
from ..config import DATA_DIR, get_settings


def _load_json(name: str) -> dict[str, Any]:
    return json.loads((DATA_DIR / name).read_text(encoding="utf-8"))


def load_profiles() -> dict[str, dict[str, Any]]:
    prof: dict[str, dict[str, Any]] = {}
    for fn in ("profiles_taiyang.json", "profiles_other.json"):
        for k, v in _load_json(fn).items():
            if not k.startswith("_") and not k.endswith("_"):
                prof[k] = v
    return prof


@dataclass
class KnowledgeBase:
    formulas: dict[str, dict[str, Any]] = field(default_factory=dict)
    herbs: dict[str, dict[str, Any]] = field(default_factory=dict)
    clauses: dict[int, dict[str, Any]] = field(default_factory=dict)
    families: list[dict[str, Any]] = field(default_factory=list)
    modifications: list[dict[str, Any]] = field(default_factory=list)
    annotations: list[dict[str, Any]] = field(default_factory=list)
    dose_notes: list[dict[str, Any]] = field(default_factory=list)
    features: dict[str, dict[str, Any]] = field(default_factory=dict)
    theory: dict[str, Any] = field(default_factory=dict)
    pulse_chars: list[str] = field(default_factory=list)
    pulse_opposites: list[list[str]] = field(default_factory=list)

    # ---- 便捷查询
    def formula(self, name: str) -> dict[str, Any] | None:
        return self.formulas.get(name)

    def resolve_formula(self, text: str) -> str | None:
        """从任意文本中找出最长匹配的方剂名（含若干简称）。"""
        best = None
        for n in self.formulas:
            if n in text and (best is None or len(n) > len(best)):
                best = n
        if best:
            return best
        for alias, real in ALIASES.items():
            if alias in text and real in self.formulas:
                return real
        return None

    def mentioned_formulas(self, text: str) -> list[str]:
        found = []
        for n in sorted(self.formulas, key=len, reverse=True):
            if n in text and not any(n in f for f in found):
                found.append(n)
        for alias, real in ALIASES.items():
            if alias in text and real in self.formulas and real not in found:
                found.append(real)
        return found

    def herb_set(self, formula: str) -> set[str]:
        f = self.formulas.get(formula)
        return {h["herb"] for h in f["composition"]} if f else set()


ALIASES = {
    "小柴胡": "小柴胡汤", "大柴胡": "大柴胡汤", "桂枝汤": "桂枝汤", "白虎汤": "白虎汤",
    "麻黄汤": "麻黄汤", "理中汤": "理中丸", "理中": "理中丸", "四逆": "四逆汤", "真武": "真武汤",
    "麻杏石甘汤": "麻黄杏仁甘草石膏汤", "麻杏甘石汤": "麻黄杏仁甘草石膏汤", "苓桂术甘汤": "茯苓桂枝白术甘草汤",
    "黄连解毒": "黄连阿胶汤", "复脉汤": "炙甘草汤", "泻心汤": "半夏泻心汤", "陷胸汤": "大陷胸汤",
    "小承气": "小承气汤", "大承气": "大承气汤", "调胃承气": "调胃承气汤", "承气汤": "大承气汤",
    "麻杏甘石": "麻黄杏仁甘草石膏汤", "苓桂术甘": "茯苓桂枝白术甘草汤", "桂枝加葛根": "桂枝加葛根汤",
    "柴胡加龙牡汤": "柴胡加龙骨牡蛎汤", "桂甘龙牡汤": "桂枝甘草龙骨牡蛎汤", "理中丸": "理中丸",
    "青龙汤": "小青龙汤", "大青龙": "大青龙汤", "小青龙": "小青龙汤", "葛根汤": "葛根汤",
    "吴茱萸汤": "吴茱萸汤", "当归四逆": "当归四逆汤", "乌梅丸": "乌梅丸", "白头翁": "白头翁汤",
    "五苓": "五苓散", "猪苓": "猪苓汤", "茵陈汤": "茵陈蒿汤", "四逆散": "四逆散", "小建中": "小建中汤",
    "炙甘草汤": "炙甘草汤", "桃核承气": "桃核承气汤", "抵当汤": "抵当汤",
}

_kb: KnowledgeBase | None = None
_lock = threading.Lock()


def _build_from_sources() -> dict[str, Any]:
    from .parser import load_all

    s = get_settings()
    return load_all(s.formula_md, s.shanghan_txt)


def assemble(parsed: dict[str, Any]) -> KnowledgeBase:
    """把解析结果与手工画像、药物、理论合并成运行期知识库。"""
    profiles = load_profiles()
    herbs = {k: v for k, v in _load_json("herbs.json").items() if not k.startswith("_")}
    sym = _load_json("symptoms.json")
    theory = _load_json("theory.json")

    kb = KnowledgeBase()
    home = theory.get("formula_home_channel", {})
    for name, f in parsed["formulas"].items():
        f = dict(f)
        f["profile"] = profiles.get(name, {})
        f["first_channel"] = f.get("channel")
        f["channel"] = home.get(name, f.get("channel"))      # 所属主经；原文出现过的各经见 channels
        kb.formulas[name] = f
    kb.herbs = herbs
    kb.clauses = {int(k): v for k, v in parsed.get("clauses", {}).items()}
    kb.families = parsed.get("families", [])
    kb.modifications = parsed.get("modifications", [])
    kb.annotations = parsed.get("annotations", [])
    kb.dose_notes = parsed.get("dose_notes", [])
    kb.features = {f["id"]: f for f in sym["features"]}
    kb.pulse_chars = sym.get("pulse_chars", [])
    kb.pulse_opposites = sym.get("pulse_opposites", [])
    kb.theory = theory
    return kb


def get_kb(force_reload: bool = False) -> KnowledgeBase:
    """优先从 PostgreSQL 载入（已摄取）；若库不可用/为空，则直接解析源文件（保证开发体验）。"""
    global _kb
    with _lock:
        if _kb is not None and not force_reload:
            return _kb
        parsed: dict[str, Any] | None = None
        try:
            if db.is_ready():
                parsed = {
                    "formulas": {r["name"]: r["data"] for r in db.fetchall("SELECT name, data FROM kb_formulas")},
                    "clauses": {r["no"]: r["data"] for r in db.fetchall("SELECT no, data FROM kb_clauses")},
                }
                for key in ("families", "modifications", "annotations", "dose_notes"):
                    row = db.fetchone("SELECT value FROM kb_meta WHERE key=%s", (key,))
                    parsed[key] = row["value"] if row else []
        except Exception:
            parsed = None
        if parsed is None:
            parsed = _build_from_sources()
        _kb = assemble(parsed)
        return _kb


def reset_kb() -> None:
    global _kb
    with _lock:
        _kb = None


CLAUSE_NO_RE = re.compile(r"第?\s*(\d{1,3})\s*条")
