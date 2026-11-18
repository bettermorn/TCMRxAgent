"""规划器：意图识别 + 任务拆解。

默认规则规划（确定、可测试、零成本）；开启 PLANNER_MODE=llm 时先让 LLM 规划，
校验后（只允许白名单工具）采用；失败回退规则。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..knowledge.kb import KnowledgeBase
from .extractor import Extraction, SymptomExtractor
from .memory import SessionState

INTENTS = ("recommend", "explain", "compare", "modify", "herb", "safety", "source", "followup", "greeting", "meta", "out_of_scope")

RX_COMPARE = re.compile(r"(区别|不同|对比|比较|鉴别|有什么差别|和.{1,10}(?:相比|比)|vs|还是|怎么选|如何选|分别)")
RX_MODIFY = re.compile(r"(加减|加味|化裁|加什么|减什么|去掉|去.{1,4}加|加上|兼.{1,6}怎么办|若.{1,8}(?:加|去)|变通|随症)")
RX_HERB = re.compile(r"(君药|臣药|佐药|使药|方义|药味|这味药|每味药|各味药|每个药|药物作用|为什么用.{1,4}(?:药|姜|枣|草|枝|芍|黄|参|术|苓|夏|胡|附)|作用是什么|有什么作用|药的作用|药的功效|功效)")
RX_SAFETY = re.compile(r"(禁忌|忌用|不能用|不可用|慎用|副作用|毒性|孕妇|怀孕|儿童|小孩|老人|哺乳|注意事项|能不能|可以吃吗|可以用吗|安全吗|风险)")
RX_SOURCE = re.compile(r"(出处|原文|条文|哪一条|第\s*\d+\s*条|哪篇|原著|经典|古籍|记载|宋本|仲景怎么说|书里)")
RX_EXPLAIN = re.compile(r"(为什么|为何|原因|理由|依据|怎么理解|怎么用|如何用|什么证|方证|适用|主治|病机|治法|机理|原理|讲讲|介绍|解释|说说|煎服|怎么煎|怎么服|服法|用法)")
RX_RECOMMEND = re.compile(r"(开方|开个方|开个药|开药|开什么方|用什么方|什么方|哪个方|哪首方|推荐|给.{0,4}方|症状|怎么治|如何治|治疗|方子|处方|吃什么药|用什么药|辨证|诊断|帮我看|分析|看病|看看)")
RX_GREET = re.compile(r"^\s*(你好|您好|hi|hello|嗨|在吗|谢谢|多谢|感谢|再见|拜拜|早上好|晚上好)\W*$", re.I)
RX_META = re.compile(r"(你是谁|你能做什么|怎么用你|你有什么功能|使用说明|帮助|你可以|介绍一下你)")
RX_RESET = re.compile(r"(重新开始|清空|新的病人|换一个病人|重来|新病例)")
RX_PRON = re.compile(r"(它|这个方|该方|此方|这方子|这个方子|刚才(?:那|的)?方|上面(?:那|的)?方|这味|那味|这首|那首)")


@dataclass
class Plan:
    intent: str
    formulas: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    reset: bool = False
    note: str = ""


class Planner:
    def __init__(self, kb: KnowledgeBase, extractor: SymptomExtractor):
        self.kb = kb
        self.extractor = extractor

    def plan(self, question: str, st: SessionState, new_ex: Extraction) -> Plan:
        q = question.strip()
        mentioned = self.kb.mentioned_formulas(q)
        reset = bool(RX_RESET.search(q))
        n_sx = len(new_ex.present) + len(new_ex.absent) + len(new_ex.pulse)

        if RX_GREET.match(q):
            return Plan("greeting", steps=["respond"])
        if RX_META.search(q) and n_sx == 0 and not mentioned:
            return Plan("meta", steps=["respond"])

        # 代词指代：补全焦点方剂
        formulas = list(mentioned)
        if not formulas and st.focus_formula and (RX_PRON.search(q) or n_sx == 0):
            formulas = [st.focus_formula]

        has_ctx = bool(st.focus_formula or st.extraction.present)

        if reset:
            return Plan("followup", formulas=[], steps=["respond"], reset=True, note="重置会话")

        # 直接问“第N条”
        if re.search(r"第\s*\d{1,3}\s*条", q) and not formulas:
            return Plan("source", steps=["clauses", "retrieve"])

        # 比较
        if RX_COMPARE.search(q) and (len(formulas) >= 2 or (len(formulas) == 1 and st.last_candidates)):
            if len(formulas) == 1 and st.last_candidates:
                other = next((c for c in st.last_candidates if c != formulas[0]), None)
                if other:
                    formulas.append(other)
            return Plan("compare", formulas=formulas[:3], steps=["compare", "retrieve", "clauses", "safety_review"])
        if RX_COMPARE.search(q) and not formulas and len(st.last_candidates) >= 2:
            return Plan("compare", formulas=st.last_candidates[:3], steps=["compare", "retrieve", "clauses", "safety_review"])

        # 方剂相关的专项问题
        if formulas:
            if RX_MODIFY.search(q):
                return Plan("modify", formulas=formulas[:1], steps=["modifications", "kg_expand", "retrieve", "clauses", "safety_review"])
            if RX_SAFETY.search(q):
                return Plan("safety", formulas=formulas[:1], steps=["safety_review", "clauses", "retrieve"])
            if RX_SOURCE.search(q):
                return Plan("source", formulas=formulas[:1], steps=["clauses", "retrieve", "safety_review"])
            if RX_HERB.search(q) and not RX_EXPLAIN.search(q.replace("为什么用", "")):
                return Plan("herb", formulas=formulas[:1], steps=["herb_info", "retrieve", "clauses", "safety_review"])
            if n_sx >= 2 and RX_RECOMMEND.search(q):
                return Plan("recommend", formulas=formulas[:1],
                            steps=["extract_symptoms", "rank_formulas", "kg_expand", "retrieve", "clauses", "safety_review"])
            if RX_EXPLAIN.search(q) or RX_HERB.search(q) or n_sx == 0 or has_ctx:
                intent = "followup" if (st.focus_formula and not mentioned) else "explain"
                return Plan(intent, formulas=formulas[:1],
                            steps=["explain_formula", "kg_expand", "retrieve", "clauses", "safety_review"])

        # 无方剂名：以症状为主
        if n_sx >= 1 or RX_RECOMMEND.search(q) or st.extraction.present:
            if n_sx == 0 and not st.extraction.present:
                return Plan("recommend", steps=["ask_more"], note="尚未获得症状")
            return Plan("recommend", steps=["extract_symptoms", "rank_formulas", "kg_expand", "retrieve", "clauses", "safety_review"])

        if RX_SOURCE.search(q) or RX_EXPLAIN.search(q) or RX_HERB.search(q):
            return Plan("explain", steps=["retrieve", "respond"], note="无明确方剂，做开放检索")
        return Plan("out_of_scope", steps=["respond"])
