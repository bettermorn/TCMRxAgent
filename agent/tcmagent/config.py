"""集中配置。

读取顺序（后者不覆盖前者，即环境变量优先）：
  进程环境变量  >  <项目根>/config.env  >  <项目根>/.env  >  agent/.env  >  默认值

config.env 里可直接使用：
  PGHOST / PGPORT / PGUSER / PGPASSWORD / PGDATABASE      → 拼出数据库连接（也可直接给 DATABASE_URL）
  DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL / DEEPSEEK_MODEL    → 大语言模型
  DEEPSEEK_SEARCH_* / DEEPSEEK_FETCH_*                     → DeepSeek 联网检索 / 网页抓取
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlparse

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]          # .../agent
REPO_ROOT = ROOT.parent                              # 项目根目录
DATA_DIR = Path(__file__).resolve().parent / "knowledge" / "data"


def _alias(*names: str) -> Any:
    return Field(default=None, validation_alias=AliasChoices(*names))


class Settings(BaseSettings):
    # 靠后的文件优先级更高；环境变量始终最高
    model_config = SettingsConfigDict(
        env_file=(str(ROOT / ".env"), str(REPO_ROOT / ".env"), str(REPO_ROOT / "config.env")),
        extra="ignore",
        populate_by_name=True,
    )

    # --- 数据库（PostgreSQL + pgvector） ---
    database_url_raw: str | None = _alias("DATABASE_URL")
    pg_host: str = Field(default="localhost", validation_alias=AliasChoices("PGHOST", "TCM_PGHOST"))
    pg_port: int = Field(default=5432, validation_alias=AliasChoices("PGPORT", "TCM_PGPORT"))
    pg_user: str = Field(default="postgres", validation_alias=AliasChoices("PGUSER", "TCM_PGUSER"))
    pg_password: str = Field(default="", validation_alias=AliasChoices("PGPASSWORD", "TCM_PGPASSWORD"))
    # 注意：config.env 里的 PGDATABASE 可能是其他项目遗留的库名，故本项目只认 TCM_PGDATABASE（默认 tcmrx）
    pg_database: str = Field(default="tcmrx", validation_alias=AliasChoices("TCM_PGDATABASE"))
    pg_auto_create: bool = Field(default=True, validation_alias=AliasChoices("PG_AUTO_CREATE"))
    pg_maintenance_db: str = Field(default="postgres", validation_alias=AliasChoices("PG_MAINTENANCE_DB"))

    # --- 知识库源文件 ---
    formula_md: str = str(REPO_ROOT / "伤寒论方剂整理.md")
    shanghan_txt: str = str(REPO_ROOT / "457-伤寒论.txt")
    extra_corpus_dir: str = str(REPO_ROOT / "corpus")   # 可选：额外古籍 .txt

    # --- 嵌入 ---
    embedding_provider: str = "hash"          # hash | openai
    embedding_dim: int = 384
    embedding_model: str = "BAAI/bge-m3"      # provider=openai 时使用
    embedding_base_url: str = ""
    embedding_api_key: str = ""

    # --- LLM（OpenAI 兼容协议；默认读取 DEEPSEEK_*，也兼容旧的 LLM_*）。为空则使用纯规则/模板模式 ---
    llm_api_key: str = Field(default="", validation_alias=AliasChoices("DEEPSEEK_API_KEY", "LLM_API_KEY"))
    llm_base_url: str = Field(default="https://api.deepseek.com", validation_alias=AliasChoices("DEEPSEEK_BASE_URL", "LLM_BASE_URL"))
    llm_model: str = Field(default="deepseek-chat", validation_alias=AliasChoices("DEEPSEEK_MODEL", "LLM_MODEL"))
    llm_timeout: float = 90.0
    llm_reasoning_budget: int = 3000          # 推理模型的思考额外占用的 token 预算
    planner_mode: str = "rule"                # rule | llm（llm 失败自动回退 rule）

    # --- DeepSeek 联网检索 / 网页抓取（POST {base}/v1/tools/search | /v1/tools/fetch） ---
    web_search_enabled: bool = Field(default=True, validation_alias=AliasChoices("DEEPSEEK_SEARCH_ENABLED"))
    # off 不用 | supplement 本地古籍之外补充联网结果 | fallback 本地证据不足时才联网 | primary 联网优先
    web_search_mode: str = Field(default="fallback", validation_alias=AliasChoices("DEEPSEEK_SEARCH_MODE"))
    web_search_count: int = Field(default=5, validation_alias=AliasChoices("DEEPSEEK_SEARCH_COUNT"))
    web_search_timeout: float = Field(default=15.0, validation_alias=AliasChoices("DEEPSEEK_SEARCH_TIMEOUT"))
    web_search_retries: int = Field(default=1, validation_alias=AliasChoices("DEEPSEEK_SEARCH_RETRIES"))
    web_search_need_content: bool = Field(default=False, validation_alias=AliasChoices("DEEPSEEK_SEARCH_NEED_CONTENT"))
    web_fetch_enabled: bool = Field(default=True, validation_alias=AliasChoices("DEEPSEEK_FETCH_ENABLED"))
    web_fetch_limit: int = Field(default=2, validation_alias=AliasChoices("DEEPSEEK_FETCH_LIMIT"))
    web_fetch_min_snippet: int = Field(default=200, validation_alias=AliasChoices("DEEPSEEK_FETCH_MIN_SNIPPET"))
    web_fetch_timeout: float = Field(default=20.0, validation_alias=AliasChoices("DEEPSEEK_FETCH_TIMEOUT"))
    web_fetch_retries: int = Field(default=1, validation_alias=AliasChoices("DEEPSEEK_FETCH_RETRIES"))

    # --- 服务 ---
    internal_key: str = ""                    # 与 Node 后台共享的内部调用密钥（为空则不校验）
    cors_origins: str = "*"
    user_hash_salt: str = "tcmrx-dev-salt"

    # --- Agent 行为 ---
    min_confidence: float = 0.22              # 低于该值不给出方剂，只追问
    top_k_formulas: int = 3

    database_url: str = ""                    # 计算得出，见 _compose_database_url

    @model_validator(mode="after")
    def _compose_database_url(self) -> "Settings":
        if self.database_url_raw:
            self.database_url = self.database_url_raw
        else:
            auth = quote(self.pg_user, safe="")
            if self.pg_password:
                auth += ":" + quote(self.pg_password, safe="")
            self.database_url = f"postgresql://{auth}@{self.pg_host}:{self.pg_port}/{quote(self.pg_database, safe='')}"
        return self

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_api_key)

    @property
    def web_search_active(self) -> bool:
        return bool(self.llm_api_key) and self.web_search_enabled and self.web_search_mode != "off"

    @property
    def web_fetch_active(self) -> bool:
        return bool(self.llm_api_key) and self.web_fetch_enabled


def parse_database_url(url: str) -> dict[str, Any]:
    """postgresql://user:pass@host:port/db → 连接参数字典。"""
    u = urlparse(url)
    return {
        "host": u.hostname or "localhost",
        "port": u.port or 5432,
        "user": unquote(u.username) if u.username else None,
        "password": unquote(u.password) if u.password else None,
        "dbname": unquote(u.path.lstrip("/")) or "postgres",
    }


@lru_cache
def get_settings() -> Settings:
    return Settings()
