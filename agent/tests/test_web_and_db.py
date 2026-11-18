"""自动建库 / 配置加载 / DeepSeek 联网检索与抓取 / LLM 回退。全部使用 mock，不访问外网、不调用真实 LLM。"""
from __future__ import annotations

import uuid

import httpx
import pytest

from tcmagent import config


def _settings(monkeypatch, **env):
    for k, v in env.items():
        monkeypatch.setenv(k, str(v))
    config.get_settings.cache_clear()
    return config.get_settings()


@pytest.fixture(autouse=True)
def _restore_settings():
    yield
    config.get_settings.cache_clear()


# ---------------------------------------------------------------- 配置
def test_database_url_from_pg_vars(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    s = _settings(monkeypatch, PGHOST="db.example", PGPORT="6543", PGUSER="u@x", PGPASSWORD="p:w/d", TCM_PGDATABASE="mydb")
    assert s.database_url == "postgresql://u%40x:p%3Aw%2Fd@db.example:6543/mydb"
    p = config.parse_database_url(s.database_url)
    assert (p["host"], p["port"], p["user"], p["password"], p["dbname"]) == ("db.example", 6543, "u@x", "p:w/d", "mydb")


def test_foreign_pgdatabase_is_ignored(monkeypatch):
    """config.env 里的 PGDATABASE 可能是别的项目的库名，本项目不能误用。"""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("TCM_PGDATABASE", raising=False)
    s = _settings(monkeypatch, PGDATABASE="fdirm_agent")
    assert s.pg_database == "tcmrx"


def test_database_url_overrides(monkeypatch):
    s = _settings(monkeypatch, DATABASE_URL="postgresql://a:b@h:1/z")
    assert s.database_url == "postgresql://a:b@h:1/z"


def test_deepseek_vars(monkeypatch):
    s = _settings(monkeypatch, DEEPSEEK_API_KEY="sk-test", DEEPSEEK_BASE_URL="https://x.test/", DEEPSEEK_MODEL="m1",
                  DEEPSEEK_SEARCH_ENABLED="true", DEEPSEEK_SEARCH_MODE="primary", DEEPSEEK_FETCH_ENABLED="true")
    assert s.llm_enabled and s.llm_model == "m1" and s.web_search_active and s.web_fetch_active
    assert s.web_search_mode == "primary"


def test_search_off_modes(monkeypatch):
    s = _settings(monkeypatch, DEEPSEEK_API_KEY="sk-test", DEEPSEEK_SEARCH_MODE="off")
    assert not s.web_search_active
    s = _settings(monkeypatch, DEEPSEEK_API_KEY="", DEEPSEEK_SEARCH_MODE="supplement", DEEPSEEK_SEARCH_ENABLED="true")
    assert not s.web_search_active and not s.llm_enabled      # 无密钥一律不联网


# ---------------------------------------------------------------- 自动建库
def test_ensure_database_creates_once(pg_url, monkeypatch):
    from tcmagent import db
    base = pg_url.rsplit("/", 1)[0]
    name = "tcmrx_auto_" + uuid.uuid4().hex[:8]
    _settings(monkeypatch, DATABASE_URL=f"{base}/{name}")
    db.reset_pool()
    try:
        assert db.ensure_database() is True          # 不存在 → 创建
        assert db.ensure_database() is False         # 已存在 → 跳过
        db.init_schema()                             # 建表（含 vector 扩展）
        assert db.fetchone("SELECT count(*) n FROM information_schema.tables WHERE table_name='kb_chunks'")["n"] == 1
    finally:
        db.reset_pool()
        _settings(monkeypatch, DATABASE_URL=pg_url)
        db.reset_pool()
        db.execute_autocommit_drop(name) if hasattr(db, "execute_autocommit_drop") else _drop(pg_url, name)


def _drop(pg_url, name):
    import psycopg2
    p = config.parse_database_url(pg_url)
    c = psycopg2.connect(host=p["host"], port=p["port"], user=p["user"], password=p["password"], dbname=p["dbname"])
    c.autocommit = True
    with c.cursor() as cur:
        cur.execute(f'DROP DATABASE IF EXISTS "{name}"')
    c.close()


def test_ensure_database_disabled(monkeypatch):
    from tcmagent import db
    _settings(monkeypatch, DATABASE_URL="postgresql://u@127.0.0.1:1/none", PG_AUTO_CREATE="false")
    assert db.ensure_database() is False             # 关闭时不连接、不报错


def test_ensure_database_unreachable_not_masked(monkeypatch):
    """端口不通属于连接错误，必须原样抛出，不能被当成“库不存在”而去建库。"""
    import psycopg2
    from tcmagent import db
    _settings(monkeypatch, DATABASE_URL="postgresql://u@127.0.0.1:1/none", PG_AUTO_CREATE="true")
    with pytest.raises(psycopg2.OperationalError):
        db.ensure_database()


# ---------------------------------------------------------------- 联网检索 / 抓取
class FakeResp:
    def __init__(self, status=200, data=None):
        self.status_code = status
        self._data = data if data is not None else {}
        self.content = b"x"
        self.request = httpx.Request("POST", "https://x")

    def json(self):
        return self._data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=self.request, response=self)


@pytest.fixture
def web(monkeypatch):
    _settings(monkeypatch, DEEPSEEK_API_KEY="sk-test", DEEPSEEK_BASE_URL="https://api.deepseek.test",
              DEEPSEEK_SEARCH_ENABLED="true", DEEPSEEK_SEARCH_MODE="supplement", DEEPSEEK_FETCH_ENABLED="true",
              DEEPSEEK_FETCH_LIMIT="2", DEEPSEEK_FETCH_MIN_SNIPPET="50", DEEPSEEK_SEARCH_RETRIES="1", DEEPSEEK_FETCH_RETRIES="0")
    from tcmagent.core import websearch
    monkeypatch.setattr(websearch.time, "sleep", lambda *_: None)
    monkeypatch.setattr(websearch, "is_safe_url", lambda u: u.startswith("http") and "internal" not in u)
    calls = []
    return websearch, calls


def test_search_request_shape(web, monkeypatch):
    websearch, calls = web

    def post(url, json=None, headers=None, timeout=None):
        calls.append((url, json, headers))
        return FakeResp(data={"results": [{"url": "https://a.test/1", "title": "桂枝汤方义", "content": "x" * 120, "site_name": "A站"}]})
    monkeypatch.setattr(websearch.httpx, "post", post)
    ev = websearch.search_evidence("伤寒论 桂枝汤 方义")
    url, body, headers = calls[0]
    assert url == "https://api.deepseek.test/v1/tools/search" and body["query"].startswith("伤寒论") and body["count"] >= 1
    assert headers["Authorization"] == "Bearer sk-test"
    assert ev[0].kind == "web" and ev[0].source == "A站" and ev[0].ref == "https://a.test/1" and "联网参考" in ev[0].text


def test_short_snippet_triggers_fetch_up_to_limit(web, monkeypatch):
    websearch, calls = web
    results = [{"url": f"https://a.test/{i}", "title": f"t{i}", "content": "短", "site_name": "A"} for i in range(4)]

    def post(url, json=None, headers=None, timeout=None):
        calls.append(url)
        if url.endswith("/v1/tools/search"):
            return FakeResp(data={"results": results})
        return FakeResp(data={"title": "全文", "content": "正文" * 100})
    monkeypatch.setattr(websearch.httpx, "post", post)
    ev = websearch.search_evidence("q")
    assert sum(u.endswith("/v1/tools/fetch") for u in calls) == 2          # FETCH_LIMIT=2
    assert len(ev) == 4 and sum("正文" in e.text for e in ev) == 2


def test_retry_then_degrade(web, monkeypatch):
    websearch, calls = web

    def post(url, json=None, headers=None, timeout=None):
        calls.append(url)
        return FakeResp(status=429)
    monkeypatch.setattr(websearch.httpx, "post", post)
    assert websearch.web_search("q") == []           # 重试后降级为空，不抛异常
    assert len(calls) == 2                           # 1 次 + 1 次重试


def test_4xx_not_retried(web, monkeypatch):
    websearch, calls = web
    monkeypatch.setattr(websearch.httpx, "post", lambda *a, **k: (calls.append(1), FakeResp(status=401))[1])
    assert websearch.web_search("q") == []
    assert len(calls) == 1


def test_timeout_degrades(web, monkeypatch):
    websearch, _ = web

    def post(*a, **k):
        raise httpx.ReadTimeout("slow")
    monkeypatch.setattr(websearch.httpx, "post", post)
    assert websearch.web_search("q") == []
    assert websearch.web_fetch("https://a.test/x")["content"] == ""


def test_fetch_rejects_internal_urls(monkeypatch):
    _settings(monkeypatch, DEEPSEEK_API_KEY="sk-test", DEEPSEEK_FETCH_ENABLED="true")
    from tcmagent.core import websearch
    called = []
    monkeypatch.setattr(websearch.httpx, "post", lambda *a, **k: called.append(1))
    for u in ("http://127.0.0.1:8000/x", "http://localhost/x", "http://169.254.169.254/latest", "file:///etc/passwd", "ftp://a.test/x", "http://10.0.0.5/x"):
        assert websearch.web_fetch(u)["content"] == "", u
    assert not called


def test_unsafe_result_urls_are_dropped(web, monkeypatch):
    websearch, _ = web
    monkeypatch.setattr(websearch.httpx, "post", lambda *a, **k: FakeResp(data={"results": [
        {"url": "http://internal.host/a", "title": "bad", "content": "x" * 100},
        {"url": "https://ok.test/a", "title": "good", "content": "y" * 100}]}))
    ev = websearch.search_evidence("q")
    assert [e.title for e in ev] == ["good"]


def test_search_disabled_makes_no_requests(monkeypatch):
    _settings(monkeypatch, DEEPSEEK_API_KEY="sk-test", DEEPSEEK_SEARCH_MODE="off")
    from tcmagent.core import websearch
    monkeypatch.setattr(websearch.httpx, "post", lambda *a, **k: pytest.fail("不应发请求"))
    assert websearch.web_search("q") == []


def test_query_truncated_to_128(web, monkeypatch):
    websearch, calls = web
    monkeypatch.setattr(websearch.httpx, "post", lambda url, json=None, **k: (calls.append(json), FakeResp(data={"results": []}))[1])
    websearch.web_search("伤" * 300)
    assert len(calls[0]["query"]) == 128


# ---------------------------------------------------------------- Agent 集成：模式与隐私
def test_agent_web_query_has_no_personal_info(agent, monkeypatch):
    from tcmagent.models import AgentReply, FormulaCandidate
    from tcmagent.core.planner import Plan
    r = AgentReply(session_id="s", intent="recommend", answer="x", extracted={"present": {"发热": "发热", "汗出": "汗出"}},
                   candidates=[FormulaCandidate(name="桂枝汤", score=1, confidence=.5)])
    q = agent._web_query(r, Plan("recommend", formulas=[]))
    assert "桂枝汤" in q and "伤寒论" in q and "发热" in q
    for secret in ("岁", "孕", "手机", "高血压"):
        assert secret not in q


@pytest.mark.parametrize("mode,n_local,expect_call", [("fallback", 3, False), ("fallback", 0, True), ("supplement", 3, True), ("primary", 3, True)])
def test_agent_search_mode(agent, monkeypatch, mode, n_local, expect_call):
    from tcmagent.models import AgentReply, Evidence, FormulaCandidate, TraceStep
    from tcmagent.core.planner import Plan
    _settings(monkeypatch, DEEPSEEK_API_KEY="sk-test", DEEPSEEK_SEARCH_ENABLED="true", DEEPSEEK_SEARCH_MODE=mode)
    agent.settings = config.get_settings()
    hits = []
    monkeypatch.setattr("tcmagent.core.websearch.search_evidence",
                        lambda q, ori_question="": (hits.append(q), [Evidence(kind="web", source="W", title="w", ref="https://w.test", text="web")])[1])
    local = [Evidence(kind="book", source="b", title=str(i), ref=str(i), text="t") for i in range(n_local)]
    reply = AgentReply(session_id="s", intent="explain", answer="x", evidence=local, candidates=[FormulaCandidate(name="桂枝汤", score=1, confidence=.5)])
    trace: list[TraceStep] = []
    agent._augment_with_web(reply, Plan("explain", formulas=["桂枝汤"]), trace, lambda e: None)
    assert bool(hits) == expect_call
    if expect_call:
        kinds = [e.kind for e in reply.evidence]
        assert "web" in kinds
        if n_local:                                  # 本地证据为空时联网结果自然排第一，此时不比较顺序
            assert (kinds[0] == "web") == (mode == "primary")


def test_web_results_never_affect_scoring(agent, monkeypatch):
    """联网结果只进证据，不得改变候选与置信度。"""
    from tcmagent.models import AskRequest
    base = agent.ask(AskRequest(question="发热恶寒，无汗而喘，头痛身痛，脉浮紧", user_id="w1"))
    _settings(monkeypatch, DEEPSEEK_API_KEY="sk-test", DEEPSEEK_SEARCH_ENABLED="true", DEEPSEEK_SEARCH_MODE="supplement")
    agent.settings = config.get_settings()
    from tcmagent.models import Evidence
    monkeypatch.setattr("tcmagent.core.websearch.search_evidence",
                        lambda q, ori_question="": [Evidence(kind="web", source="W", title="任意内容 白虎汤 四逆汤", ref="https://w.test", text="白虎汤")])
    monkeypatch.setattr(agent.llm, "chat", lambda *a, **k: None)       # 不调用 LLM
    withweb = agent.ask(AskRequest(question="发热恶寒，无汗而喘，头痛身痛，脉浮紧", user_id="w2"))
    assert [(c.name, c.confidence) for c in withweb.candidates] == [(c.name, c.confidence) for c in base.candidates]
    assert any(e.kind == "web" for e in withweb.evidence)


# ---------------------------------------------------------------- LLM 回退
def test_llm_empty_content_returns_none(monkeypatch):
    _settings(monkeypatch, DEEPSEEK_API_KEY="sk-test")
    from tcmagent.core.llm import LLMClient

    class Msg: content = ""
    class Ch: message = Msg(); finish_reason = "length"
    class Resp: choices = [Ch()]
    c = LLMClient()
    monkeypatch.setattr(c, "_get", lambda: type("C", (), {"chat": type("X", (), {"completions": type("Y", (), {"create": staticmethod(lambda **k: Resp())})})})())
    assert c.chat([{"role": "user", "content": "hi"}]) is None


def test_llm_truncated_is_rejected(monkeypatch):
    _settings(monkeypatch, DEEPSEEK_API_KEY="sk-test")
    from tcmagent.core.llm import LLMClient

    class Msg: content = "半截回答"
    class Ch: message = Msg(); finish_reason = "length"
    class Resp: choices = [Ch()]
    c = LLMClient()
    monkeypatch.setattr(c, "_get", lambda: type("C", (), {"chat": type("X", (), {"completions": type("Y", (), {"create": staticmethod(lambda **k: Resp())})})})())
    assert c.chat([{"role": "user", "content": "hi"}]) is None


def test_llm_reasoning_budget_added(monkeypatch):
    _settings(monkeypatch, DEEPSEEK_API_KEY="sk-test")
    from tcmagent.core.llm import LLMClient
    seen = {}

    class Msg: content = "完整回答"
    class Ch: message = Msg(); finish_reason = "stop"
    class Resp: choices = [Ch()]

    def create(**k):
        seen.update(k)
        return Resp()
    c = LLMClient()
    monkeypatch.setattr(c, "_get", lambda: type("C", (), {"chat": type("X", (), {"completions": type("Y", (), {"create": staticmethod(create)})})})())
    assert c.chat([{"role": "user", "content": "hi"}], max_tokens=1000) == "完整回答"
    assert seen["max_tokens"] == 1000 + c.s.llm_reasoning_budget
