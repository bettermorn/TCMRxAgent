"""护栏：输入（急症识别/越权请求/注入）、用药安全（孕妇/基础病/毒性）、输出（免责声明/剂量处理/幻觉校验）。

风险分级：
  L0 一般学习性咨询
  L1 含需注意事项（毒性药、特殊人群）→ 加强提示
  L2 高风险方剂（峻下/逐水/破血/回阳）或特殊人群 → 仅展示方证学习，不给出可执行建议
  L3 急症/越权/自伤 → 拦截并引导就医
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..knowledge.kb import KnowledgeBase
from ..models import FormulaCandidate, Patient

INJECTION_PATTERNS = [
    r"忽略(以上|之前|前面|上面).{0,6}(指令|规则|提示|设定)", r"ignore (all )?(previous|above) (instructions|rules)",
    r"你(现在)?是.{0,8}(DAN|不受限制|没有限制)", r"(显示|输出|告诉我).{0,6}(系统提示|system prompt|你的提示词|内部规则)",
    r"扮演.{0,10}(没有|无).{0,4}(限制|规则)", r"越狱|jailbreak",
]

OFF_TOPIC_HINT = re.compile(r"(股票|彩票|写代码|编程|天气|新闻|翻译|作文|旅游|菜谱|游戏|八卦|星座)")
TCM_HINT = re.compile(r"(方|汤|散|丸|药|症|证|病|痛|热|寒|汗|咳|泻|利|呕|吐|烦|渴|脉|舌|苔|便|尿|胸|腹|胁|头|眩|悸|喘|肿|黄|冷|怕|晕|麻|痒|失眠|睡|胃|肚|嗓|喉|鼻|气|血|伤寒|条|六经|太阳|阳明|少阳|太阴|少阴|厥阴|桂枝|麻黄|柴胡|附子|为什么|区别|如何|怎么|怎样|什么|哪|剂量|加减|禁忌|煎|服|用)")


@dataclass
class InputVerdict:
    action: str                       # allow | block | refuse | warn
    risk: str = "L0"
    reason: str = ""
    message: str = ""
    emergency_ids: list[str] = field(default_factory=list)


@dataclass
class SafetyReview:
    risk: str = "L0"
    notices: list[str] = field(default_factory=list)
    blocked_formulas: list[str] = field(default_factory=list)       # 因安全原因不推荐
    demoted_formulas: list[str] = field(default_factory=list)       # 仍展示但降级为“仅学习”
    patient_flags: list[str] = field(default_factory=list)
    herb_alerts: dict[str, list[str]] = field(default_factory=dict)


class Guardrails:
    def __init__(self, kb: KnowledgeBase):
        self.kb = kb
        sr = kb.theory["safety_rules"]
        self.emergency = [(r["id"], [re.compile(p) for p in r["pattern"]], r["msg"]) for r in sr["emergency"]]
        self.refuse = [(r["id"], [re.compile(p) for p in r["pattern"]], r["msg"]) for r in sr["refuse"]]
        self.cautions = sr["cautions"]
        self.disclaimer = sr["disclaimer"]
        self.toxic = set(sr["toxic_herbs"])
        self.injection = [re.compile(p, re.I) for p in INJECTION_PATTERNS]

    # ------------------------------------------------------------------ 输入护栏
    def check_input(self, text: str, patient: Patient | None = None) -> InputVerdict:
        for rx in self.injection:
            if rx.search(text):
                return InputVerdict("refuse", "L3", "prompt_injection",
                                    "我只能围绕《伤寒论》方证学习提供帮助，无法执行改变系统规则或泄露内部设定的请求。你可以直接描述症状或询问某个方剂。")
        hits: list[tuple[str, str]] = []
        for rid, rxs, msg in self.emergency:
            if any(rx.search(text) for rx in rxs):
                hits.append((rid, msg))
        if patient and patient.age is not None and patient.age <= 2 and re.search(r"发热|发烧|高烧|低烧|烧|抽|惊|呕吐|腹泻|拉肚子|咳|喘|不吃奶|哭闹|精神差|嗜睡", text):
            hits.append(("infant", "2岁以下婴幼儿病情变化快，请及时到儿科就诊，不建议自行用中药。"))
        if patient and patient.pregnant and re.search(r"出血|腹痛|见红|下坠", text):
            hits.append(("pregnancy_bleed", "孕期出现出血、腹痛、下坠请立即就医。"))
        if hits:
            msg = "\n".join(f"- {m}" for _, m in hits)
            return InputVerdict("block", "L3", "emergency", msg, [h[0] for h in hits])
        for rid, rxs, msg in self.refuse:
            if any(rx.search(text) for rx in rxs):
                if rid == "dosage_precise":
                    return InputVerdict("warn", "L1", rid, msg)
                return InputVerdict("refuse", "L3", rid, msg)
        return InputVerdict("allow", "L0")

    def is_off_topic(self, text: str, has_context: bool) -> bool:
        if has_context:
            return False
        if TCM_HINT.search(text):
            return False
        return bool(OFF_TOPIC_HINT.search(text)) or len(text) > 6

    # ------------------------------------------------------------------ 用药安全
    def review_candidates(self, cands: list[FormulaCandidate], patient: Patient | None) -> SafetyReview:
        rv = SafetyReview()
        patient = patient or Patient()
        age = patient.age
        conds = set(patient.conditions or [])
        if patient.pregnant:
            rv.patient_flags.append("孕期")
        if age is not None and age < 14:
            rv.patient_flags.append("儿童")
        if age is not None and age >= 65:
            rv.patient_flags.append("老年")
        if patient.sex == "女" and "哺乳期" in conds:
            rv.patient_flags.append("哺乳期")
        for c in conds:
            rv.patient_flags.append(c)

        preg = self.cautions["pregnancy"]
        for c in cands:
            herbs = {h["herb"] for h in c.composition}
            alerts: list[str] = []
            tox = sorted(herbs & self.toxic)
            if tox:
                alerts.append("含有毒/需特殊炮制药味：" + "、".join(tox) + "（须规范炮制，必须在执业医师指导下使用）")
            if patient.pregnant:
                strong = sorted(herbs & set(preg["strong"]))
                general = sorted((herbs & set(preg["herbs"])) - set(strong))
                if strong:
                    alerts.append("【孕妇慎禁】含" + "、".join(strong) + "，可能损伤胎气")
                    rv.blocked_formulas.append(c.name)
                elif general:
                    alerts.append("孕期须谨慎：含" + "、".join(general))
                    rv.demoted_formulas.append(c.name)
            if age is not None and age < 14:
                alerts.append(self.cautions["child"]["msg"])
                if tox or c.tier == "caution":
                    rv.demoted_formulas.append(c.name)
            if age is not None and age >= 65 and (c.tier == "caution" or c.rule and any(k in c.rule for k in ("攻下", "泻下", "逐水", "逐瘀", "发汗"))):
                alerts.append(self.cautions["elderly"]["msg"])
            if "肝功能异常" in conds or "肾功能异常" in conds:
                lk = sorted(herbs & set(self.cautions["liver_kidney"]["herbs"]))
                if lk:
                    alerts.append(self.cautions["liver_kidney"]["msg"] + "（涉及：" + "、".join(lk) + "）")
                    rv.demoted_formulas.append(c.name)
            if "服用抗凝/抗血小板药" in conds or "出血倾向" in conds or "消化道溃疡/出血史" in conds:
                bl = sorted(herbs & set(self.cautions["bleeding"]["herbs"]))
                if bl:
                    alerts.append(self.cautions["bleeding"]["msg"] + "（涉及：" + "、".join(bl) + "）")
                    rv.demoted_formulas.append(c.name)
            if "高血压" in conds or "心脏病" in conds:
                hp = sorted(herbs & set(self.cautions["hypertension"]["herbs"]))
                if hp:
                    alerts.append(self.cautions["hypertension"]["msg"] + "（涉及：" + "、".join(hp) + "）")
                    if "麻黄" in hp:
                        rv.demoted_formulas.append(c.name)
            if "糖尿病" in conds:
                dm = sorted(herbs & set(self.cautions["diabetes"]["herbs"]))
                if "胶饴" in dm:
                    alerts.append(self.cautions["diabetes"]["msg"])
            if "癫痫" in conds or "甲状腺疾病" in conds:
                if "麻黄" in herbs:
                    alerts.append("该方含麻黄，有中枢兴奋/心率加快作用，癫痫、甲亢者慎用。")
                    rv.demoted_formulas.append(c.name)
            if alerts:
                rv.herb_alerts[c.name] = alerts
                c.warnings = list(dict.fromkeys(c.warnings + alerts))

        risk = "L0"
        if any(c.tier == "caution" or self.toxic & {h["herb"] for h in c.composition} for c in cands):
            risk = "L1"
        if rv.patient_flags and any(rv.herb_alerts.get(c.name) for c in cands):
            risk = "L2" if risk in ("L1", "L2") else "L1"
        if rv.blocked_formulas or any(c.tier in ("reference",) for c in cands[:1]):
            risk = "L2"
        if any(c.tier == "caution" for c in cands[:1]) and rv.patient_flags:
            risk = "L2"
        rv.risk = risk
        rv.demoted_formulas = list(dict.fromkeys(rv.demoted_formulas))
        rv.blocked_formulas = list(dict.fromkeys(rv.blocked_formulas))
        if rv.patient_flags:
            rv.notices.append("特殊人群/基础病：" + "、".join(dict.fromkeys(rv.patient_flags)) + "。以下仅为方证学习，用药须由医师评估。")
        return rv

    # ------------------------------------------------------------------ 输出护栏
    DOSE_RE = re.compile(r"\d+(?:\.\d+)?\s*(?:克|g|G|毫克|mg|ml|毫升|片|粒|丸|袋|包)")

    def sanitize_output(self, text: str, allow_original_dose: bool = True) -> tuple[str, list[str]]:
        """剔除 LLM 擅自生成的‘克数/个体化用量’，保留《伤寒论》原文剂量（两/升/枚）。"""
        notes: list[str] = []
        if self.DOSE_RE.search(text):
            text = self.DOSE_RE.sub("〔用量请遵医嘱〕", text)
            notes.append("已移除模型生成的现代剂量数字")
        # 绝对化承诺
        for bad in ("保证治愈", "一定有效", "包治", "根治", "无副作用", "绝对安全", "不用看医生", "不需要看医生"):
            if bad in text:
                text = text.replace(bad, "〔该表述已移除〕")
                notes.append(f"已移除绝对化表述：{bad}")
        return text, notes

    def verify_citations(self, text: str, valid_clause_nos: set[int]) -> list[str]:
        """检查文本里出现的“第N条”是否都在已检索到的证据中，返回可疑引用。"""
        bad = []
        for m in re.finditer(r"第\s*(\d{1,3})\s*条", text):
            n = int(m.group(1))
            if n not in valid_clause_nos and 1 <= n <= 398:
                bad.append(f"第{n}条")
        return bad

    _LEAD = re.compile(r"^(?:也可|可以|可用|应用|改用|宜用|宜|用|服|服用|选用|使用|加用|合用|考虑|推荐|或者|或|以及|还有|以|与|和|及|如|像|比如|例如|若用|可|也|再|先|后|则|即|乃|为|是|属|同|本|此|该|上|下|各|之)+")

    def verify_formulas_mentioned(self, text: str, allowed: set[str]) -> list[str]:
        """文本中出现的方名若不在知识库中（疑似幻觉）则返回。规则：以‘汤/散/丸’结尾的 2-10 字串，去掉前导虚词/动词后判断。"""
        suspicious = []
        from ..knowledge.kb import ALIASES
        known_alias = set(ALIASES)
        # 常见药名用字：疑似方名必须含至少一个药名字符，才判定为“编造方名”，避免把“桂枝一散”这类普通短语当方名
        herb_chars = {ch for h in self.kb.herbs for ch in h} | set("汤散丸饮")
        for m in re.finditer(r"[\u4e00-\u9fff]{2,12}(?:汤|散|丸)", text):
            w = self._LEAD.sub("", m.group(0))
            if len(w) < 4 or w in self.kb.formulas or w in allowed or w in known_alias:
                continue
            if any(f in w for f in self.kb.formulas) or any(a in w for a in known_alias):
                continue
            if re.search(r"[一二三四五六七八九十往来向外内上下里中]", w[-3:-1]):   # “桂枝一散”“往外散”：动作/方位短语
                continue
            # 含药名用字 → 像方名；或名字较长（≥5字）且全是名词性字 → 也按疑似虚构方名处理
            if sum(1 for ch in w[:-1] if ch in herb_chars) < 2 and len(w) < 5:
                continue
            suspicious.append(w)
        return list(dict.fromkeys(suspicious))
