-- TCMRx Agent 数据库结构（PostgreSQL 14+，需要 pgvector 扩展）
-- 嵌入维度 __DIM__ 在执行时由 db.py 替换。

CREATE EXTENSION IF NOT EXISTS vector;

-- ===================== 专业知识库（结构化） =====================
CREATE TABLE IF NOT EXISTS kb_formulas (
    name     TEXT PRIMARY KEY,
    channel  TEXT,
    data     JSONB NOT NULL            -- 组成、方后注、条文出处、辨证画像
);

CREATE TABLE IF NOT EXISTS kb_herbs (
    name TEXT PRIMARY KEY,
    data JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS kb_clauses (
    no      INT PRIMARY KEY,           -- 《伤寒论》条号 1-398
    channel TEXT,
    text    TEXT NOT NULL,
    data    JSONB NOT NULL
);

CREATE TABLE IF NOT EXISTS kb_meta (
    key   TEXT PRIMARY KEY,            -- families / modifications / annotations / dose_notes / ingest_info
    value JSONB NOT NULL
);

-- ===================== 知识图谱 =====================
CREATE TABLE IF NOT EXISTS kg_nodes (
    id    SERIAL PRIMARY KEY,
    type  TEXT NOT NULL,               -- Formula | Herb | Feature | Channel | Clause | Pathogenesis | Treatment | Family
    name  TEXT NOT NULL,
    props JSONB NOT NULL DEFAULT '{}',
    UNIQUE (type, name)
);

CREATE TABLE IF NOT EXISTS kg_edges (
    id     SERIAL PRIMARY KEY,
    src    INT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
    dst    INT NOT NULL REFERENCES kg_nodes(id) ON DELETE CASCADE,
    rel    TEXT NOT NULL,              -- COMPOSED_OF | TREATS | IN_CHANNEL | CITED_IN | DERIVED_FROM | MODIFIES | CAUSED_BY | CONTRAINDICATED_FOR | CONTRASTS_WITH
    weight REAL NOT NULL DEFAULT 1,
    props  JSONB NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS kg_edges_src ON kg_edges (src, rel);
CREATE INDEX IF NOT EXISTS kg_edges_dst ON kg_edges (dst, rel);

-- ===================== RAG 文档块 + 向量 =====================
CREATE TABLE IF NOT EXISTS kb_chunks (
    id        SERIAL PRIMARY KEY,
    doc_type  TEXT NOT NULL,           -- clause | formula | family | modification | book
    source    TEXT NOT NULL,           -- 书名 / 来源
    title     TEXT,
    ref       TEXT,                    -- 条号等定位信息
    content   TEXT NOT NULL,
    meta      JSONB NOT NULL DEFAULT '{}',
    embedding vector(__DIM__)
);
CREATE INDEX IF NOT EXISTS kb_chunks_type ON kb_chunks (doc_type);

-- ===================== Agent 记忆 =====================
CREATE TABLE IF NOT EXISTS mem_session (       -- 短期/工作记忆：槽位、焦点方剂、最近一次推荐
    session_id TEXT PRIMARY KEY,
    user_hash  TEXT NOT NULL,
    state      JSONB NOT NULL DEFAULT '{}',
    summary    TEXT NOT NULL DEFAULT '',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS mem_turns (         -- 会话逐轮记录（脱敏后）
    id         BIGSERIAL PRIMARY KEY,
    session_id TEXT NOT NULL,
    role       TEXT NOT NULL,
    content    TEXT NOT NULL,
    meta       JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS mem_turns_session ON mem_turns (session_id, id);

CREATE TABLE IF NOT EXISTS mem_long (          -- 长期记忆：学习画像、历史咨询摘要（带向量，可语义召回）
    id         BIGSERIAL PRIMARY KEY,
    user_hash  TEXT NOT NULL,
    kind       TEXT NOT NULL,                  -- episode | profile | studied
    content    TEXT NOT NULL,
    meta       JSONB NOT NULL DEFAULT '{}',
    embedding  vector(__DIM__),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS mem_long_user ON mem_long (user_hash, kind);

-- ===================== 审计（哈希链） =====================
CREATE TABLE IF NOT EXISTS agent_audit (
    id         BIGSERIAL PRIMARY KEY,
    ts         TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_hash  TEXT,
    session_id TEXT,
    event      TEXT NOT NULL,
    payload    JSONB NOT NULL DEFAULT '{}',
    prev_hash  TEXT,
    hash       TEXT NOT NULL
);
