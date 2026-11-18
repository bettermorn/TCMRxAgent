"""LLM 适配层（OpenAI 兼容协议，默认 DeepSeek）。

原则：LLM 只做两件事——① 复杂意图的规划（可选）② 把『已校验的结构化结论』润色成自然语言。
所有医学事实（组成、条文、打分结论）来自知识库与规则引擎，LLM 不得新增事实。
未配置 API Key 或调用失败时，自动回退到模板生成，系统依然完整可用。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Iterator

from ..config import get_settings

log = logging.getLogger("tcmagent.llm")

SYSTEM_PROMPT = """你是『伤寒论方证学习助手』，面向中医初学者，帮助他们理解《伤寒论》的方证对应关系。
严格遵守：
1. 只能使用【事实包】里提供的内容（方剂组成、条文、辨证结论、证据）。不得编造方剂、条文号、药味或剂量。
2. 不使用任何现代克数剂量；如需提到剂量，只引用事实包中的原文剂量（两、升、枚等）。
3. 你的角色是教学说明，不是医生。不得承诺疗效，不得建议患者自行抓药服药，不得替代医师诊治。
4. 解释“为什么开这个方”时，按：①症状如何对应方证（引用条文）②病机③方义（君臣佐使）④与易混方剂的鉴别⑤禁忌与注意，层次清晰。
5. 语气专业、简洁、友好；使用简体中文；可用少量 Markdown（加粗、列表），不要用表格。
6. 若信息不足，明确指出还缺什么，并提出追问，而不是硬给结论。"""


class LLMClient:
    def __init__(self) -> None:
        self.s = get_settings()
        self._client = None

    @property
    def enabled(self) -> bool:
        return self.s.llm_enabled

    def _get(self):
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(api_key=self.s.llm_api_key, base_url=self.s.llm_base_url, timeout=self.s.llm_timeout)
        return self._client

    def chat(self, messages: list[dict[str, str]], temperature: float = 0.3, max_tokens: int = 1400, json_mode: bool = False) -> str | None:
        """返回正文；正文为空（如推理模型把 token 全花在思考上被截断）或调用失败时返回 None，由调用方回退。"""
        if not self.enabled:
            return None
        try:
            kw: dict[str, Any] = {}
            if json_mode:
                kw["response_format"] = {"type": "json_object"}
            # 推理模型（如 deepseek-v4-*、*-reasoner）的思考也计入 max_tokens，需要额外预算，否则正文会被挤空
            budget = max_tokens + self.s.llm_reasoning_budget
            r = self._get().chat.completions.create(
                model=self.s.llm_model, messages=messages, temperature=temperature, max_tokens=budget, **kw)
            ch = r.choices[0]
            text = (ch.message.content or "").strip()
            if not text:
                log.warning("LLM 正文为空（finish_reason=%s），回退模板", ch.finish_reason)
                return None
            if ch.finish_reason == "length":
                log.warning("LLM 输出被截断（max_tokens=%s），为避免展示半截回答而回退模板", budget)
                return None
            return text
        except Exception as e:  # noqa: BLE001
            log.warning("LLM 调用失败，回退模板：%s", e)
            return None

    def stream(self, messages: list[dict[str, str]], temperature: float = 0.3, max_tokens: int = 1400) -> Iterator[str]:
        if not self.enabled:
            return
        try:
            r = self._get().chat.completions.create(
                model=self.s.llm_model, messages=messages, temperature=temperature, max_tokens=max_tokens, stream=True)
            for chunk in r:
                d = chunk.choices[0].delta.content if chunk.choices else None
                if d:
                    yield d
        except Exception as e:  # noqa: BLE001
            log.warning("LLM 流式调用失败：%s", e)
            return

    def plan(self, question: str, state_summary: str) -> dict[str, Any] | None:
        """可选：用 LLM 做意图分类 + 任务拆解。失败返回 None（调用方用规则规划）。"""
        prompt = (
            "你是任务规划器。把用户问题分类并拆解为子任务。只输出 JSON。\n"
            "intent 取值：recommend（根据症状求方）/ explain（解释某方为什么这样用）/ compare（比较方剂）/ "
            "modify（加减化裁）/ herb（药物问题）/ safety（禁忌注意）/ source（出处条文）/ followup（接着上文追问）/ smalltalk / out_of_scope。\n"
            "字段：intent, formulas(用户提到的方剂名数组), steps(工具名数组，从 extract_symptoms,rank_formulas,kg_expand,retrieve,compare,modifications,herb_info,safety_review,clauses 中选)。\n"
            f"会话状态：{state_summary or '无'}\n用户问题：{question}")
        out = self.chat([{"role": "user", "content": prompt}], temperature=0, max_tokens=300, json_mode=True)
        if not out:
            return None
        try:
            m = re.search(r"\{.*\}", out, re.S)
            return json.loads(m.group(0)) if m else None
        except Exception:  # noqa: BLE001
            return None
