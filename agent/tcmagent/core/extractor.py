"""症状/脉舌抽取：词表匹配 + 否定检测 + 脉象解析 + 患者属性解析。

不依赖 LLM，保证“抽取—打分—说理”链路可复现、可审计；LLM 只在其后做表达润色和复杂意图规划。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..knowledge.kb import KnowledgeBase

NEG_PREFIX = ("无", "不", "没有", "没", "未", "非", "勿", "未见", "未有", "否认", "不见", "从不", "并无", "毫无", "几乎没有")
NEG_PAT_BEFORE = re.compile(r"(?:没有|没|无|不|未|否认|并无|毫无|不见|未见|不是|并非|非)\s*$")
PUNCT = "，。；、,.;：:！!？?\n （）()"


@dataclass
class Extraction:
    present: dict[str, str] = field(default_factory=dict)       # feature -> 命中的原文片段
    absent: dict[str, str] = field(default_factory=dict)
    pulse: list[str] = field(default_factory=list)
    tongue: list[str] = field(default_factory=list)
    duration_days: int | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"present": self.present, "absent": self.absent, "pulse": self.pulse,
                "tongue": self.tongue, "duration_days": self.duration_days}

    def merge(self, other: "Extraction") -> None:
        for k, v in other.present.items():
            self.absent.pop(k, None)
            self.present[k] = v
        for k, v in other.absent.items():
            self.present.pop(k, None)
            self.absent[k] = v
        for p in other.pulse:
            if p not in self.pulse:
                self.pulse.append(p)
        for t in other.tongue:
            if t not in self.tongue:
                self.tongue.append(t)
        if other.duration_days:
            self.duration_days = other.duration_days


class SymptomExtractor:
    def __init__(self, kb: KnowledgeBase):
        self.kb = kb
        # (alias, feature_id, is_neg) 按长度降序，保证最长匹配优先
        items: list[tuple[str, str, bool]] = []
        for fid, f in kb.features.items():
            for a in f.get("pos", []):
                items.append((a, fid, False))
            for a in f.get("neg", []):
                items.append((a, fid, True))
            items.append((fid, fid, False))
        seen = set()
        uniq = []
        for it in sorted(items, key=lambda x: -len(x[0])):
            if (it[0], it[1], it[2]) in seen:
                continue
            seen.add((it[0], it[1], it[2]))
            uniq.append(it)
        self.aliases = uniq

    # ------------------------------------------------------------------
    def extract(self, text: str) -> Extraction:
        ex = Extraction()
        text = self._normalize(text)
        covered = [False] * len(text)

        for alias, fid, is_neg in self.aliases:
            start = 0
            while True:
                i = text.find(alias, start)
                if i < 0:
                    break
                j = i + len(alias)
                start = j
                if any(covered[i:j]):
                    continue
                for k in range(i, j):
                    covered[k] = True
                neg = is_neg or self._is_negated(text, i, alias)
                # “口不渴”这类别名自身已含否定
                if neg:
                    ex.absent.setdefault(fid, alias if is_neg else "无" + alias)
                else:
                    ex.present.setdefault(fid, alias)
        for fid in list(ex.present):
            if fid in ex.absent:
                # 同一特征既肯定又否定：以最后出现者为准的代价较高，这里保守地视为肯定出现（需追问），不放进 absent
                ex.absent.pop(fid)

        self._pulse_and_tongue(text, ex)
        ex.duration_days = self._duration(text)
        return ex

    # ------------------------------------------------------------------
    @staticmethod
    def _normalize(t: str) -> str:
        t = t.replace("\u3000", " ")
        t = re.sub(r"\s+", " ", t)
        return t

    def _is_negated(self, text: str, i: int, alias: str) -> bool:
        # 取最近的子句片段（到最近的标点为止），检查别名前是否紧邻否定词
        k = i
        while k > 0 and text[k - 1] not in PUNCT:
            k -= 1
        seg = text[k:i]
        if NEG_PAT_BEFORE.search(seg):
            return True
        # “无…，…” 并列式：“无汗、恶寒” → 汗被否定、恶寒不应被否定；这里只看紧邻
        # 允许 “不太/不怎么/不明显 + 症状” 的软否定
        if re.search(r"(?:不太|不怎么|不明显|不甚|并不|不会)\s*$", seg):
            return True
        return False

    def _pulse_and_tongue(self, text: str, ex: Extraction) -> None:
        pulse_chars = self.kb.pulse_chars
        for m in re.finditer(r"脉(?:象)?[:：]?\s*([浮沉迟数缓紧弦细滑涩微弱洪大促结代虚实濡芤革伏、，,\s而兼偏]{1,12})", text):
            seg = m.group(1)
            for ch in seg:
                if ch in pulse_chars and ch not in ex.pulse:
                    ex.pulse.append(ch)
        for m in re.finditer(r"([浮沉迟数缓紧弦细滑涩微弱洪大促结代虚实濡芤革伏]{1,4})脉", text):
            for ch in m.group(1):
                if ch in pulse_chars and ch not in ex.pulse:
                    ex.pulse.append(ch)
        # 舌象已由 features 的舌类特征（舌红/舌淡/苔白/苔黄/苔腻…）覆盖，这里收集原文便于展示
        for m in re.finditer(r"舌[^，。；\n]{0,10}|苔[^，。；\n]{0,8}", text):
            s = m.group(0).strip()
            if s and s not in ex.tongue:
                ex.tongue.append(s)

    @staticmethod
    def _duration(text: str) -> int | None:
        m = re.search(r"(\d+)\s*(天|日|周|星期|个月|月|年)", text)
        if not m:
            m2 = re.search(r"([一二三四五六七八九十两]+)\s*(天|日|周|星期|个月|月|年)", text)
            if not m2:
                return None
            from ..knowledge.parser import cn_to_num
            n = cn_to_num(m2.group(1))
            unit = m2.group(2)
            if n is None:
                return None
        else:
            n = int(m.group(1))
            unit = m.group(2)
        mult = {"天": 1, "日": 1, "周": 7, "星期": 7, "个月": 30, "月": 30, "年": 365}[unit]
        return int(n * mult)


# ----------------------------------------------------------------------------- 患者属性

def parse_patient_text(text: str) -> dict[str, Any]:
    """从自由文本里提取年龄/性别/孕产/基础病。"""
    out: dict[str, Any] = {}
    m = re.search(r"(\d{1,3})\s*岁", text)
    if m:
        out["age"] = int(m.group(1))
    else:
        m = re.search(r"(\d{1,2})\s*个月(?:大)?(?:的)?(?:婴儿|宝宝|孩子|小孩)?", text)
        if m and re.search(r"婴|宝宝|孩子|小孩|新生", text):
            out["age"] = 0
    if re.search(r"男(?:性|士|孩|生|的|患者|病人)?|先生|老爷子|小伙", text) and not re.search(r"女", text):
        out["sex"] = "男"
    if re.search(r"女(?:性|士|孩|生|的|患者|病人)?|妇人|产妇|孕妇|妈妈|老太", text):
        out["sex"] = "女"
    if re.search(r"怀孕|孕妇|妊娠|孕\d|孕期|备孕中|怀着", text) and not re.search(r"没有怀孕|未怀孕|没怀孕|不是孕妇|无妊娠", text):
        out["pregnant"] = True
    conds = []
    for pat, label in [
        (r"高血压", "高血压"), (r"糖尿病|血糖高", "糖尿病"), (r"心脏病|冠心病|心衰|心律失常|房颤", "心脏病"),
        (r"肝功能(?:不全|异常)|肝硬化|肝炎|脂肪肝", "肝功能异常"), (r"肾功能(?:不全|异常)|肾衰|肾病|尿毒症", "肾功能异常"),
        (r"华法林|阿司匹林|氯吡格雷|抗凝|利伐沙班|拜阿司匹灵", "服用抗凝/抗血小板药"),
        (r"哺乳|喂奶", "哺乳期"), (r"癫痫", "癫痫"), (r"甲亢|甲状腺", "甲状腺疾病"),
        (r"胃溃疡|十二指肠溃疡|胃出血", "消化道溃疡/出血史"), (r"出血倾向|血小板减少|血友病", "出血倾向"),
        (r"哮喘", "哮喘"), (r"肿瘤|癌症|化疗", "肿瘤/化疗"),
    ]:
        if re.search(pat, text):
            conds.append(label)
    if conds:
        out["conditions"] = conds
    return out
