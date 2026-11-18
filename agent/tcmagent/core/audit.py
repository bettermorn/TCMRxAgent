"""审计日志：哈希链（每条记录含上一条的哈希），可校验是否被篡改。仅记录脱敏后的元数据。"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from .. import db


def _digest(prev: str, user_hash: str, session_id: str, event: str, payload: dict[str, Any], ts_iso: str) -> str:
    body = json.dumps({"p": prev, "u": user_hash, "s": session_id, "e": event, "d": payload, "t": ts_iso},
                      ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def log(event: str, user_hash: str = "", session_id: str = "", payload: dict[str, Any] | None = None) -> None:
    payload = payload or {}
    try:
        with db.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("LOCK TABLE agent_audit IN SHARE ROW EXCLUSIVE MODE")
                cur.execute("SELECT hash FROM agent_audit ORDER BY id DESC LIMIT 1")
                row = cur.fetchone()
                prev = row[0] if row else "GENESIS"
                cur.execute("SELECT now()")
                ts = cur.fetchone()[0]
                h = _digest(prev, user_hash, session_id, event, payload, ts.isoformat())
                cur.execute(
                    "INSERT INTO agent_audit(ts,user_hash,session_id,event,payload,prev_hash,hash) VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s)",
                    (ts, user_hash, session_id, event, json.dumps(payload, ensure_ascii=False, default=str), prev, h))
    except Exception:
        # 审计失败不应拖垮主流程，但会在服务日志中暴露
        import logging
        logging.getLogger("tcmagent.audit").exception("audit write failed")


def verify(limit: int = 5000) -> dict[str, Any]:
    rows = db.fetchall("SELECT id, ts, user_hash, session_id, event, payload, prev_hash, hash FROM agent_audit ORDER BY id LIMIT %s", (limit,))
    prev = "GENESIS"
    for r in rows:
        if r["prev_hash"] != prev:
            return {"ok": False, "broken_at": r["id"], "reason": "prev_hash 不连续", "checked": len(rows)}
        expect = _digest(prev, r["user_hash"] or "", r["session_id"] or "", r["event"], r["payload"], r["ts"].isoformat())
        if expect != r["hash"]:
            return {"ok": False, "broken_at": r["id"], "reason": "hash 不匹配", "checked": len(rows)}
        prev = r["hash"]
    return {"ok": True, "checked": len(rows)}


def recent(n: int = 50) -> list[dict[str, Any]]:
    return db.fetchall("SELECT id, ts, session_id, event, payload FROM agent_audit ORDER BY id DESC LIMIT %s", (n,))
