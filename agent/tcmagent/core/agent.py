"""TCMRx Agent 主循环。

流程：
  护栏(输入) → 记忆加载 → 症状抽取 → 规划(意图/任务拆解) → 逐步调用工具(带轨迹)
  → 安全审查 → 回答合成(模板，可选 LLM 润色) → 输出护栏 → 记忆更新 → 审计
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Callable, Iterator

from ..config import get_settings
from ..knowledge.kb import KnowledgeBase, get_kb
from ..models import AgentReply, AskRequest, Evidence, FormulaCandidate, Patient, TraceStep
from . import audit, composer, kg, websearch
from .extractor import Extraction, SymptomExtractor, parse_patient_text
from .guardrails import Guardrails
from .llm import SYSTEM_PROMPT, LLMClient
from .memory import Memory, SessionState, hash_user, scrub
from .planner import Plan, Planner
from .rag import Retriever
from .syndrome import SyndromeEngine
from .tools import ToolRegistry

log = logging.getLogger("tcmagent.agent")


class TCMAgent:
    def __init__(self, kb: KnowledgeBase | None = None):
        self.kb = kb or get_kb()
        self.settings = get_settings()
        self.extractor = SymptomExtractor(self.kb)
        self.engine = SyndromeEngine(self.kb)
        self.retriever = Retriever(self.kb)
        self.guard = Guardrails(self.kb)
        self.memory = Memory()
        self.planner = Planner(self.kb, self.extractor)
        self.llm = LLMClient()
        self.tools = ToolRegistry()
        self._register_tools()

    # ------------------------------------------------------------------ 工具
    def _register_tools(self) -> None:
        T = self.tools

        @T.register("extract_symptoms", "从自然语言中抽取症状/脉舌（含否定词识别）", {"text": "str"})
        def _extract(text: str) -> Extraction:
            return self.extractor.extract(text)

        @T.register("rank_formulas", "基于方证画像对候选方剂进行可解释打分排序", {"extraction": "Extraction", "top_k": "int"})
        def _rank(extraction: Extraction, top_k: int = 5, pregnant: bool | None = None):
            return self.engine.rank(extraction, pregnant=pregnant, top_k=top_k)

        @T.register("kg_expand", "知识图谱：方族推导/变方/鉴别/同族方剂", {"formula": "str"})
        def _kg(formula: str) -> dict[str, Any]:
            return {
                "derivations": kg.derivations(formula), "children": kg.derived_children(formula),
                "contrasts": kg.contrasts(formula), "modifications": kg.modifications(formula),
                "siblings": kg.family_siblings(formula),
            }

        @T.register("retrieve", "RAG 混合检索（pgvector + 关键词 + RRF 重排）", {"query": "str", "k": "int"})
        def _retrieve(query: str, k: int = 6, boost: list[str] | None = None) -> list[Evidence]:
            return self.retriever.hybrid(query, k=k, boost_formulas=boost or [])

        @T.register("clauses", "按条号取《伤寒论》原文", {"nos": "list[int]"})
        def _clauses(nos: list[int], limit: int = 4) -> list[Evidence]:
            return self.retriever.clause_evidence(nos, limit=limit)

        @T.register("safety_review", "用药安全审查（孕妇/儿童/基础病/毒性）", {"candidates": "list", "patient": "Patient"})
        def _safety(candidates: list[FormulaCandidate], patient: Patient | None):
            return self.guard.review_candidates(candidates, patient)

        @T.register("herb_info", "药物性味功效与禁忌", {"herb": "str"})
        def _herb(herb: str) -> dict[str, Any]:
            return self.kb.herbs.get(herb, {})

        @T.register("web_search", "DeepSeek 联网检索（仅补充参考，不参与辨证打分）", {"query": "str"})
        def _web(query: str, ori_question: str = "") -> list[Evidence]:
            return websearch.search_evidence(query, ori_question=ori_question)

    # ------------------------------------------------------------------ 辅助
    def _candidate_for(self, name: str, ex: Extraction | None = None) -> FormulaCandidate | None:
        f = self.kb.formulas.get(name)
        if not f:
            return None
        d = self.engine.score_formula(name, ex or Extraction())
        if d is None:
            from .syndrome import ScoreDetail
            d = ScoreDetail(name, 0, 1, [], [], [], [])
        conf = max(d.raw, 0) / d.max_possible if d.max_possible else 0
        c = self.engine.candidate(d, conf)
        self._enrich(c)
        return c

    def _enrich(self, c: FormulaCandidate) -> None:
        f = self.kb.formulas[c.name]
        prof = f.get("profile", {})
        nos = prof.get("kc") or f.get("clause_nos", [])
        # 主治条文：优先画像里的关键条文，保证“有据可查”
        seen = []
        for n in list(nos) + f.get("clause_nos", []):
            if n in self.kb.clauses and n not in seen:
                seen.append(n)
        c.clauses = [{"no": n, "channel": self.kb.clauses[n]["channel"], "text": self.kb.clauses[n].get("head") or self.kb.clauses[n]["text"]}
                     for n in seen[:5]]
        try:
            ct = kg.contrasts(c.name)
            by_title: dict[str, dict] = {}
            for x in ct:
                by_title.setdefault(x["title"], x)
            c.differentials = list(by_title.values())[:3]
            c.modifications = kg.modifications(c.name)
        except Exception:  # noqa: BLE001 — 图谱不可用不影响主流程
            pass

    def _follow_ups(self, cands: list[FormulaCandidate], ex: Extraction, st: SessionState, limit: int = 4) -> list[str]:
        """追问设计：优先问『能区分前两名候选』的特征，其次问候选核心但缺失的特征。"""
        asked = set(st.asked)
        known = set(ex.present) | set(ex.absent)
        scores: dict[str, float] = {}
        top = cands[:3]
        for rank, c in enumerate(top):
            prof = self.kb.formulas[c.name].get("profile", {})
            for key, w in (prof.get("core") or {}).items():
                fid = key.lstrip("!")
                if fid in known or fid in asked or fid not in self.kb.features:
                    continue
                # 区分度：只在部分候选里出现的特征更有价值
                scores[fid] = scores.get(fid, 0) + w * (1.0 if rank == 0 else 0.7)
        # 区分度加权：在所有 top 里都出现的特征降权
        presence: dict[str, int] = {}
        for c in top:
            prof = self.kb.formulas[c.name].get("profile", {})
            for key in (prof.get("core") or {}):
                presence[key.lstrip("!")] = presence.get(key.lstrip("!"), 0) + 1
        for fid in list(scores):
            if presence.get(fid, 1) == len(top) and len(top) > 1:
                scores[fid] *= 0.5
        ordered = sorted(scores, key=lambda x: -scores[x])
        qs = []
        for fid in ordered[:limit]:
            q = self.kb.features[fid].get("q")
            if q:
                qs.append(q)
                st.asked.append(fid)
        if not ex.pulse and len(qs) < limit:
            qs.append("如果知道脉象（浮/沉/迟/数/弦/细/滑等）请告知；初学者也可描述为『脉搏快慢、有力无力』。")
        if not any(k.startswith(("舌", "苔")) for k in ex.present) and len(qs) < limit:
            qs.append("舌象如何？（舌质红/淡、舌苔白/黄/厚腻/干燥）")
        return qs[:limit]

    def _merge_patient(self, st: SessionState, patient: Patient | None, text: str) -> Patient:
        p = dict(st.patient)
        if patient:
            for k, v in patient.model_dump().items():
                if v not in (None, "", [], "未知"):
                    p[k] = v
        parsed = parse_patient_text(text)
        for k, v in parsed.items():
            if k == "conditions":
                p["conditions"] = sorted(set(p.get("conditions", [])) | set(v))
            else:
                p[k] = v
        st.patient = p
        return Patient(**{k: v for k, v in p.items() if k in Patient.model_fields})

    # ------------------------------------------------------------------ 主入口
    def ask(self, req: AskRequest, on_event: Callable[[dict[str, Any]], None] | None = None) -> AgentReply:
        t_start = time.time()
        trace: list[TraceStep] = []
        user_hash = hash_user(req.user_id)

        def emit(ev: dict[str, Any]) -> None:
            if on_event:
                on_event(ev)

        # ---- 1. 记忆加载
        st = self.memory.load(req.session_id, req.user_id)
        patient = self._merge_patient(st, req.patient, req.question)
        trace.append(TraceStep(step="加载记忆", tool="memory.load", summary=f"会话{st.session_id}，已累计{st.turn_count}轮；已知症状{len(st.extraction.present)}个"))
        emit({"type": "trace", "step": trace[-1].model_dump()})

        # ---- 2. 输入护栏
        t0 = time.time()
        verdict = self.guard.check_input(req.question, patient)
        trace.append(TraceStep(step="输入护栏", tool="guardrails.check_input", ms=int((time.time() - t0) * 1000),
                               summary=f"{verdict.action} / {verdict.risk}" + (f" / {verdict.reason}" if verdict.reason else "")))
        emit({"type": "trace", "step": trace[-1].model_dump()})
        self.memory.add_turn(st.session_id, "user", req.question, {"user_hash": user_hash})
        if verdict.action in ("block", "refuse"):
            return self._blocked_reply(st, req, verdict, trace)

        # ---- 3. 抽取
        new_ex = self.tools.call("extract_symptoms", trace, "症状抽取",
                                 lambda e: f"肯定{len(e.present)}项、否定{len(e.absent)}项、脉{''.join(e.pulse) or '无'}", text=req.question)
        emit({"type": "trace", "step": trace[-1].model_dump()})

        # ---- 4. 规划
        plan = self.planner.plan(req.question, st, new_ex)
        if self.settings.planner_mode == "llm" and self.llm.enabled:
            lp = self.llm.plan(req.question, st.summary)
            if lp and lp.get("intent") in ("recommend", "explain", "compare", "modify", "herb", "safety", "source", "followup"):
                allowed = set(self.tools.names()) | {"compare", "modifications", "explain_formula", "ask_more", "respond"}
                steps = [s for s in lp.get("steps", []) if s in allowed]
                if steps:
                    fl = [f for f in (lp.get("formulas") or []) if f in self.kb.formulas] or plan.formulas
                    plan = Plan(lp["intent"], fl, steps, note="llm-plan")
        trace.append(TraceStep(step="任务拆解", tool="planner", summary=f"意图={plan.intent}；子任务：{' → '.join(plan.steps)}" + (f"；方剂：{'、'.join(plan.formulas)}" if plan.formulas else ""),
                               detail={"intent": plan.intent, "steps": plan.steps, "formulas": plan.formulas}))
        emit({"type": "trace", "step": trace[-1].model_dump()})

        if plan.reset:
            self.memory.reset(st.session_id)
            st = SessionState(session_id=st.session_id, user_hash=user_hash)
            reply = AgentReply(session_id=st.session_id, intent="followup",
                               answer="好的，已清空本次会话的病例信息。请描述新的症状或提出新的问题。",
                               disclaimer=self.guard.disclaimer, trace=trace)
            self.memory.save(st)
            return reply

        # ---- 5. 合并记忆中的症状
        if plan.intent in ("recommend",):
            st.extraction.merge(new_ex)
        elif new_ex.present or new_ex.absent:
            st.extraction.merge(new_ex)

        # ---- 6. 按意图执行
        handler = {
            "recommend": self._do_recommend, "explain": self._do_explain, "followup": self._do_explain,
            "compare": self._do_compare, "modify": self._do_modify, "herb": self._do_herb,
            "safety": self._do_safety, "source": self._do_source,
        }.get(plan.intent)
        if plan.intent in ("greeting", "meta", "out_of_scope") or handler is None:
            return self._simple_reply(st, req, plan, trace)
        reply = handler(st, req, plan, patient, trace, emit)

        # ---- 6.5 联网补充（DeepSeek Search/Fetch；仅作参考证据）
        self._augment_with_web(reply, plan, trace, emit)

        # ---- 7. 输出护栏 + 可选 LLM 润色
        reply = self._finalize(reply, st, req, plan, trace)

        # ---- 8. 记忆与审计
        st.turn_count += 1
        st.last_intent = plan.intent
        top_names = [c.name for c in reply.candidates]
        if top_names:
            st.last_candidates = top_names
        if reply.focus_formula:
            st.focus_formula = reply.focus_formula
        self.memory.update_summary(st, req.question, plan.intent, top_names)
        self.memory.save(st)
        reply.turn_id = self.memory.add_turn(st.session_id, "assistant", reply.answer, {
            "intent": plan.intent, "risk": reply.risk, "candidates": top_names, "focus": reply.focus_formula})
        if plan.intent == "recommend" and top_names and not reply.need_more_info:
            try:
                self.memory.remember_episode(st, top_names[:3], req.question)
            except Exception:  # noqa: BLE001
                log.exception("remember_episode failed")
        audit.log("ask", user_hash, st.session_id, {
            "intent": plan.intent, "risk": reply.risk, "blocked": reply.blocked, "candidates": top_names[:3],
            "llm_used": reply.llm_used, "latency_ms": int((time.time() - t_start) * 1000),
            "n_present": len(st.extraction.present)})
        reply.trace = trace
        return reply

    # ------------------------------------------------------------------ 各意图
    def _do_recommend(self, st: SessionState, req: AskRequest, plan: Plan, patient: Patient, trace: list[TraceStep], emit) -> AgentReply:
        ex = st.extraction
        n_ev = len(ex.present) + len(ex.absent) + len(ex.pulse)
        # 只给出明确方剂名的“验证”场景：把该方放在首位
        if plan.steps == ["ask_more"] or n_ev == 0:
            qs = ["请先描述主要症状：怕冷还是怕热？有汗还是无汗？口渴吗？",
                  "大小便、食欲、睡眠怎么样？",
                  "有无头痛、身痛、咳喘、腹痛、呕吐或腹泻？",
                  "年龄、性别、是否怀孕、有无基础病（高血压/糖尿病/肝肾功能不全）、是否在服用西药？"]
            return AgentReply(session_id=st.session_id, intent="recommend",
                              answer="要给出有依据的方证分析，我需要先了解症状。你可以像下面这样描述：\n\n"
                                     "> 「发热恶寒，无汗，头痛身痛，气喘，脉浮紧」\n\n请补充：\n" + "\n".join(f"{i}. {q}" for i, q in enumerate(qs, 1)),
                              need_more_info=True, follow_up_questions=qs, disclaimer=self.guard.disclaimer,
                              extracted=ex.to_dict(), suggestions=["发热恶寒，无汗而喘，头痛身痛，脉浮紧", "发热汗出恶风，脉浮缓", "往来寒热，胸胁苦满，口苦，不欲饮食，心烦喜呕"])

        ranked = self.tools.call("rank_formulas", trace, "辨证打分",
                                 lambda r: "候选：" + "、".join(f"{d.name}({c:.0%})" for d, c in r[:3]) if r else "无候选",
                                 extraction=ex, top_k=6, pregnant=patient.pregnant)
        emit({"type": "trace", "step": trace[-1].model_dump()})
        cands = [self.engine.candidate(d, c) for d, c in ranked]

        # 如果用户提到了具体方剂，把它放入候选（验证场景）
        for name in plan.formulas:
            if name not in [c.name for c in cands]:
                cc = self._candidate_for(name, ex)
                if cc:
                    cands.append(cc)

        # 图谱侧补充：多跳（症状→方剂）作为召回补充与一致性校验
        try:
            gh = kg.feature_formulas(list(ex.present))[:5]
            trace.append(TraceStep(step="图谱扩展", tool="kg.feature_formulas", summary="图谱召回：" + "、".join(g["formula"] for g in gh[:4])))
            emit({"type": "trace", "step": trace[-1].model_dump()})
        except Exception:  # noqa: BLE001
            pass

        for c in cands[:4]:
            self._enrich(c)

        # 安全审查
        review = self.tools.call("safety_review", trace, "安全审查",
                                 lambda r: f"风险{r.risk}；" + (f"禁用{len(r.blocked_formulas)}、降级{len(r.demoted_formulas)}" if (r.blocked_formulas or r.demoted_formulas) else "无特殊限制"),
                                 candidates=cands[:4], patient=patient)
        emit({"type": "trace", "step": trace[-1].model_dump()})
        shown = [c for c in cands if c.name not in review.blocked_formulas]
        removed = [c.name for c in cands if c.name in review.blocked_formulas]
        # 低置信度的不展示
        shown = [c for c in shown if c.confidence >= self.settings.min_confidence * 0.8][:self.settings.top_k_formulas]

        sparse = (len(ex.present) + len(ex.absent)) < 3 or not shown or shown[0].confidence < 0.4
        follow = self._follow_ups(shown or cands, ex, st) if (sparse or (len(shown) > 1 and shown[0].confidence - shown[1].confidence < 0.12)) else []
        if not shown:
            follow = follow or ["请补充寒热、汗、口渴、二便、饮食、睡眠及舌脉。"]

        # RAG 证据
        q = "；".join(list(ex.present)[:8]) + " " + " ".join(c.name for c in shown[:2])
        evidence = self.tools.call("retrieve", trace, "RAG检索", lambda r: f"召回{len(r)}段：" + "、".join(e.title or e.source for e in r[:3]),
                                   query=q, k=6, boost=[c.name for c in shown[:3]]) if shown else []
        emit({"type": "trace", "step": trace[-1].model_dump() if shown else {}})
        # 条文证据（来自候选的关键条文）
        clause_ev: list[Evidence] = []
        if shown:
            clause_ev = self.tools.call("clauses", trace, "条文溯源", lambda r: f"取条文{len(r)}条", nos=[x["no"] for x in shown[0].clauses[:3]])
        ev = self._dedupe_evidence(clause_ev + evidence)[:8]

        notices = list(review.notices)
        if removed:
            notices.append("因安全原因，下列方剂未列为推荐：" + "、".join(removed) + "（含孕妇慎禁药味）。")
        if review.demoted_formulas:
            notices.append("以下方剂因与患者情况存在冲突，仅作学习参考：" + "、".join(review.demoted_formulas) + "。")

        answer = composer.render_recommend(shown, self.kb, ex.to_dict(), follow, notices, sparse)
        graph = {}
        if shown:
            try:
                graph = kg.formula_subgraph(shown[0].name)
            except Exception:  # noqa: BLE001
                pass
        suggestions = []
        if shown:
            suggestions = [f"为什么用{shown[0].name}？", f"{shown[0].name}怎么加减？", f"{shown[0].name}有哪些禁忌？"]
            if len(shown) > 1:
                suggestions.append(f"{shown[0].name}和{shown[1].name}有什么区别？")
        return AgentReply(
            session_id=st.session_id, intent="recommend", answer=answer, risk=review.risk, need_more_info=sparse,
            follow_up_questions=follow, extracted=ex.to_dict(), candidates=shown, focus_formula=shown[0].name if shown else None,
            evidence=ev, graph=graph, disclaimer=self.guard.disclaimer, suggestions=suggestions)

    def _resolve_target(self, st: SessionState, plan: Plan) -> str | None:
        return (plan.formulas[0] if plan.formulas else None) or st.focus_formula

    def _need_formula_reply(self, st: SessionState, plan: Plan) -> AgentReply:
        return AgentReply(session_id=st.session_id, intent=plan.intent,
                          answer="你想了解哪一首方剂？请告诉我方名（如“桂枝汤”），或先描述症状让我辨析。",
                          need_more_info=True, disclaimer=self.guard.disclaimer,
                          suggestions=["桂枝汤为什么能治太阳中风？", "小柴胡汤的适应证是什么？", "发热恶寒，无汗而喘，身痛，脉浮紧"])

    def _common_for_formula(self, name: str, st: SessionState, patient: Patient, trace: list[TraceStep], emit, query: str):
        c = self._candidate_for(name, st.extraction)
        assert c is not None
        kgx = self.tools.call("kg_expand", trace, "图谱扩展",
                              lambda r: f"变方{len(r['children'])}、来历{len(r['derivations'])}、鉴别{len(r['contrasts'])}", formula=name)
        emit({"type": "trace", "step": trace[-1].model_dump()})
        review = self.tools.call("safety_review", trace, "安全审查", lambda r: f"风险{r.risk}", candidates=[c], patient=patient)
        emit({"type": "trace", "step": trace[-1].model_dump()})
        evidence = self.tools.call("retrieve", trace, "RAG检索", lambda r: f"召回{len(r)}段", query=query, k=8, boost=[name])
        evidence += self.retriever.hybrid(f"{name} 论述 注解", k=4, doc_types=["book"], must_terms=[name])
        emit({"type": "trace", "step": trace[-1].model_dump()})
        clause_ev = self.retriever.clause_evidence([x["no"] for x in c.clauses[:3]])
        ev = self._dedupe_evidence(clause_ev + evidence)[:8]
        try:
            graph = kg.formula_subgraph(name)
        except Exception:  # noqa: BLE001
            graph = {}
        return c, kgx, review, ev, graph

    def _do_explain(self, st: SessionState, req: AskRequest, plan: Plan, patient: Patient, trace: list[TraceStep], emit) -> AgentReply:
        name = self._resolve_target(st, plan)
        if not name:
            # 无方剂名：走开放检索
            ev = self.tools.call("retrieve", trace, "RAG检索", lambda r: f"召回{len(r)}段", query=req.question, k=6)
            if not ev:
                return self._need_formula_reply(st, plan)
            body = "根据知识库检索到以下相关内容：\n\n" + "\n\n".join(f"- {e.text[:200]}（{e.source}）" for e in ev[:4])
            return AgentReply(session_id=st.session_id, intent=plan.intent, answer=body, evidence=ev, disclaimer=self.guard.disclaimer,
                              suggestions=["桂枝汤和麻黄汤有什么区别？"])
        c, kgx, review, ev, graph = self._common_for_formula(name, st, patient, trace, emit, f"{name} {req.question}")
        notices = list(review.notices)
        # 在已有病例下，说明“为什么这个方适合/不适合当前病人”
        fit = ""
        if st.extraction.present:
            d = self.engine.score_formula(name, st.extraction)
            if d:
                cc = self.engine.candidate(d, max(d.raw, 0) / d.max_possible if d.max_possible else 0)
                lines = _hit_lines_safe(cc)
                if lines:
                    fit = "\n\n**结合当前病例，为什么考虑/是否吻合此方**\n" + "\n".join(lines[:8])
                if cc.conflicts:
                    fit += "\n\n**与当前病例不太吻合之处**：" + "；".join(cc.conflicts[:3])
                if cc.missing:
                    fit += "\n\n**还需确认**：" + "、".join(cc.missing[:4])
        answer = composer.render_explain(c, self.kb, ev, kgx["derivations"], kgx["children"], notices) + fit
        sug = [f"{name}怎么加减？", f"{name}有哪些禁忌？", f"{name}的条文出处？"]
        if c.differentials:
            other = next((o for o in c.differentials[0].get("detail", "").split() if False), None)
            sug.append(c.differentials[0]["title"] + "，怎么区分？")
        return AgentReply(session_id=st.session_id, intent=plan.intent, answer=answer, risk=review.risk, candidates=[c],
                          focus_formula=name, evidence=ev, graph=graph, extracted=st.extraction.to_dict(),
                          disclaimer=self.guard.disclaimer, suggestions=sug)

    def _do_compare(self, st: SessionState, req: AskRequest, plan: Plan, patient: Patient, trace: list[TraceStep], emit) -> AgentReply:
        names = [n for n in plan.formulas if n in self.kb.formulas][:3]
        if len(names) < 2:
            return AgentReply(session_id=st.session_id, intent="compare", answer="请告诉我要比较的两首方剂，例如“桂枝汤和麻黄汤有什么区别？”",
                              need_more_info=True, disclaimer=self.guard.disclaimer)
        cands = [self._candidate_for(n, st.extraction) for n in names]
        cands = [c for c in cands if c]
        review = self.tools.call("safety_review", trace, "安全审查", lambda r: f"风险{r.risk}", candidates=cands, patient=patient)
        contrasts: list[dict[str, Any]] = []
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                contrasts += kg.contrast_between(a, b)
        trace.append(TraceStep(step="图谱鉴别", tool="kg.contrast_between", summary=f"检索到{len(contrasts)}条鉴别要点"))
        emit({"type": "trace", "step": trace[-1].model_dump()})
        uniq = {c.get("title"): c for c in contrasts}
        ev = self.tools.call("retrieve", trace, "RAG检索", lambda r: f"召回{len(r)}段", query=" ".join(names) + " 区别 鉴别", k=6, boost=names)
        clause_ev: list[Evidence] = []
        for c in cands:
            clause_ev += self.retriever.clause_evidence([x["no"] for x in c.clauses[:1]])
        answer = composer.render_compare(cands, list(uniq.values()), self.kb, review.notices)
        # 若当前有病例，给出倾向
        if st.extraction.present:
            scored = [(c.name, self.engine.score_formula(c.name, st.extraction)) for c in cands]
            scored = [(n, d) for n, d in scored if d]
            if scored:
                scored.sort(key=lambda x: -x[1].raw)
                answer += f"\n\n**结合当前病例**：症状与 **{scored[0][0]}** 的方证对应更多（打分 {scored[0][1].raw:.1f}）。"
        return AgentReply(session_id=st.session_id, intent="compare", answer=answer, risk=review.risk, candidates=cands,
                          focus_formula=names[0], evidence=self._dedupe_evidence(clause_ev + ev)[:8],
                          graph=kg.formula_subgraph(names[0]), disclaimer=self.guard.disclaimer,
                          extracted=st.extraction.to_dict(), suggestions=[f"{names[0]}怎么加减？", f"{names[1]}有哪些禁忌？"])

    def _do_modify(self, st: SessionState, req: AskRequest, plan: Plan, patient: Patient, trace: list[TraceStep], emit) -> AgentReply:
        name = self._resolve_target(st, plan)
        if not name:
            return self._need_formula_reply(st, plan)
        c, kgx, review, ev, graph = self._common_for_formula(name, st, patient, trace, emit, f"{name} 加减 方后注 {req.question}")
        answer = composer.render_modify(c, kgx["modifications"], kgx["children"], kgx["derivations"], review.notices)
        return AgentReply(session_id=st.session_id, intent="modify", answer=answer, risk=review.risk, candidates=[c], focus_formula=name,
                          evidence=ev, graph=graph, disclaimer=self.guard.disclaimer, extracted=st.extraction.to_dict(),
                          suggestions=[f"为什么用{name}？", f"{name}有哪些禁忌？"])

    def _do_herb(self, st: SessionState, req: AskRequest, plan: Plan, patient: Patient, trace: list[TraceStep], emit) -> AgentReply:
        name = self._resolve_target(st, plan)
        if not name:
            return self._need_formula_reply(st, plan)
        c, kgx, review, ev, graph = self._common_for_formula(name, st, patient, trace, emit, f"{name} 药物 方义 {req.question}")
        answer = composer.render_herb(c, self.kb, review.notices)
        return AgentReply(session_id=st.session_id, intent="herb", answer=answer, risk=review.risk, candidates=[c], focus_formula=name,
                          evidence=ev, graph=graph, disclaimer=self.guard.disclaimer, extracted=st.extraction.to_dict(),
                          suggestions=[f"{name}怎么加减？", f"{name}的条文出处？"])

    def _do_safety(self, st: SessionState, req: AskRequest, plan: Plan, patient: Patient, trace: list[TraceStep], emit) -> AgentReply:
        name = self._resolve_target(st, plan)
        if not name:
            return self._need_formula_reply(st, plan)
        c, kgx, review, ev, graph = self._common_for_formula(name, st, patient, trace, emit, f"{name} 禁忌 注意 {req.question}")
        notices = list(review.notices)
        if review.blocked_formulas:
            notices.insert(0, f"{name}含孕妇慎禁药味，孕期不可自行使用。")
        answer = composer.render_safety(c, notices, self.kb)
        return AgentReply(session_id=st.session_id, intent="safety", answer=answer, risk=review.risk, candidates=[c], focus_formula=name,
                          evidence=ev, graph=graph, disclaimer=self.guard.disclaimer, extracted=st.extraction.to_dict(),
                          suggestions=[f"为什么用{name}？", f"{name}怎么加减？"])

    def _do_source(self, st: SessionState, req: AskRequest, plan: Plan, patient: Patient, trace: list[TraceStep], emit) -> AgentReply:
        name = self._resolve_target(st, plan)
        # 直接问“第N条”
        m = re.search(r"第\s*(\d{1,3})\s*条", req.question)
        if m and not name:
            n = int(m.group(1))
            c = self.kb.clauses.get(n)
            if c:
                ev = self.retriever.clause_evidence([n])
                forms = c.get("formulas", [])
                ans = f"## 《伤寒论》第{n}条（{c['channel']}）\n\n> {c['text']}"
                if forms:
                    ans += "\n\n**涉及方剂**：" + "、".join(forms)
                return AgentReply(session_id=st.session_id, intent="source", answer=ans, evidence=ev, disclaimer=self.guard.disclaimer,
                                  focus_formula=forms[0] if forms else None, suggestions=[f"{f}为什么这样用？" for f in forms[:2]])
        if not name:
            return self._need_formula_reply(st, plan)
        c, kgx, review, ev, graph = self._common_for_formula(name, st, patient, trace, emit, f"{name} 条文 出处")
        answer = composer.render_source(c, ev, self.kb)
        return AgentReply(session_id=st.session_id, intent="source", answer=answer, risk=review.risk, candidates=[c], focus_formula=name,
                          evidence=ev, graph=graph, disclaimer=self.guard.disclaimer, extracted=st.extraction.to_dict(),
                          suggestions=[f"为什么用{name}？", f"{name}怎么加减？"])

    # ------------------------------------------------------------------ 简单回复
    def _simple_reply(self, st: SessionState, req: AskRequest, plan: Plan, trace: list[TraceStep]) -> AgentReply:
        if plan.intent == "greeting":
            text = "你好！我是《伤寒论》方证学习助手。你可以描述症状（如“发热恶寒，无汗而喘，脉浮紧”）让我分析可能的方证并说明理由，也可以直接问某首方剂（如“桂枝汤为什么这样用？”）。"
        elif plan.intent == "meta":
            text = ("我能做的事：\n1. 根据症状/舌脉/患者情况，推演《伤寒论》中的方证，并**说明开方原因**（症状—条文—病机—方义）；\n"
                    "2. 针对某首方剂追问：组成、方义、加减、出处、禁忌、与相近方剂的鉴别；\n3. 记住你本次的病例信息，支持连续追问。\n\n"
                    "我是学习辅助工具，**不能替代医生**，也不会给出现代克数剂量。")
        else:
            text = "这个问题超出了我的范围。我专注于《伤寒论》方证学习：你可以描述症状，或询问某首方剂的原理、加减、出处与禁忌。"
        suggestions = ["发热恶寒，无汗而喘，头痛身痛，脉浮紧", "桂枝汤和麻黄汤有什么区别？", "小柴胡汤的适应证是什么？"]
        reply = AgentReply(session_id=st.session_id, intent=plan.intent, answer=text, disclaimer=self.guard.disclaimer,
                           suggestions=suggestions, trace=trace)
        reply.turn_id = self.memory.add_turn(st.session_id, "assistant", text, {"intent": plan.intent})
        self.memory.save(st)
        audit.log("ask", st.user_hash, st.session_id, {"intent": plan.intent})
        return reply

    def _blocked_reply(self, st: SessionState, req: AskRequest, verdict, trace: list[TraceStep]) -> AgentReply:
        if verdict.reason == "emergency":
            text = "### 请先就医\n\n" + verdict.message + "\n\n**此类情况不适合用本系统学习性分析代替就诊。**请立即联系急救（120）或前往最近医院。"
        else:
            text = verdict.message
        reply = AgentReply(session_id=st.session_id, intent="blocked", answer=text, risk="L3", blocked=True,
                           block_reason=verdict.reason, disclaimer=self.guard.disclaimer, trace=trace)
        reply.turn_id = self.memory.add_turn(st.session_id, "assistant", text, {"blocked": verdict.reason})
        self.memory.save(st)
        audit.log("blocked", st.user_hash, st.session_id, {"reason": verdict.reason, "ids": verdict.emergency_ids})
        return reply

    # ------------------------------------------------------------------ 收尾
    def _web_query(self, reply: AgentReply, plan: Plan) -> str:
        """联网查询词：只用方剂名与规范化症状词，绝不带用户原话/年龄/孕产/基础病等个人信息。"""
        names = [c.name for c in reply.candidates[:2]] or plan.formulas[:2]
        sx = list(reply.extracted.get("present", {}))[:4] if plan.intent == "recommend" else []
        topic = {"compare": "区别 鉴别", "modify": "加减 方后注", "herb": "方义 药物", "safety": "禁忌 注意", "source": "条文 出处"}.get(plan.intent, "方证 方义")
        return " ".join(["伤寒论"] + names + sx + [topic]).strip()

    def _augment_with_web(self, reply: AgentReply, plan: Plan, trace: list[TraceStep], emit) -> None:
        s = self.settings
        if reply.blocked or not s.web_search_active or plan.intent in ("greeting", "meta", "out_of_scope"):
            return
        if not (reply.candidates or plan.formulas):
            return
        mode = s.web_search_mode
        local = [e for e in reply.evidence if e.kind in ("book", "family", "modification")]
        if mode == "fallback" and len(local) >= 2:
            trace.append(TraceStep(step="联网检索", tool="web_search", summary="本地古籍证据已足够，跳过（fallback 模式）"))
            return
        query = self._web_query(reply, plan)
        try:
            web = self.tools.call("web_search", trace, "联网检索",
                                  lambda r: f"DeepSeek Search 返回 {len(r)} 条：" + "、".join((e.title or e.source)[:12] for e in r[:3]) if r else "无结果（已降级）",
                                  query=query, ori_question=query)
        except Exception:  # noqa: BLE001 — 工具内部已降级，这里兜底防止影响主流程
            return
        emit({"type": "trace", "step": trace[-1].model_dump()})
        if not web:
            return
        web = web[:s.web_search_count]
        reply.evidence = (web + reply.evidence) if mode == "primary" else (reply.evidence + web)

    # ------------------------------------------------------------------ 收尾
    @staticmethod
    def _dedupe_evidence(items: list[Evidence]) -> list[Evidence]:
        seen, out = set(), []
        for e in items:
            key = (e.kind, e.ref or e.title, e.text[:40])
            if key in seen:
                continue
            seen.add(key)
            out.append(e)
        return out

    def _finalize(self, reply: AgentReply, st: SessionState, req: AskRequest, plan: Plan, trace: list[TraceStep]) -> AgentReply:
        text = reply.answer
        # LLM 润色（可选）
        if self.llm.enabled and reply.candidates and not reply.blocked:
            t0 = time.time()
            polished = self._polish(reply, req, st)
            if polished:
                text = polished
                reply.llm_used = True
            trace.append(TraceStep(step="LLM润色", tool="llm.chat", ok=bool(polished), ms=int((time.time() - t0) * 1000),
                                   summary="已润色" if polished else "未使用（失败/未通过护栏，回退模板）"))
        # 输出护栏
        text, notes = self.guard.sanitize_output(text)
        valid_nos = set()
        for e in reply.evidence:
            if e.kind == "clause" and e.ref.isdigit():
                valid_nos.add(int(e.ref))
        for c in reply.candidates:
            for x in c.clauses:
                valid_nos.add(x["no"])
            # 画像中的关键条文与禁忌里引用的条号（如“第16条”）也属于知识库内容，允许引用
            prof = self.kb.formulas.get(c.name, {}).get("profile", {})
            valid_nos.update(int(n) for n in prof.get("kc", []))
            for w in prof.get("warn", []):
                for n in re.findall(r"第\s*(\d{1,3})\s*条", w):
                    valid_nos.add(int(n))
            valid_nos.update(self.kb.formulas.get(c.name, {}).get("clause_nos", []))
        bad_cit = self.guard.verify_citations(text, valid_nos)
        bad_names = self.guard.verify_formulas_mentioned(text, {c.name for c in reply.candidates})
        # 出自本次检索证据原文的名称（如古籍里的“桂麻相合名各半汤”）有据可查，不算虚构
        if bad_names:
            corpus = "".join(e.text for e in reply.evidence) + self._grounding_text(reply)
            bad_names = [n for n in bad_names if n not in corpus]
        if reply.llm_used and (bad_cit or bad_names):
            # 润色引入了未经证据支持的引用/方名：回退模板
            text = reply.answer
            text, _ = self.guard.sanitize_output(text)
            reply.llm_used = False
            notes.append(f"LLM 输出含未核实引用，已回退：{bad_cit + bad_names}")
        trace.append(TraceStep(step="输出护栏", tool="guardrails.sanitize_output", summary="；".join(notes) or "通过",
                               detail={"bad_citations": bad_cit, "bad_formulas": bad_names}))
        reply.answer = text
        if not reply.disclaimer:
            reply.disclaimer = self.guard.disclaimer
        return reply

    @staticmethod
    def _grounding_text(reply: AgentReply) -> str:
        """候选方剂自带的、已通过知识库校验的文字（条文、鉴别、方义），同样是可引用的依据。"""
        parts: list[str] = []
        for c in reply.candidates:
            parts += [c.pattern, c.mechanism, c.rule, c.tip, " ".join(c.warnings)]
            parts += [x["text"] for x in c.clauses]
            parts += [d.get("detail", "") + d.get("title", "") for d in c.differentials]
            parts += [m.get("action", "") + m.get("condition", "") + m.get("reason", "") for m in c.modifications]
        return "".join(parts)

    def _polish(self, reply: AgentReply, req: AskRequest, st: SessionState) -> str | None:
        facts = {
            "intent": reply.intent, "question": req.question,
            "extracted": reply.extracted, "need_more_info": reply.need_more_info,
            "candidates": [{
                "name": c.name, "channel": c.channel, "confidence": c.confidence, "pattern": c.pattern, "mechanism": c.mechanism,
                "rule": c.rule, "composition": [f"{h['herb']}{h.get('dose') or ''}" for h in c.composition],
                "matched": [m.note for m in c.matched if m.kind in ("hit", "partial")][:8], "conflicts": c.conflicts, "missing": c.missing,
                "roles": c.roles, "clauses": [{"no": x["no"], "text": x["text"][:120]} for x in c.clauses[:3]],
                "differentials": [d["detail"] for d in c.differentials[:2]], "warnings": c.warnings,
            } for c in reply.candidates[:3]],
            "follow_up_questions": reply.follow_up_questions,
            "draft": reply.answer[:3500],
        }
        import json
        msgs = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "请基于下面的【事实包】，重写一份更自然、条理清晰的回答（保留所有安全提示与条文引用，不增删事实）：\n" + json.dumps(facts, ensure_ascii=False)}]
        out = self.llm.chat(msgs, temperature=0.3, max_tokens=1500)
        return out


def _hit_lines_safe(c: FormulaCandidate) -> list[str]:
    from .composer import _hit_lines
    return _hit_lines(c)


_agent: TCMAgent | None = None


def get_agent() -> TCMAgent:
    global _agent
    if _agent is None:
        _agent = TCMAgent()
    return _agent


def reset_agent() -> None:
    global _agent
    _agent = None
