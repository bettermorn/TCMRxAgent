"""Agent 内部/对外数据模型。"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class Patient(BaseModel):
    age: int | None = Field(default=None, ge=0, le=130)
    sex: Literal["男", "女", "未知"] = "未知"
    pregnant: bool | None = None
    conditions: list[str] = Field(default_factory=list, description="既往病/特殊情况：高血压、糖尿病、肝肾功能不全、服用抗凝药等")
    notes: str = ""


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    session_id: str | None = None
    user_id: str = "anonymous"
    patient: Patient | None = None
    stream: bool = False


class Evidence(BaseModel):
    kind: Literal["clause", "formula", "family", "modification", "book", "kg", "web"] = "clause"
    source: str
    title: str = ""
    ref: str = ""
    text: str
    score: float = 0.0


class Match(BaseModel):
    feature: str
    kind: Literal["hit", "partial", "miss", "conflict", "excl"]
    weight: float = 0
    note: str = ""


class FormulaCandidate(BaseModel):
    name: str
    channel: str = ""
    score: float
    confidence: float
    level: Literal["high", "medium", "low"] = "low"
    tier: str = "common"
    pattern: str = ""
    mechanism: str = ""
    rule: str = ""
    composition: list[dict[str, Any]] = Field(default_factory=list)
    decoction: str = ""
    matched: list[Match] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    conflicts: list[str] = Field(default_factory=list)
    reasoning: list[str] = Field(default_factory=list)
    roles: dict[str, str] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    clauses: list[dict[str, Any]] = Field(default_factory=list)
    differentials: list[dict[str, Any]] = Field(default_factory=list)
    modifications: list[dict[str, Any]] = Field(default_factory=list)
    tip: str = ""


class TraceStep(BaseModel):
    step: str
    tool: str | None = None
    ok: bool = True
    ms: int = 0
    summary: str = ""
    detail: Any = None


class AgentReply(BaseModel):
    session_id: str
    turn_id: int | None = None
    intent: str
    answer: str
    risk: Literal["L0", "L1", "L2", "L3"] = "L0"
    blocked: bool = False
    block_reason: str | None = None
    need_more_info: bool = False
    follow_up_questions: list[str] = Field(default_factory=list)
    extracted: dict[str, Any] = Field(default_factory=dict)
    candidates: list[FormulaCandidate] = Field(default_factory=list)
    focus_formula: str | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    graph: dict[str, Any] = Field(default_factory=dict)
    trace: list[TraceStep] = Field(default_factory=list)
    disclaimer: str = ""
    llm_used: bool = False
    suggestions: list[str] = Field(default_factory=list)
