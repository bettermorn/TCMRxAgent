"""FastAPI 服务：Agent 对外接口（由 Node 后台调用，也可独立使用）。

端点：
  GET  /healthz                 健康检查（DB / 知识库 / LLM）
  POST /ask                     问答（JSON）
  POST /ask/stream              问答（SSE：trace → answer_delta → final）
  GET  /formulas                方剂目录（支持 q / channel 过滤）
  GET  /formulas/{name}         方剂详情
  GET  /graph/{name}            方剂知识图谱子图
  POST /search                  RAG 检索调试
  GET  /session/{id}            会话历史
  DELETE /session/{id}          清空会话
  GET  /memory/{user_id}        学习画像（学过的方剂）
  DELETE /memory/{user_id}      遗忘我（删除长期记忆）
  GET  /tools                   工具清单
  GET  /ontology                本体概念层（类 / 对象属性 / 数据属性）
  GET  /ontology/data           本体示例数据（方剂·组成·主治·条文）
  GET  /ontology/cq             CQ 回归查询结果（queries.rq）
  GET  /audit/verify|recent     审计哈希链校验 / 最近记录
"""
from __future__ import annotations

import json
import logging
import queue
import threading
from contextlib import asynccontextmanager
from typing import Any, Iterator

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse

from . import db
from .config import get_settings
from .core import audit, kg
from .core.agent import get_agent
from .core.memory import hash_user
from .knowledge.kb import get_kb
from .models import AskRequest

log = logging.getLogger("tcmagent.api")


@asynccontextmanager
async def lifespan(_: FastAPI):
    try:
        db.init_schema()
        if not db.is_ready():
            log.warning("知识库为空，正在自动摄取（首次启动）……")
            from .knowledge import ingest
            ingest.run(reset=True, with_corpus=True, verbose=False)
        get_kb(force_reload=True)
        get_agent()
    except Exception:  # noqa: BLE001
        log.exception("启动初始化失败（数据库不可用？）")
    yield


app = FastAPI(title="TCMRx Agent", version="0.1.0", description="中医（伤寒论）处方学习辅助 Agent", lifespan=lifespan)

_s = get_settings()
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in _s.cors_origins.split(",")], allow_methods=["*"], allow_headers=["*"])


def auth(x_internal_key: str | None = Header(default=None)) -> None:
    key = get_settings().internal_key
    if key and x_internal_key != key:
        raise HTTPException(status_code=401, detail="invalid internal key")


@app.get("/healthz")
def healthz() -> dict[str, Any]:
    out: dict[str, Any] = {"status": "ok", "db": False, "knowledge": False, "llm": get_settings().llm_enabled}
    try:
        out["db"] = db.fetchone("SELECT 1 AS x") is not None
        info = db.fetchone("SELECT value FROM kb_meta WHERE key='ingest_info'")
        out["knowledge"] = bool(info)
        out["ingest"] = info["value"] if info else None
    except Exception as e:  # noqa: BLE001
        out["status"] = "degraded"
        out["error"] = str(e)[:200]
    out["embedding"] = get_settings().embedding_provider
    return out


@app.post("/ask", dependencies=[Depends(auth)])
def ask(req: AskRequest) -> dict[str, Any]:
    reply = get_agent().ask(req)
    return json.loads(reply.model_dump_json())


@app.post("/ask/stream", dependencies=[Depends(auth)])
def ask_stream(req: AskRequest) -> StreamingResponse:
    q: "queue.Queue[tuple[str, Any] | None]" = queue.Queue()

    def worker() -> None:
        try:
            def on_event(ev: dict[str, Any]) -> None:
                if ev.get("type") == "trace" and ev.get("step"):
                    q.put(("trace", ev["step"]))
            reply = get_agent().ask(req, on_event=on_event)
            data = json.loads(reply.model_dump_json())
            # 先发回答分片，再发完整结果，前端可实现打字机效果
            text = data["answer"]
            for i in range(0, len(text), 40):
                q.put(("delta", {"text": text[i:i + 40]}))
            q.put(("final", data))
        except Exception as e:  # noqa: BLE001
            log.exception("ask_stream failed")
            q.put(("error", {"message": str(e)[:300]}))
        finally:
            q.put(None)

    threading.Thread(target=worker, daemon=True).start()

    def gen() -> Iterator[str]:
        while True:
            item = q.get()
            if item is None:
                break
            ev, data = item
            yield f"event: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/formulas", dependencies=[Depends(auth)])
def formulas(q: str | None = None, channel: str | None = None) -> dict[str, Any]:
    kb = get_kb()
    items = []
    for name, f in kb.formulas.items():
        p = f.get("profile", {})
        if channel and f["channel"] != channel:
            continue
        if q and q not in name and q not in (p.get("pat") or "") and not any(q in h["herb"] for h in f["composition"]):
            continue
        items.append({"name": name, "channel": f["channel"], "pattern": p.get("pat", ""), "rule": p.get("rule", ""),
                      "tier": p.get("tier", "common"), "herbs": [h["herb"] for h in f["composition"]]})
    return {"count": len(items), "items": items, "channels": list(kb.theory["channels"].keys())}


@app.get("/formulas/{name}", dependencies=[Depends(auth)])
def formula_detail(name: str) -> dict[str, Any]:
    kb = get_kb()
    f = kb.formulas.get(name)
    if not f:
        raise HTTPException(404, "formula not found")
    p = f.get("profile", {})
    return {
        "name": name, "channel": f["channel"], "composition": f["composition"], "decoction": f["decoction"],
        "decoction_vernacular": f.get("decoction_vernacular", ""), "profile": p,
        "clauses": [{"no": n, "text": kb.clauses[n]["text"]} for n in f.get("clause_nos", []) if n in kb.clauses][:8],
        "appearances": [{"clause_no": a["clause_no"], "symptom_orig": a["symptom_orig"], "symptom_vernacular": a["symptom_vernacular"]} for a in f["appearances"]],
        "derivations": kg.derivations(name), "children": kg.derived_children(name), "contrasts": kg.contrasts(name),
        "modifications": kg.modifications(name),
    }


@app.get("/graph/{name}", dependencies=[Depends(auth)])
def graph(name: str) -> dict[str, Any]:
    return kg.formula_subgraph(name)


@app.post("/search", dependencies=[Depends(auth)])
def search(body: dict[str, Any]) -> dict[str, Any]:
    q = str(body.get("query", ""))[:500]
    if not q:
        raise HTTPException(400, "query required")
    ev = get_agent().retriever.hybrid(q, k=int(body.get("k", 8)), doc_types=body.get("doc_types"))
    return {"items": [e.model_dump() for e in ev]}


@app.get("/session/{session_id}", dependencies=[Depends(auth)])
def session_history(session_id: str) -> dict[str, Any]:
    rows = get_agent().memory.history(session_id)
    return {"session_id": session_id, "turns": json.loads(json.dumps(rows, default=str, ensure_ascii=False))}


@app.delete("/session/{session_id}", dependencies=[Depends(auth)])
def session_reset(session_id: str) -> dict[str, Any]:
    get_agent().memory.reset(session_id)
    return {"ok": True}


@app.get("/memory/{user_id}", dependencies=[Depends(auth)])
def memory(user_id: str) -> dict[str, Any]:
    uh = hash_user(user_id)
    studied = get_agent().memory.studied(uh)
    return json.loads(json.dumps({"user_hash": uh, "studied": studied}, default=str, ensure_ascii=False))


@app.delete("/memory/{user_id}", dependencies=[Depends(auth)])
def forget(user_id: str) -> dict[str, Any]:
    n = get_agent().memory.forget_user(hash_user(user_id))
    audit.log("forget_user", hash_user(user_id), "", {"sessions": n})
    return {"ok": True, "sessions_removed": n}


@app.get("/tools", dependencies=[Depends(auth)])
def tools() -> dict[str, Any]:
    return {"tools": get_agent().tools.describe(), "calls": get_agent().tools.calls}


@app.get("/ontology", dependencies=[Depends(auth)])
def ontology() -> dict[str, Any]:
    """本体概念层（ontology/ontology.ttl）。"""
    from .core import ontology as ont
    return ont.summary()


@app.get("/ontology/data", dependencies=[Depends(auth)])
def ontology_data() -> dict[str, Any]:
    """本体示例数据（ontology/data.ttl）：方剂 / 药物 / 症状 / 条文。"""
    from .core import ontology as ont
    return ont.data()


@app.get("/ontology/cq", dependencies=[Depends(auth)])
def ontology_cq() -> dict[str, Any]:
    """逐条执行 CQ 回归查询（ontology/queries.rq），返回命中行数与明细。"""
    from .core import ontology as ont
    return ont.cq_results()


@app.get("/audit/verify", dependencies=[Depends(auth)])
def audit_verify() -> dict[str, Any]:
    return audit.verify()


@app.get("/audit/recent", dependencies=[Depends(auth)])
def audit_recent(n: int = Query(30, le=200)) -> dict[str, Any]:
    return json.loads(json.dumps({"items": audit.recent(n)}, default=str, ensure_ascii=False))


@app.post("/admin/reingest", dependencies=[Depends(auth)])
def reingest() -> dict[str, Any]:
    from .knowledge import ingest
    stats = ingest.run(reset=True, with_corpus=True, verbose=False)
    get_kb(force_reload=True)
    from .core.agent import reset_agent
    reset_agent()
    return stats
