# TCMRx —— 中医处方 Agent（《伤寒论》方证学习助手）

面向**中医初学者**的 Web 应用：用户用自然语言描述症状、舌脉和患者情况，Agent 给出《伤寒论》中可能对应的方剂，并**说明开方原因**（症状—条文—病机—方义—易混鉴别—禁忌）；用户还可以针对方剂继续追问组成、方义、加减、出处、禁忌和相近方的区别。

> **定位与免责声明**：这是教学辅助工具，不是诊疗系统。它不替代执业中医师，不给出现代克数剂量（只引用原文"两/升/枚"），也不建议自行抓药服药。急危重症会被拦截并引导就医。

---

## 1. 功能一览

| 功能 | 说明 |
|---|---|
| 症状求方 | 抽取症状/否定症状/脉舌 → 对 112 首方做可解释打分 → 给出 Top-3，并逐项列出"哪条症状对应方证的哪个要点" |
| 开方理由 | 症状—方证对应、《伤寒论》条文依据、病机治法、君臣佐使、易混方鉴别、与当前病例不吻合之处、还需确认的信息 |
| 追问 | 信息不足或前两名接近时，生成**能区分候选方**的追问，而不是硬给结论 |
| 方剂追问 | 为什么用 / 比较 / 加减 / 药物作用 / 出处条文 / 禁忌；支持"它""这个方"指代 |
| 多轮记忆 | 同一会话内症状累积；跨会话记录学习过的方剂 |
| 方剂百科 | 浏览 112 首方：组成、条文、方族来历、变方、鉴别、知识图谱 |
| 透明度 | 前端可查看检索证据、知识图谱子图、**Agent 执行轨迹**（任务拆解→工具调用→结果） |
| 隐私 | 游客/登录两种身份；PII 脱敏；一键删除个人数据（含长期记忆） |

## 2. 架构

```
┌────────────┐   /api (JWT/匿名ID, 限流, SSE)   ┌──────────────┐   内部密钥    ┌─────────────────────────┐
│ React 前端 │ ───────────────────────────────▶ │ Node 后台    │ ────────────▶ │ Python Agent (FastAPI)  │
│ Vite       │ ◀─────────── SSE 流 ──────────── │ Express BFF  │ ◀──────────── │                         │
└────────────┘                                   │ 会话/消息/反馈│               │  护栏→记忆→抽取→规划    │
                                                 └──────┬───────┘               │  →工具(辨证/RAG/KG/安全)│
                                                        │                       │  →合成→输出护栏→审计    │
                                                        ▼                       └───────────┬─────────────┘
                                              ┌──────────────────────────────────────────────▼───────┐
                                              │ PostgreSQL + pgvector                                  │
                                              │ app_*  业务表（用户/会话/消息/反馈）                    │
                                              │ kb_*   专业知识库（方剂/药物/条文/文本块+向量）          │
                                              │ kg_*   知识图谱（节点/边）                              │
                                              │ mem_*  记忆（会话状态/逐轮/长期向量）  agent_audit 审计链 │
                                              └────────────────────────────────────────────────────────┘
```

### Agent 的五个基本组成

| 组成 | 位置 | 实现 |
|---|---|---|
| **任务拆解** | `core/planner.py` | 规则规划（默认）识别意图并拆为子任务（如 `extract→rank→kg_expand→retrieve→clauses→safety_review`）；`PLANNER_MODE=llm` 时由 LLM 规划，**只允许白名单工具**，失败回退规则 |
| **工具调用** | `core/tools.py`, `core/agent.py` | 注册表式工具（名称/描述/参数/耗时/错误统一处理），每次调用写入轨迹：`extract_symptoms` `rank_formulas` `kg_expand` `retrieve` `clauses` `safety_review` `herb_info` |
| **记忆** | `core/memory.py` | ① 工作记忆：会话槽位（已确认/否认症状、脉舌、患者信息、焦点方剂、已追问项）② 逐轮记录（脱敏）③ 长期记忆：咨询摘要向量 + 学习画像 |
| **护栏** | `core/guardrails.py` | 输入（急症/自伤/提示注入/越权停药）、用药安全（孕妇/儿童/老人/基础病/毒性药）、输出（剥离模型生成的克数、绝对化承诺、未经证据支持的条号与方名） |
| **专业知识库** | `knowledge/` | 见下 |

### RAG / 知识图谱 / 记忆如何协作

- **RAG**（`core/rag.py`）：pgvector 稠密检索 + 关键词稀疏检索 → RRF 融合 → 轻量重排（命中候选方加分、原文条文优先）。语料：398 条《伤寒论》原文、112 方档案与逐条方证、方族比较、方后注加减、林亿校注、鉴别要点，以及 `corpus/` 下的历代古籍（柯琴《伤寒来苏集》《伤寒论翼》、尤怡《伤寒贯珠集》、徐灵胎《伤寒论类方》、《金匮要略》、《金匮方歌括》、《汤头歌诀》、《神农本草经》）。
- **知识图谱**（`core/kg.py`，表 `kg_nodes/kg_edges`）：节点 Formula/Herb/Feature/Channel/Pathogenesis/Treatment/Family/Modification，关系 `COMPOSED_OF` `TREATS` `IN_CHANNEL` `DERIVED_FROM` `CONTRASTS_WITH` `HAS_MODIFICATION` `CONTRAINDICATED_FOR` 等。用于：方族来历（如"桂枝加葛根汤由桂枝汤加葛根"）、变方、两方鉴别、症状→方剂的反向召回、前端子图可视化。
- **记忆**：保证多轮追问时不丢病例；长期记忆用向量按语义召回历史咨询。

### 辨证打分（可解释，非黑箱）

`core/syndrome.py`：每个方剂有手工整理的**辨证画像**（`knowledge/data/profiles_*.json`）：方证、病机、治法、核心症状权重(1–3)、要求"无"的症状（如麻黄汤要求无汗）、排除症状、典型脉舌、君臣佐使、鉴别要点、禁忌、关键条文。
`得分 = Σ命中权重 + 近义部分分 + 脉舌加分 − 冲突/禁忌惩罚`；置信度＝覆盖率，并随证据量收敛（单一症状只会得到很低的置信度并触发追问）。**LLM 不参与打分**，医学结论可复现、可审计。

### LLM 与联网检索（可选，读取 `config.env`）

项目根目录的 `config.env` 里配置 `DEEPSEEK_API_KEY`（及可选的 `DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`）即可启用。未配置时使用模板生成回答，**全部功能可用**。

- **LLM 润色**：把已校验的结构化结论润色为更自然的文字。润色结果必须通过输出护栏（条号/方名须在本次检索证据或知识库内、不得含现代克数），不通过或被截断/为空时**自动回退模板**。兼容推理模型：会额外预留思考 token 预算（`llm_reasoning_budget`）。
- **联网检索（DeepSeek Search）与网页抓取（Fetch）**：`POST {DEEPSEEK_BASE_URL}/v1/tools/search`、`/v1/tools/fetch`，作为 Agent 工具 `web_search` 接入。由 `DEEPSEEK_SEARCH_MODE` 控制：`fallback`（默认，本地古籍证据不足才联网）/ `supplement`（总是补充）/ `primary`（联网结果排前）/ `off`。检索结果摘要过短时再用 Fetch 抓正文（最多 `DEEPSEEK_FETCH_LIMIT` 条）。
- **联网结果的边界**：只作为“联网参考”证据展示（附原文链接），**不参与辨证打分**，也不改变候选方剂与置信度；查询词只含"伤寒论 + 方名 + 规范化症状词"，**不会带用户原话、年龄、孕产、基础病等个人信息**；Fetch 会拒绝内网/本机/非 http(s) 地址（防 SSRF）；超时、429/5xx 会重试后静默降级为空，不影响主流程。

## 3. 数据来源与处理

| 来源 | 用途 |
|---|---|
| `伤寒论方剂整理.md`（提供） | 112 方的组成/煎服法/条文症状原文与白话、方族比较、方后注加减、林亿按语、剂量异文 → 由 `knowledge/parser.py` 解析 |
| `457-伤寒论.txt`（提供） | 398 条原文。GB18030 编码，含转码错字（如"大盒饭"→大便、"根据"→依），在解析时修正 |
| `corpus/*.txt` | 从公开仓库 [xiaopangxia/TCM-Ancient-Books](https://github.com/xiaopangxia/TCM-Ancient-Books) 下载的古籍文本（8 部），用于 RAG 补充历代注家论述 |
| `knowledge/data/*.json` | **手工整理**：症状词表（含口语别名与否定说法）、药物简表、六经概要、鉴别要点、安全规则、112 方辨证画像 |

> 手工整理部分（画像权重、药物性味、安全规则）是我依据《伤寒论》原文与通行教材观点归纳的，**未经中医专家审校**。上线给真实学习者之前，应由中医师审校，见 §8。

## 4. 目录结构

```
TCMRxAgent/
├── 伤寒论方剂整理.md  457-伤寒论.txt   # 提供的参考文件
├── corpus/                              # 额外古籍语料（RAG）
├── agent/                               # Python：Agent + FastAPI
│   ├── tcmagent/
│   │   ├── config.py db.py embedding.py models.py api.py cli.py
│   │   ├── sql/schema.sql               # 全部表结构（含 pgvector）
│   │   ├── knowledge/ parser.py ingest.py kb.py data/*.json
│   │   └── core/ agent.py planner.py extractor.py syndrome.py
│   │             guardrails.py rag.py kg.py memory.py audit.py
│   │             tools.py composer.py llm.py
│   ├── tests/  eval/run_eval.py  requirements.txt  Dockerfile
├── backend/                             # Node：Express BFF
│   └── src/ server.js app.js auth.js routes.js agentClient.js db.js config.js
├── frontend/                            # React + Vite
│   └── src/ App.jsx api.js Markdown.jsx components/*
├── docker-compose.yml  .env.example
```

## 5. 快速开始

### 方式 A：Docker（推荐）

```bash
# 编辑 config.env（所有环境变量集中在此；compose 也会读取它）
docker compose up --build
# 打开 http://localhost:3001
```
首次启动 Agent 会自动摄取知识库（约几秒~几十秒）。

### 方式 B：本地开发

前置：Python 3.10+、Node 18+、PostgreSQL 14+ 且安装 **pgvector** 扩展（`CREATE EXTENSION vector` 需要超级用户权限）。

**数据库会在启动时自动创建**（Python Agent 与 Node 后台都会做）：库不存在则连接维护库 `postgres` 创建，已存在则跳过；账号需有 `CREATEDB` 权限，否则会提示手动 `createdb`。认证失败、端口不通等错误会原样报出，不会被误判成"库不存在"。用 `PG_AUTO_CREATE=false` 可关闭。
**本项目的所有环境变量集中写在项目根目录 `config.env`**（数据库连接、服务端口与密钥、`DEEPSEEK_*`、联网检索、嵌入等，见文件内分组注释）。连接参数复用 `PGHOST/PGPORT/PGUSER/PGPASSWORD`，库名用 **`TCM_PGDATABASE`**（默认 `tcmrx`）；*不读取通用的 `PGDATABASE`*，因为共用的 `config.env` 里它常是其他项目的库名；也可直接设 `DATABASE_URL`。
配置优先级：进程环境变量 > `.env` > `config.env`。`config.env` 含真实密钥，已在 `.gitignore` 中排除，请勿提交；新环境可参照 `.env.example` 变量清单编写。

```bash
# 1) 数据库：无需手动创建（见上）；pgvector 扩展需已安装
#    Homebrew 用户注意：brew install pgvector 默认只装进 postgresql@17/@18。
#    若运行的是 postgresql@16，需针对它源码安装：
#      git clone --branch v0.8.7 https://github.com/pgvector/pgvector.git /tmp/pgvector-src
#      cd /tmp/pgvector-src && PG_CONFIG=/opt/homebrew/opt/postgresql@16/bin/pg_config make && make install

# 2) Python Agent
cd agent
pip install -r requirements.txt
export DATABASE_URL=postgresql://tcm:tcm@localhost:5432/tcmrx
python -m tcmagent.knowledge.ingest          # 建表 + 摄取知识库/图谱/向量
uvicorn tcmagent.api:app --port 8000

# 3) Node 后台（另开终端）
cd backend && npm install
DATABASE_URL=... AGENT_URL=http://localhost:8000 npm start      # :3001

# 4) 前端（另开终端）
cd frontend && npm install && npm run dev                        # :5173，/api 代理到 :3001
```

命令行体验（无需前后端）：`python -m tcmagent.cli "发热恶寒，无汗而喘，头痛身痛，脉浮紧" --trace`

### 可调配置（`.env.example`）

`DEEPSEEK_*`（LLM）、`DEEPSEEK_SEARCH_*` / `DEEPSEEK_FETCH_*`（联网检索/抓取）、`PG_AUTO_CREATE`、`EMBEDDING_PROVIDER=hash|openai`、`EMBEDDING_DIM`、`INTERNAL_KEY`、`JWT_SECRET`、`ALLOW_ANONYMOUS`、`RATE_LIMIT_PER_MIN`。
**生产环境必须修改 `JWT_SECRET`（否则后台拒绝启动）、`INTERNAL_KEY`、`USER_HASH_SALT`。**
切换嵌入模型后需同步 `EMBEDDING_DIM` 并重新摄取。

## 6. API 速览（Node 后台）

| 方法 路径 | 说明 |
|---|---|
| `POST /api/auth/register` `login` `GET /api/auth/me` | 注册/登录（bcrypt + JWT）；游客用请求头 `X-Anonymous-Id` |
| `POST /api/chat` | 问答（JSON） |
| `POST /api/chat/stream` | 问答（SSE：`meta` → `trace`* → `delta`* → `final`） |
| `GET/PATCH/DELETE /api/conversations[/:id]` | 会话列表/详情/重命名/删除（严格按用户隔离） |
| `POST /api/messages/:id/feedback` | 👍/👎 反馈 |
| `GET /api/formulas[/:name]` `GET /api/graph/:name` | 方剂百科 / 知识图谱子图 |
| `GET /api/me/learning` `DELETE /api/me/data` | 学习画像 / 删除我的全部数据 |
| `GET /api/health` | 健康检查（后台+库+Agent） |

Python Agent 另有 `/tools`、`/audit/verify`（审计哈希链校验）、`/search`（RAG 调试）、`/admin/reingest`，由内部密钥保护。

## 7. 测试与验证

```bash
# Python：单元（无需DB）+ 集成（需 PostgreSQL+pgvector）
cd agent
TEST_DATABASE_URL=postgresql://tcm@127.0.0.1:5432/tcmrx python -m pytest tests -q
python -m eval.run_eval              # 离线评测基线
# Node 后台（真实 PG + 桩 Agent）
cd backend && TEST_DATABASE_URL=... npm test
# 前端
cd frontend && npm test && npm run build
```

本项目开发过程中的实测结果：

- Python：**129 项**通过（知识解析、抽取、辨证、护栏、规划、RAG/KG、多轮对话、记忆隔离、审计链篡改检测、API、自动建库、DeepSeek 搜索/抓取/LLM 回退）。未设置 `TEST_DATABASE_URL` 且未装 `pgserver` 时，集成测试自动跳过。**测试会强制关闭 LLM 与联网**（即使 `config.env` 里有真实密钥），所以结果确定、不花钱，联网相关用例全部用 mock。
- Node 后台：**18 项**通过（含自动建库）。前端逻辑：3 项通过（JSX 相关 3 项在纯 node 下跳过，由 `npm run build` 保证可编译）。
- 浏览器端到端（系统 Chrome + Playwright，脚本为临时文件、未纳入仓库）：提问→方剂卡片→证据/图谱/轨迹切换→追问→反馈→急症拦截→方剂百科（112 条）→窄屏，0 个页面错误。
- 真实 DeepSeek 联调（手工）：Search/Fetch 接口返回正常，LLM 润色通过护栏；联调中发现并修了两个问题：①推理模型把 `max_tokens` 花在思考上导致正文为空→润色一直回退；②方名校验把"桂枝一散"等普通短语误判为编造方名。
- 未在 Docker 中实际构建运行（开发环境无 Docker），`docker-compose.yml` 和两个 Dockerfile **未经验证**。

### 关于评测数字（请谨慎解读）

`eval/run_eval.py` 的 18 个方证案例**与画像由同一人编写**，并且开发中有 1 例最初未排第一，我调整了排序权重后才全部命中。因此 18/18 只是**回归基线**，**不能**当作真实场景的准确率。真实质量需要由中医师构造独立的、带噪声的病例集来评估。

## 8. 已知局限与后续建议

1. **知识未经专家审校**：画像权重、药物简表、安全规则为归纳整理，建议中医师审校后再面向真实学习者。
2. **范围仅限《伤寒论》112 方**：不含《金匮要略》杂病方及温病、后世方；复杂兼夹证、合病并病的覆盖有限。
3. **症状抽取基于词表**：口语表达覆盖有限，未收录的说法会被忽略（系统会通过追问弥补）；LLM 可作为抽取增强但尚未接入。
4. **默认嵌入为哈希 n-gram**：零依赖但语义能力弱；生产建议换成 bge-m3 等语义嵌入（改 `EMBEDDING_*` 并重新摄取）。
5. **古籍语料有 OCR/转码噪声**，且来自第三方整理，引用前请核对原书。
6. 药物毒性/孕禁清单覆盖主要药味，**不是完整的药物安全数据库**，且未考虑中西药相互作用（仅对抗凝药等做了提示）。
7. 剂量折算（1 两≈13.8g）仅存于解析数据中，**不对用户展示**；古今剂量争议大，系统一律保留原文剂量。
8. 审计链为单库内哈希链，能发现中间篡改，但不能防止有库管理员权限者整体重写。
