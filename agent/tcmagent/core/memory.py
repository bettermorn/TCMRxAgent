"""Agent 记忆。

三层：
  1. 工作记忆（会话槽位）  mem_session.state：已确认的症状/否认症状/脉舌/患者信息/当前焦点方剂/上一轮推荐
  2. 情景记忆（逐轮对话）  mem_turns：用于上下文拼装与摘要
  3. 长期记忆（跨会话）    mem_long（向量）：历次咨询摘要、学习过的方剂（学习画像），按语义召回
隐私：写入前做脱敏；用户标识只存
加盐哈希。
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from .. import db
from ..config import get_settings
from ..embedding import embed_one
from .extractor import Extraction

PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
IDCARD = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def hash_user(user_id: str) -> str:
    salt = get_settings().user_hash_salt
    return hashlib.sha256(f"{salt}:{user_id}".encode()).hexdigest()[:24]


def scrub(text: str) -> str:
    text = PHONE.sub("[手机号]", text)
    text = IDCARD.sub("[身份证]", text)
    text = EMAIL.sub("[邮箱]", text)
    return text


@dataclass
class SessionState:
    session_id: str
    user_hash: str
    extraction: Extraction = field(default_factory=Extraction)
    patient: dict[str, Any] = field(default_factory=dict)
    focus_formula: str | None = None
    last_candidates: list[str] = field(default_factory=list)
    last_intent: str = ""
    asked: list[str] = field(default_factory=list)          # 已追问过的特征，避免重复追问
    turn_count: int = 0
    summary: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "extraction": self.extraction.to_dict(), "patient": self.patient, "focus_formula": self.focus_formula,
            "last_candidates": self.last_candidates, "last_intent": self.last_intent, "asked": self.asked,
            "turn_count": self.turn_count,
        }

    @classmethod
    def from_json(cls, session_id: str, user_hash: str, data: dict[str, Any], summary: str = "") -> "SessionState":
        ex = Extraction()
        e = data.get("extraction") or {}
        ex.present = e.get("present", {})
        ex.absent = e.get("absent", {})
        ex.pulse = e.get("pulse", [])
        ex.tongue = e.get("tongue", [])
        ex.duration_days = e.get("duration_days")
        return cls(session_id=session_id, user_hash=user_hash, extraction=ex, patient=data.get("patient", {}),
                   focus_formula=data.get("focus_formula"), last_candidates=data.get("last_candidates", []),
                   last_intent=data.get("last_intent", ""), asked=data.get("asked", []),
                   turn_count=data.get("turn_count", 0), summary=summary)


class Memory:
    # ------------------------------------------------------------------ 会话
    def load(self, session_id: str | None, user_id: str) -> SessionState:
        uh = hash_user(user_id)
        if session_id:
            row = db.fetchone("SELECT state, summary, user_hash FROM mem_session WHERE session_id=%s", (session_id,))
            if row and row["user_hash"] == uh:
                return SessionState.from_json(session_id, uh, row["state"], row["summary"])
            if row and row["user_hash"] != uh:
                # 会话属于他人：绝不复用，也不得写入该 session_id（防越权读取/污染）
                return SessionState(session_id=uuid.uuid4().hex[:16], user_hash=uh)
        sid = session_id or uuid.uuid4().hex[:16]
        return SessionState(session_id=sid, user_hash=uh)

    def save(self, st: SessionState) -> None:
        db.execute(
            "INSERT INTO mem_session(session_id,user_hash,state,summary,updated_at) VALUES (%s,%s,%s::jsonb,%s,now()) "
            "ON CONFLICT (session_id) DO UPDATE SET state=EXCLUDED.state, summary=EXCLUDED.summary, updated_at=now()",
            (st.session_id, st.user_hash, db.jdump(st.to_json()), st.summary))

    def reset(self, session_id: str) -> None:
        db.execute("DELETE FROM mem_session WHERE session_id=%s", (session_id,))
        db.execute("DELETE FROM mem_turns WHERE session_id=%s", (session_id,))

    # ------------------------------------------------------------------ 逐轮
    def add_turn(self, session_id: str, role: str, content: str, meta: dict[str, Any] | None = None) -> int:
        row = db.fetchone(
            "INSERT INTO mem_turns(session_id,role,content,meta) VALUES (%s,%s,%s,%s::jsonb) RETURNING id",
            (session_id, role, scrub(content), db.jdump(meta or {})))
        return int(row["id"]) if row else 0

    def recent_turns(self, session_id: str, n: int = 6) -> list[dict[str, Any]]:
        rows = db.fetchall("SELECT role, content, meta FROM mem_turns WHERE session_id=%s ORDER BY id DESC LIMIT %s", (session_id, n))
        return list(reversed(rows))

    def history(self, session_id: str, limit: int = 100) -> list[dict[str, Any]]:
        return db.fetchall("SELECT id, role, content, meta, created_at FROM mem_turns WHERE session_id=%s ORDER BY id LIMIT %s", (session_id, limit))

    # ------------------------------------------------------------------ 长期
    def remember_episode(self, st: SessionState, formulas: list[str], question: str) -> None:
        if not formulas:
            return
        sx = "、".join(st.extraction.present) or "（未记录）"
        text = f"咨询摘要：症状[{sx}]；候选方剂[{'、'.join(formulas)}]；问题：{scrub(question)[:80]}"
        db.execute(
            "INSERT INTO mem_long(user_hash,kind,content,meta,embedding) VALUES (%s,'episode',%s,%s::jsonb,%s::vector)",
            (st.user_hash, text, db.jdump({"formulas": formulas, "session_id": st.session_id}), db.vec_literal(embed_one(text))))
        for f in formulas[:1]:
            db.execute("INSERT INTO mem_long(user_hash,kind,content,meta) VALUES (%s,'studied',%s,%s::jsonb)",
                       (st.user_hash, f, db.jdump({"formula": f})))

    def recall(self, user_hash: str, query: str, k: int = 3) -> list[dict[str, Any]]:
        vec = db.vec_literal(embed_one(query))
        return db.fetchall(
            "SELECT content, meta, created_at, 1-(embedding <=> %s::vector) AS score FROM mem_long "
            "WHERE user_hash=%s AND kind='episode' ORDER BY embedding <=> %s::vector LIMIT %s", (vec, user_hash, vec, k))

    def studied(self, user_hash: str, limit: int = 20) -> list[dict[str, Any]]:
        return db.fetchall(
            "SELECT content AS formula, count(*) AS n, max(created_at) AS last FROM mem_long "
            "WHERE user_hash=%s AND kind='studied' GROUP BY content ORDER BY last DESC LIMIT %s", (user_hash, limit))

    def forget_user(self, user_hash: str) -> int:
        db.execute("DELETE FROM mem_long WHERE user_hash=%s", (user_hash,))
        rows = db.fetchall("SELECT session_id FROM mem_session WHERE user_hash=%s", (user_hash,))
        for r in rows:
            db.execute("DELETE FROM mem_turns WHERE session_id=%s", (r["session_id"],))
        db.execute("DELETE FROM mem_session WHERE user_hash=%s", (user_hash,))
        return len(rows)

    # ------------------------------------------------------------------ 摘要
    def update_summary(self, st: SessionState, question: str, intent: str, top: list[str]) -> None:
        sx = "、".join(list(st.extraction.present)[:10])
        st.summary = (f"已知症状：{sx or '无'}；否认：{'、'.join(list(st.extraction.absent)[:6]) or '无'}；"
                      f"脉：{''.join(st.extraction.pulse) or '未提供'}；最近意图：{intent}；"
                      f"候选：{'、'.join(top[:3]) or '无'}；焦点方剂：{st.focus_formula or '无'}")
