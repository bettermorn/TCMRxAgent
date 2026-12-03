"""PostgreSQL 访问层（psycopg2 连接池 + 向量字面量工具）。"""
from __future__ import annotations

import contextlib
import json
import logging
import re
import threading
from pathlib import Path
from typing import Any, Iterator, Sequence
from urllib.parse import quote

import psycopg2
import psycopg2.errors
import psycopg2.extras
import psycopg2.pool

from .config import get_settings, parse_database_url

SCHEMA_FILE = Path(__file__).parent / "sql" / "schema.sql"

_pool: psycopg2.pool.ThreadedConnectionPool | None = None
_pool_dsn: str | None = None
_dsn_override: str | None = None      # 校正后的连接串（如占位角色回退后）
_lock = threading.Lock()


def _compose_dsn(host: str, port: int, user: str, password: str | None, dbname: str) -> str:
    auth = quote(user, safe="")
    if password:
        auth += ":" + quote(password, safe="")
    return f"postgresql://{auth}@{host}:{port}/{quote(dbname, safe='')}"


def _dsn_hint(exc: Exception) -> str:
    """psycopg2 对非 ASCII 密码只会抛 invalid dsn，这里补一句能照着改的提示。"""
    msg = str(exc)
    if "invalid dsn" in msg or ("missing" in msg and "after" in msg):
        return (
            "\n连接串里的密码可能含非 ASCII 字符（模板中的「密码」只是占位符，不是真实密码）。"
            "\n本机 trust 认证可留空，例如：DATABASE_URL=postgresql://postgres@localhost:5432/tcmrx"
        )
    return ""


def _make_pool(dsn: str) -> psycopg2.pool.ThreadedConnectionPool:
    try:
        return psycopg2.pool.ThreadedConnectionPool(1, 10, dsn)
    except psycopg2.ProgrammingError as e:
        raise RuntimeError(f"数据库连接串无效：{e}{_dsn_hint(e)}") from e


def get_pool() -> psycopg2.pool.ThreadedConnectionPool:
    global _pool, _pool_dsn
    dsn = _dsn_override or get_settings().database_url
    with _lock:
        if _pool is None or _pool_dsn != dsn:
            if _pool is not None:
                _pool.closeall()
            _pool = _make_pool(dsn)
            _pool_dsn = dsn
        return _pool


def reset_pool() -> None:
    global _pool, _pool_dsn
    with _lock:
        if _pool is not None:
            _pool.closeall()
        _pool, _pool_dsn = None, None


@contextlib.contextmanager
def connection() -> Iterator[psycopg2.extensions.connection]:
    pool = get_pool()
    conn = pool.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)


@contextlib.contextmanager
def cursor(dict_rows: bool = True) -> Iterator[psycopg2.extensions.cursor]:
    with connection() as conn:
        factory = psycopg2.extras.RealDictCursor if dict_rows else None
        with conn.cursor(cursor_factory=factory) as cur:
            yield cur


def fetchall(sql: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
    with cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())


def fetchone(sql: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
    with cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def execute(sql: str, params: Sequence[Any] | None = None) -> None:
    with cursor() as cur:
        cur.execute(sql, params)


def jdump(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def vec_literal(vec: Sequence[float]) -> str:
    """pgvector 文本字面量，例如 '[0.1,0.2]'。"""
    return "[" + ",".join(f"{float(x):.6f}" for x in vec) + "]"


def init_schema() -> None:
    ensure_database()
    dim = get_settings().embedding_dim
    sql = SCHEMA_FILE.read_text(encoding="utf-8").replace("__DIM__", str(dim))
    try:
        with cursor(dict_rows=False) as cur:
            cur.execute(sql)
    except psycopg2.errors.UndefinedFile as e:
        raise RuntimeError("PostgreSQL 未安装 pgvector 扩展，请安装后重试（macOS: brew install pgvector；"
                           "Docker: 使用 pgvector/pgvector 镜像）") from e
    except psycopg2.errors.InsufficientPrivilege as e:
        raise RuntimeError("创建 vector 扩展需要超级用户权限，请先执行：CREATE EXTENSION vector;") from e


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


_DB_MISSING = re.compile(r'数据库\s+"([^"]+)"\s+不存在|database\s+"([^"]+)"\s+does not exist')
_ROLE_MISSING = re.compile(r'角色\s+"([^"]+)"\s+不存在|role\s+"([^"]+)"\s+does not exist')


def _match(regex: re.Pattern[str], exc: Exception) -> str | None:
    m = regex.search(str(exc))
    return next((g for g in (m.groups() if m else ()) if g), None)


def ensure_database() -> bool:
    """目标数据库不存在时自动创建；已存在则跳过。返回是否新建。

    连接维护库（PG_MAINTENANCE_DB，默认 postgres，失败再试 template1），检查 pg_database 后 CREATE DATABASE。
    PG_AUTO_CREATE=false 时不做任何事。需要账号具备 CREATEDB 权限；没有权限时给出明确的手动建库提示。
    """
    s = get_settings()
    if not s.pg_auto_create:
        return False
    p = parse_database_url(s.database_url)
    target = p["dbname"]
    state = {"user": p["user"], "password": p["password"]}

    def _raw(dbname: str):
        return psycopg2.connect(host=p["host"], port=p["port"], user=state["user"],
                                password=state["password"], dbname=dbname, connect_timeout=10)

    def connect(dbname: str):
        try:
            return _raw(dbname)
        except psycopg2.ProgrammingError as e:
            raise RuntimeError(f"数据库连接串无效：{e}{_dsn_hint(e)}") from e
        except psycopg2.OperationalError as e:
            # 角色不存在通常是 DATABASE_URL 里残留了模板占位角色（如 tcm）。
            # 此时用 PGUSER（默认 postgres）再试一次，并明确告知，而不是让它表现成“库不存在”。
            role = _match(_ROLE_MISSING, e)
            fallback = (s.pg_user or "").strip()
            if role and state["user"] == p["user"] and fallback and fallback != role:
                logging.getLogger("tcmagent.db").warning(
                    "连接角色 %r 不存在，改用 PGUSER=%r 重试；请检查 DATABASE_URL 是否残留占位角色", role, fallback)
                state["user"], state["password"] = fallback, (s.pg_password or None)
                global _dsn_override
                _dsn_override = _compose_dsn(p["host"], p["port"], fallback, s.pg_password or None, target)
                return _raw(dbname)
            raise

    # 先直连目标库：能连上说明已存在，避免无谓地需要维护库权限
    try:
        connect(target).close()
        return False
    except psycopg2.OperationalError as e:
        if not _match(_DB_MISSING, e):
            raise   # 角色不存在/认证失败/网络不通等：原样抛出，不误判成“库不存在”

    last: Exception | None = None
    conn = None
    for maint in dict.fromkeys([s.pg_maintenance_db, "postgres", "template1"]):
        try:
            conn = connect(maint)
            break
        except psycopg2.OperationalError as e:
            last = e
    if conn is None:
        raise RuntimeError(f"数据库 {target} 不存在，且无法以角色 {state['user']!r} 连接维护库以自动创建：{last}") from last
    try:
        conn.autocommit = True           # CREATE DATABASE 不能在事务里执行
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname=%s", (target,))
            if cur.fetchone():
                return False
            try:
                cur.execute(f"CREATE DATABASE {_quote_ident(target)}")
            except psycopg2.errors.DuplicateDatabase:   # 并发启动时被别的进程抢先创建
                return False
            except psycopg2.errors.InsufficientPrivilege as e:
                raise RuntimeError(f"账号 {state['user']} 没有 CREATEDB 权限，请手动执行：createdb {target}") from e
        logging.getLogger("tcmagent.db").info("数据库不存在，已自动创建：%s", target)
        return True
    finally:
        conn.close()


def drop_all_knowledge() -> None:
    """重建知识库时调用（保留记忆与审计表）。"""
    with cursor(dict_rows=False) as cur:
        cur.execute("TRUNCATE kg_edges, kg_nodes, kb_chunks, kb_formulas, kb_herbs, kb_clauses, kb_meta RESTART IDENTITY CASCADE")


def is_ready() -> bool:
    try:
        row = fetchone("SELECT count(*) AS n FROM kb_formulas")
        return bool(row and row["n"] > 0)
    except Exception:
        return False
