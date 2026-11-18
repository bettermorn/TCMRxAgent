"""辨证打分引擎 —— 可解释的方证匹配。

对每个方剂：
  score = Σ 命中特征权重 + 近义部分分 + 脉象/舌象加分 − 冲突/禁忌惩罚
  confidence = 命中权重 / 核心权重总和（覆盖率），再用“区分度”与“证据量”调节
并为每个特征命中给出可解释记录（hit/partial/miss/conflict/excl），供“开方原因”展示。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from ..knowledge.kb import KnowledgeBase
from ..models import FormulaCandidate, Match
from .extractor import Extraction

# 脉象与方剂典型脉象的匹配加分
PULSE_BONUS = 1.2
PULSE_CONFLICT = 1.0
MIN_FEATURES_FOR_RECOMMEND = 2


def _norm_key(k: str) -> tuple[str, bool]:
    return (k[1:], True) if k.startswith("!") else (k, False)


@dataclass
class ScoreDetail:
    name: str
    raw: float
    max_possible: float
    hits: list[Match]
    missing: list[str]
    conflicts: list[str]
    excl_hits: list[str]


class SyndromeEngine:
    def __init__(self, kb: KnowledgeBase):
        self.kb = kb
        self.opposites = {tuple(p) for p in kb.pulse_opposites} | {tuple(reversed(p)) for p in kb.pulse_opposites}

    # ------------------------------------------------------------------
    def score_formula(self, name: str, ex: Extraction) -> ScoreDetail | None:
        f = self.kb.formulas.get(name)
        if not f:
            return None
        prof = f.get("profile") or {}
        core: dict[str, float] = prof.get("core") or {}
        excl: dict[str, float] = prof.get("excl") or {}
        if not core:
            return None

        hits: list[Match] = []
        missing: list[str] = []
        conflicts: list[str] = []
        excl_hits: list[str] = []
        raw = 0.0
        max_possible = 0.0

        for key, w in core.items():
            fid, need_absent = _norm_key(key)
            feat = self.kb.features.get(fid, {})
            max_possible += w
            if need_absent:
                if fid in ex.absent:
                    raw += w
                    hits.append(Match(feature=f"无{fid}", kind="hit", weight=w, note=f"患者明确『{ex.absent[fid]}』，符合本方证要求『无{fid}』"))
                elif fid in ex.present:
                    raw -= w * 0.8
                    conflicts.append(f"本方证要求『无{fid}』，但患者『{ex.present[fid]}』")
                    hits.append(Match(feature=f"无{fid}", kind="conflict", weight=-w * 0.8, note=f"患者有{fid}，与本方证不符"))
                else:
                    missing.append(f"是否{fid}（本方证要求『无{fid}』）")
                continue
            if fid in ex.present:
                raw += w
                hits.append(Match(feature=fid, kind="hit", weight=w, note=f"『{ex.present[fid]}』对应本方证{fid}"))
                continue
            # 近义部分分：患者有相关特征，则按相似度给分
            best_partial = None
            for other, sim in (feat.get("related") or {}).items():
                if other in ex.present and (best_partial is None or sim > best_partial[1]):
                    best_partial = (other, sim)
            # 反向：患者特征 related 指向本特征
            for other in ex.present:
                sim = (self.kb.features.get(other, {}).get("related") or {}).get(fid)
                if sim and (best_partial is None or sim > best_partial[1]):
                    best_partial = (other, sim)
            if best_partial:
                gain = w * best_partial[1] * 0.8
                raw += gain
                hits.append(Match(feature=fid, kind="partial", weight=round(gain, 2),
                                  note=f"患者『{best_partial[0]}』与本方证『{fid}』相近"))
                continue
            if fid in ex.absent:
                # 关键症被明确否认 → 扣分，重要症冲突更重
                pen = w * 0.9 if w >= 2.5 else w * 0.4
                raw -= pen
                conflicts.append(f"本方证常见『{fid}』，但患者否认")
                hits.append(Match(feature=fid, kind="conflict", weight=-pen, note=f"患者否认{fid}"))
                continue
            if w >= 2:
                missing.append(fid)

        # 禁忌/排除特征
        for key, w in excl.items():
            fid, neg = _norm_key(key)
            if neg:
                continue
            if fid in ex.present:
                raw -= w
                excl_hits.append(fid)
                hits.append(Match(feature=fid, kind="excl", weight=-w, note=f"患者有『{ex.present[fid]}』，不利于使用本方"))
        # excl 里写了 !X 表示“患者无 X 时不利” —— 目前不使用

        # 脉象
        pulse_ref = prof.get("pulse") or []
        if ex.pulse and pulse_ref:
            inter = [p for p in ex.pulse if p in pulse_ref]
            opp = [p for p in ex.pulse if any((p, q) in self.opposites for q in pulse_ref) and p not in pulse_ref]
            if inter:
                gain = PULSE_BONUS * min(len(inter), 2) / 2 + 0.2
                raw += gain
                hits.append(Match(feature="脉" + "".join(inter), kind="hit", weight=round(gain, 2),
                                  note=f"脉{'、'.join(inter)}，与本方证典型脉（{'、'.join(pulse_ref)}）相符"))
                max_possible += PULSE_BONUS
            elif opp:
                raw -= PULSE_CONFLICT
                conflicts.append(f"脉{'、'.join(opp)}，与本方证典型脉（{'、'.join(pulse_ref)}）相反")
                hits.append(Match(feature="脉" + "".join(opp), kind="conflict", weight=-PULSE_CONFLICT,
                                  note=f"脉{'、'.join(opp)}与典型脉相反"))
                max_possible += PULSE_BONUS
            else:
                max_possible += PULSE_BONUS * 0.5
        elif pulse_ref:
            max_possible += PULSE_BONUS * 0.5   # 未提供脉象：略增分母，轻微降低置信度，并提示补充

        # 舌象
        tongue_ref = prof.get("tongue") or []
        if tongue_ref:
            inter = [t for t in tongue_ref if t in ex.present]
            if inter:
                raw += 0.8
                hits.append(Match(feature="舌象", kind="hit", weight=0.8, note=f"舌象『{'、'.join(inter)}』与本方证相符"))
            max_possible += 0.8

        return ScoreDetail(name, raw, max_possible, hits, missing, conflicts, excl_hits)

    # ------------------------------------------------------------------
    def rank(self, ex: Extraction, pregnant: bool | None = None, exclude_tiers: tuple[str, ...] = (),
             top_k: int = 5) -> list[tuple[ScoreDetail, float]]:
        n_evidence = len(ex.present) + len(ex.absent) + len(ex.pulse)
        results: list[tuple[ScoreDetail, float]] = []
        for name in self.kb.formulas:
            prof = self.kb.formulas[name].get("profile") or {}
            if prof.get("tier") in exclude_tiers:
                continue
            d = self.score_formula(name, ex)
            if not d or d.raw <= 0:
                continue
            # 置信度：覆盖率 * 证据量惩罚
            coverage = max(d.raw, 0) / d.max_possible if d.max_possible else 0
            evid = 1 - math.exp(-n_evidence / 3.5)       # 证据越少越保守
            conf = min(coverage * (0.55 + 0.45 * evid), 0.98)
            # 命中太少的方剂不可信
            n_hit = sum(1 for m in d.hits if m.kind == "hit")
            if n_hit < MIN_FEATURES_FOR_RECOMMEND:
                conf *= 0.5
            results.append((d, conf))
        # 综合排序：覆盖率（置信度）与原始分各占一半，避免偏向“核心症多”的大方，也避免小方因分母小而虚高
        if results:
            max_raw = max(d.raw for d, _ in results) or 1.0
            results.sort(key=lambda x: -(0.5 * x[1] + 0.5 * (x[0].raw / max_raw) * 0.9))
        return results[:top_k]

    # ------------------------------------------------------------------
    def candidate(self, d: ScoreDetail, conf: float) -> FormulaCandidate:
        f = self.kb.formulas[d.name]
        p = f.get("profile") or {}
        level = "high" if conf >= 0.6 else "medium" if conf >= 0.4 else "low"
        return FormulaCandidate(
            name=d.name, channel=f.get("channel", ""), score=round(d.raw, 2), confidence=round(conf, 3), level=level,
            tier=p.get("tier", "common"), pattern=p.get("pat", ""), mechanism=p.get("mech", ""), rule=p.get("rule", ""),
            composition=f.get("composition", []), decoction=f.get("decoction", ""),
            matched=d.hits, missing=d.missing[:6], conflicts=d.conflicts[:6],
            roles=p.get("roles", {}), warnings=list(p.get("warn", [])), tip=p.get("tip", ""),
        )
