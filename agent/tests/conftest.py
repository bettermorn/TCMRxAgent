"""测试夹具。

- 单元测试：不需要数据库（直接从源文件构建知识库）。
- 集成测试：需要 PostgreSQL + pgvector。优先使用环境变量 TEST_DATABASE_URL；
  否则尝试用 pgserver（pip 包，内嵌 PostgreSQL+pgvector，仅 Unix socket）自动拉起；都没有则跳过。
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# 测试必须与外部服务隔离：config.env 里可能有真实 DeepSeek 密钥，这里强制关闭（环境变量优先级最高），
# 否则测试会真实调用 LLM / 联网，既慢又花钱，结果也不确定。需要 LLM 的测试自行 monkeypatch。
for _k in ("DEEPSEEK_API_KEY", "LLM_API_KEY", "INTERNAL_KEY"):
    os.environ[_k] = ""
os.environ["DEEPSEEK_SEARCH_ENABLED"] = "false"
os.environ["DEEPSEEK_FETCH_ENABLED"] = "false"
os.environ.setdefault("EMBEDDING_PROVIDER", "hash")


@pytest.fixture(scope="session")
def kb():
    from tcmagent.knowledge.kb import assemble
    from tcmagent.knowledge.parser import load_all
    from tcmagent.config import get_settings
    s = get_settings()
    return assemble(load_all(s.formula_md, s.shanghan_txt))


@pytest.fixture(scope="session")
def extractor(kb):
    from tcmagent.core.extractor import SymptomExtractor
    return SymptomExtractor(kb)


@pytest.fixture(scope="session")
def engine(kb):
    from tcmagent.core.syndrome import SyndromeEngine
    return SyndromeEngine(kb)


@pytest.fixture(scope="session")
def guard(kb):
    from tcmagent.core.guardrails import Guardrails
    return Guardrails(kb)


@pytest.fixture(scope="session")
def pg_url():
    url = os.environ.get("TEST_DATABASE_URL")
    if url:
        return url
    try:
        import pgserver  # type: ignore
    except Exception:
        pytest.skip("没有 TEST_DATABASE_URL，也未安装 pgserver，跳过集成测试")
    d = Path(tempfile.gettempdir()) / "tcmrx_pgserver_test"
    srv = pgserver.get_server(d, cleanup_mode=None)
    return srv.get_uri()


@pytest.fixture(scope="session")
def db_ready(pg_url):
    """摄取一次知识库（不含额外古籍，加快速度），供集成测试复用。"""
    os.environ["DATABASE_URL"] = pg_url
    from tcmagent import config, db
    config.get_settings.cache_clear()
    db.reset_pool()
    from tcmagent.knowledge import ingest, kb as kbmod
    kbmod.reset_kb()
    ingest.run(reset=True, with_corpus=False, verbose=False)
    kbmod.reset_kb()
    yield pg_url


@pytest.fixture(scope="session")
def agent(db_ready):
    from tcmagent.core.agent import TCMAgent
    return TCMAgent()
