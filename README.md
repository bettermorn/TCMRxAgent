# TCMRx —— 中医处方 Agent（《伤寒论》方证学习助手）

面向**中医初学者**的 Web 应用：用户用自然语言描述症状、舌脉和患者情况，Agent 给出《伤寒论》中可能对应的方剂，并**说明开方原因**（症状—条文—病机—方义—易混鉴别—禁忌）；用户还可以针对方剂继续追问组成、方义、加减、出处、禁忌和相近方的区别。

> **定位与免责声明**：这是教学辅助工具，不是诊疗系统。它不替代执业中医师，不给出现代克数剂量（只引用原文"两/升/枚"），也不建议自行抓药服药。急危重症会被拦截并引导就医。

---

## 1. 功能一览


| 功能     | 说明                                                                                                                                                                          |
| -------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 症状求方 | 抽取症状/否定症状/脉舌 → 对 112 首方做可解释打分 → 给出 Top-3，并逐项列出"哪条症状对应方证的哪个要点"                                                                       |
| 开方理由 | 症状—方证对应、《伤寒论》条文依据、病机治法、君臣佐使、易混方鉴别、与当前病例不吻合之处、还需确认的信息                                                                      |
| 追问     | 信息不足或前两名接近时，生成**能区分候选方**的追问，而不是硬给结论                                                                                                            |
| 方剂追问 | 为什么用 / 比较 / 加减 / 药物作用 / 出处条文 / 禁忌；支持"它""这个方"指代                                                                                                     |
| 多轮记忆 | 同一会话内症状累积；跨会话记录学习过的方剂                                                                                                                                    |
| 方剂百科 | 浏览 112 首方：组成、条文、方族来历、变方、鉴别、知识图谱                                                                                                                     |
| 本体浏览 | 查看 OWL 2 本体概念层（类 / 属性 / domain·range）、示例数据（桂枝汤类方的组成·条文·加减·鉴别）、8 条 CQ 的自动验收结果；数据来自`ontology/*.ttl`（rdflib 解析），见 §2.6 |
| 透明度   | 前端可查看检索证据、知识图谱子图、**Agent 执行轨迹**（任务拆解→工具调用→结果）                                                                                              |
| 隐私     | 游客/登录两种身份；PII 脱敏；一键删除个人数据（含长期记忆）                                                                                                                   |

## 2. 架构

### 2.1 总体架构

三层结构：React 前端 → Node 后台（BFF，负责身份、会话持久化、限流、SSE 转发）→ Python Agent（负责医学推理）。两个后端服务共用一个 PostgreSQL（含 pgvector），各自只写自己的表。外部服务（DeepSeek）可选，不可用时系统自动降级为纯本地模板模式。

```mermaid
flowchart LR
    U(["学习者 · 浏览器"])

    subgraph FE["前端 · React + Vite :5173"]
        direction TB
        FE1["问答 + 患者信息表单"]
        FE2["开方理由卡片<br/>证据 / 知识图谱 / Agent 轨迹"]
        FE3["方剂百科"]
        FE1 --> FE2
        FE1 --> FE3
    end

    subgraph BE["后台 · Node + Express :3001（BFF）"]
        direction TB
        BE1["身份识别<br/>JWT 登录 / 游客匿名 ID"]
        BE2["限流 · 参数校验"]
        BE3["会话 · 消息 · 反馈 持久化"]
        BE4["SSE 流式转发"]
        BE1 --> BE2 --> BE3 --> BE4
    end

    subgraph AG["Agent · Python + FastAPI :8000"]
        direction TB
        AG1["输入护栏"]
        AG2["任务拆解 · 意图规划"]
        AG3["工具层<br/>辨证 · RAG · 知识图谱 · 条文 · 安全审查 · 联网检索"]
        AG4["回答合成 + 可选 LLM 润色"]
        AG5["输出护栏"]
        AG1 --> AG2 --> AG3 --> AG4 --> AG5
        MEM["记忆<br/>工作 · 逐轮 · 长期"]
        AUD["审计哈希链"]
    end

    subgraph DB["PostgreSQL + pgvector"]
        direction TB
        D1[("app_*<br/>用户 · 会话 · 消息 · 反馈")]
        D2[("kb_*<br/>方剂 · 药物 · 条文 · 文本块+向量")]
        D3[("kg_*<br/>知识图谱 节点 / 边")]
        D4[("mem_* · agent_audit<br/>记忆 · 审计")]
    end

    subgraph EXT["外部服务（可选，失败自动降级为本地模板）"]
        direction TB
        X1["DeepSeek LLM<br/>/chat/completions"]
        X2["DeepSeek Search<br/>/v1/tools/search"]
        X3["DeepSeek Fetch<br/>/v1/tools/fetch"]
    end

    CFG[/"config.env<br/>全部环境变量"/]

    U <-->|HTTPS| FE1
    FE1 <-->|"/api · JSON · SSE"| BE1
    BE4 <-->|"x-internal-key"| AG1
    BE3 --> D1

    AG3 --> D2
    AG3 --> D3
    MEM --> D4
    AUD --> D4
    AG2 -.- MEM
    AG5 -.- AUD

    AG4 -.->|润色 / 规划| X1
    AG3 -.->|联网参考| X2
    AG3 -.->|摘要过短时抓正文| X3

    CFG -.-> BE1
    CFG -.-> AG1

    classDef fe fill:#e8f1fb,stroke:#2f6fb0,color:#12263f
    classDef be fill:#eaf6ec,stroke:#2e8b57,color:#12301c
    classDef ag fill:#fff4e0,stroke:#d68910,color:#3d2a05
    classDef db fill:#f1e9fa,stroke:#7d3c98,color:#2a1238
    classDef ext fill:#f2f2f2,stroke:#888,color:#333,stroke-dasharray: 5 5
    class FE1,FE2,FE3 fe
    class BE1,BE2,BE3,BE4 be
    class AG1,AG2,AG3,AG4,AG5,MEM,AUD ag
    class D1,D2,D3,D4 db
    class X1,X2,X3 ext
```

**图例**：实线箭头为同步调用 / 数据读写，虚线为可选依赖或旁路关联。后台（绿）只写 `app_*`；Agent（橙）只写 `kb_* / kg_* / mem_* / agent_audit`。外部服务（灰色虚线框）不可用或未配置时，系统自动回退到纯本地模板模式。

### 2.2 一次问答的完整时序

下图对应 `agent.ask()` 的八个阶段（图中 ①–⑧ 与代码注释编号一致）；以"症状求方"为例。被输入护栏拦截时提前返回，不做任何推荐。任何环节出错，Agent 会发出 SSE `error` 事件，Node 转发给前端。

```mermaid
sequenceDiagram
    autonumber
    actor U as 学习者
    participant F as React 前端
    participant B as Node 后台
    participant A as Python Agent
    participant P as PostgreSQL
    participant D as DeepSeek（可选）

    U->>F: 输入症状 + 患者信息
    F->>B: POST /api/chat/stream（Bearer 或 x-anonymous-id）
    B->>B: 身份识别 · 限流 · 参数校验
    B->>P: 创建 / 校验会话归属（app_conversations）
    B-->>F: SSE：meta（conversationId）
    B->>A: POST /ask/stream（请求头 x-internal-key）

    A->>P: ① 加载会话记忆
    A->>A: ② 输入护栏（急症 / 自伤 / 提示注入 / 越权停药）
    alt 命中拦截
        A-->>B: 拦截回复（引导就医），不做任何推荐
    else 放行
        A->>A: ③ 症状抽取（含否定词、脉舌）
        A->>A: ④ 任务拆解 → 子任务列表
        A->>A: ⑤ 与记忆中的症状合并
        A->>A: ⑥ 辨证打分 rank_formulas
        A->>P: 知识图谱扩展 kg_expand
        A->>P: RAG 混合检索（pgvector + 关键词 + RRF）
        A->>P: 条文溯源 clauses
        A->>A: 用药安全审查（孕妇 / 儿童 / 基础病 / 毒性）
        opt 联网模式开启且需要补充
            A->>D: ⑥.5 Search（只带 伤寒论+方名+症状词）
            D-->>A: 结果；摘要过短再 Fetch 抓正文
        end
        A->>A: 回答合成（模板）
        opt 已配置 DEEPSEEK_API_KEY
            A->>D: ⑦ LLM 润色
            D-->>A: 润色文本
        end
        A->>A: 输出护栏（条号 / 方名核验、剥离克数）<br/>不通过则回退模板
        A->>P: ⑧ 保存记忆 · 写审计链
        A-->>B: SSE：trace*（逐步产生）→ delta*（回答分片）→ final
        B-->>F: 实时转发 trace / delta
    end
    Note over B,P: final 到达后，Node 先把问答两条消息落库，<br/>再发出带 messageId 的 final（前端据此提交 👍/👎）
    B->>P: 写入用户消息 + 助手消息（app_messages）
    B-->>F: SSE：final（conversationId, messageId, reply）
    F-->>U: 方剂卡片 + 开方理由 + 证据 / 图谱 / 轨迹
```

### 2.3 Agent 内部：意图路由与工具

规划器（`core/planner.py`）先判断意图，再决定调用哪些工具；LLM 规划模式下也只能从白名单工具里选。

```mermaid
flowchart TB
    Q["用户问题"] --> G{"输入护栏"}
    G -->|"拦截"| BL["拦截回复<br/>引导就医 / 拒绝越权"]
    G -->|"放行"| EX["症状抽取"]
    EX --> PL{"规划器<br/>识别意图"}

    PL -->|"greeting / meta<br/>out_of_scope"| SR["简单回复"]
    PL -->|"recommend<br/>症状求方"| R["rank_formulas → kg_expand<br/>→ retrieve → clauses → safety_review"]
    PL -->|"explain / followup<br/>为什么用此方"| E["retrieve → clauses<br/>+ 古籍论述"]
    PL -->|"compare<br/>两方区别"| C["kg 鉴别 → retrieve<br/>→ clauses → safety_review"]
    PL -->|"modify<br/>加减"| M["modifications → kg_expand<br/>→ retrieve → safety_review"]
    PL -->|"herb<br/>药物 / 方义"| H["herb_info → retrieve → clauses"]
    PL -->|"safety<br/>禁忌"| S["safety_review → clauses"]
    PL -->|"source<br/>出处条文"| O["clauses → retrieve"]

    R --> WEB
    E --> WEB
    C --> WEB
    M --> WEB
    H --> WEB
    S --> WEB
    O --> WEB

    WEB{"联网模式<br/>fallback / supplement / primary"} -.->|"web_search<br/>仅作参考证据"| FIN
    WEB --> FIN["输出护栏 + 可选 LLM 润色<br/>不通过则回退模板"]
    FIN --> MEM["保存记忆 · 写审计"]
    MEM --> OUT["AgentReply<br/>答案 / 候选方 / 证据 / 图谱 / 轨迹"]
    SR --> OUT
    BL --> OUT

    classDef guard fill:#fde8e8,stroke:#c0392b
    classDef opt stroke-dasharray: 5 5
    class G,BL,FIN guard
    class WEB opt
```

### 2.4 数据与知识库

知识库有三种形态，由 `knowledge/ingest.py` 一次摄取、写入同一个库：结构化（方剂/药物/条文）、向量化（文本块，供 RAG）、图结构（知识图谱）。

```mermaid
flowchart LR
    subgraph SRC["数据来源"]
        S1["伤寒论方剂整理.md<br/>112 方 · 方族比较 · 方后注"]
        S2["457-伤寒论.txt<br/>398 条原文（GB18030）"]
        S3["corpus/*.txt<br/>历代古籍 8 部"]
        S4["knowledge/data/*.json<br/>词表 · 药物 · 六经 · 安全规则<br/>112 方辨证画像（手工整理）"]
    end

    ING["ingest.py<br/>解析 · 校正 · 切块 · 嵌入"]

    subgraph STORE["PostgreSQL + pgvector"]
        direction TB
        K1["kb_formulas · kb_herbs<br/>kb_clauses · kb_meta"]
        K2["kb_chunks<br/>文本块 + vector"]
        K3["kg_nodes · kg_edges"]
    end

    subgraph USE["运行时使用"]
        direction TB
        U1["辨证打分<br/>syndrome.py"]
        U2["RAG 混合检索<br/>rag.py"]
        U3["图谱推理<br/>kg.py"]
        U4["护栏<br/>guardrails.py"]
    end

    S1 --> ING
    S2 --> ING
    S3 --> ING
    S4 --> ING
    ING --> K1
    ING --> K2
    ING --> K3

    K1 --> U1
    S4 -.->|"启动时载入内存"| U1
    S4 -.-> U4
    K2 --> U2
    K3 --> U3
    K1 --> U4
```

**数据库表归属**（避免两个服务互相写对方的表）：

```mermaid
erDiagram
    app_users {
        bigint id PK
        text username UK
        text password_hash "bcrypt"
        text role "默认 student"
    }
    app_conversations {
        text id PK "= Agent 的 session_id"
        text user_key "u:用户id 或 a:匿名ID"
        text title
        jsonb patient
    }
    app_messages {
        bigint id PK
        text conv_id FK
        text role "user | assistant"
        text content
        jsonb payload "Agent 完整回复"
    }
    app_feedback {
        bigint id PK
        bigint message_id FK
        text user_key "与 message_id 联合唯一"
        smallint rating "-1 | 1"
    }
    mem_session {
        text session_id PK
        text user_hash
        jsonb state "症状槽位 / 焦点方剂"
        text summary
    }
    mem_turns {
        bigint id PK
        text session_id "逻辑关联"
        text role
        text content "已脱敏"
    }
    mem_long {
        bigint id PK
        text user_hash
        text kind "学习画像 / 咨询摘要"
        vector embedding
    }
    agent_audit {
        bigint id PK
        text event
        text prev_hash
        text hash "哈希链"
    }
    kb_formulas {
        text name PK
        text channel "所属六经"
        jsonb data
    }
    kb_herbs {
        text name PK
        jsonb data
    }
    kb_clauses {
        int no PK "1-398"
        text text
    }
    kb_chunks {
        int id PK
        text doc_type "clause|formula|family|modification|book"
        text source
        text ref "定位串，非外键"
        vector embedding "RAG 检索"
    }
    kg_nodes {
        int id PK
        text type "Formula|Herb|Feature|Channel…"
        text name
    }
    kg_edges {
        int id PK
        int src FK
        int dst FK
        text rel "COMPOSED_OF|TREATS|DERIVED_FROM…"
    }

    app_conversations ||--o{ app_messages : "FK · 级联删除"
    app_messages ||--o{ app_feedback : "FK · 级联删除"
    kg_nodes ||--o{ kg_edges : "src / dst · FK 级联删除"
    app_users ||..o{ app_conversations : "user_key（逻辑关联）"
    app_conversations ||..o| mem_session : "id = session_id（逻辑关联）"
    mem_session ||..o{ mem_turns : "session_id（逻辑关联）"
    kb_formulas ||..o{ kb_chunks : "ref（逻辑关联）"
    kb_clauses ||..o{ kb_chunks : "ref（逻辑关联）"
```

> 实线是数据库外键，虚线是约定的逻辑关联（没有外键约束；匿名用户在 `app_users` 中没有记录，只有 `user_key = a:匿名ID`）。`kb_herbs` 为药物字典，不与其他表建立关联，由 Agent 按药名在内存中查询。`app_*` 由 Node 后台创建和写入；`kb_* / kg_* / mem_* / agent_audit` 由 Python Agent 创建和写入，两个服务互不写对方的表。两侧靠"会话 ID 一致"把业务会话和 Agent 记忆对应起来；`mem_long` 按 `user_hash` 关联用户，`agent_audit` 靠 `prev_hash → hash` 串成链。

### 2.5 Agent 的五个基本组成


| 组成           | 位置                             | 实现                                                                                                                                                                         |
| -------------- | -------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **任务拆解**   | `core/planner.py`                | 规则规划（默认）识别意图并拆为子任务（如`extract→rank→kg_expand→retrieve→clauses→safety_review`）；`PLANNER_MODE=llm` 时由 LLM 规划，**只允许白名单工具**，失败回退规则 |
| **工具调用**   | `core/tools.py`, `core/agent.py` | 注册表式工具（名称/描述/参数/耗时/错误统一处理），每次调用写入轨迹：`extract_symptoms` `rank_formulas` `kg_expand` `retrieve` `clauses` `safety_review` `herb_info`          |
| **记忆**       | `core/memory.py`                 | ① 工作记忆：会话槽位（已确认/否认症状、脉舌、患者信息、焦点方剂、已追问项）② 逐轮记录（脱敏）③ 长期记忆：咨询摘要向量 + 学习画像                                          |
| **护栏**       | `core/guardrails.py`             | 输入（急症/自伤/提示注入/越权停药）、用药安全（孕妇/儿童/老人/基础病/毒性药）、输出（剥离模型生成的克数、绝对化承诺、未经证据支持的条号与方名）                              |
| **专业知识库** | `knowledge/`                     | 见下                                                                                                                                                                         |

### 2.6 本体层（`ontology/`，赛道 B · 桂枝汤类方最小集）

除数据库知识库外，项目还有一层独立的 **OWL 2 本体**，用形式化方式回答胜任力问题（CQ），并与 `docs/docs-oa/` 的本体架构文档（业务访谈记录、术语表、冲突矩阵、CQ 清单、设计卡）一一对应。


| 文件                        | 内容                                                                                                                                                                                                                                                                                                                      |
| --------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ontology/ontology.ttl`     | 最小概念层：5 个类（`Formula` 方剂 / `Herb` 药物 / `Ingredient` 组成 / `Feature` 症状证候要点 / `Clause` 条文）、11 个对象属性、4 个数据属性，全部带中文 `rdfs:label` / `rdfs:comment` 与 domain/range，类间互斥。原文剂量（"三两/十二枚"）用中间类 `Ingredient` 承载——它只能挂在"某方里的某药"上，不能挂在药物或方剂上 |
| `ontology/shapes.ttl`       | SHACL 约束：核心类必有中文 label；组成行的药 / 方 / 来源条文三者必填；`clauseNumber` 限 1–398；**原文剂量不得出现"克/g"**（落实设计卡"不给现代克数"）                                                                                                                                                                    |
| `ontology/data.ttl`         | 最小示例数据：7 首方、10 味药、13 条组成行、13 条条文。条文 12/14/20/21/31/35/63/162 带逐字核对的原文；条文 14 的药物表与林亿按语不一致，**两版并列、不裁决**；42/234/276/372/387 按 CQ-08 登记条号                                                                                                                       |
| `ontology/queries.rq`       | 8 条 SPARQL，与`OA-CQ-v0.1.md` 的 CQ-01～08 一一对应，每条标注期望行数                                                                                                                                                                                                                                                    |
| `scripts/check_ontology.py` | 一键验收脚本：rdflib 加载 → pyshacl 按`shapes.ttl` 校验 → 逐条执行 CQ 并与期望行数比对                                                                                                                                                                                                                                  |

```bash
python scripts/check_ontology.py    # SHACL 不过 / 任一 CQ 零命中 / 行数与期望不符 → 退出码 1
```

本体内容已接入前端：侧边栏 **🧩 本体浏览**，三个页签分别展示概念层、示例数据（组成 / 主治 / 加减 / 鉴别 / 条文 / 按语）与 CQ 验收结果；数据由 Agent 端点 `GET /ontology`、`/ontology/data`、`/ontology/cq` 提供（rdflib 解析 TTL），经 Node 后台透传。命名空间为 `https://tcmrx.example.org/ontology#`（占位域名，正式部署后全局替换即可）。

**有意不建模**（留档于 ontology.ttl 头部注释）：流程步骤、`Pattern` 证候类（8 条 CQ 均未覆盖）、炮制（术语表待确认项）、剂量换算。

> 演示脚本与讲解要点见 **[DEMO.md](DEMO.md)**（入口位置、逐幕点击路径、CQ 逐条结果、现场验收与负向演示、已知边界）。

### 2.7 RAG / 知识图谱 / 记忆如何协作

- **RAG**（`core/rag.py`）：pgvector 稠密检索 + 关键词稀疏检索 → RRF 融合 → 轻量重排（命中候选方加分、原文条文优先）。语料：398 条《伤寒论》原文、112 方档案与逐条方证、方族比较、方后注加减、林亿校注、鉴别要点，以及 `corpus/` 下的历代古籍（柯琴《伤寒来苏集》《伤寒论翼》、尤怡《伤寒贯珠集》、徐灵胎《伤寒论类方》、《金匮要略》、《金匮方歌括》、《汤头歌诀》、《神农本草经》）。
- **知识图谱**（`core/kg.py`，表 `kg_nodes/kg_edges`）：节点 Formula/Herb/Feature/Channel/Pathogenesis/Treatment/Family/Modification，关系 `COMPOSED_OF` `TREATS` `IN_CHANNEL` `DERIVED_FROM` `CONTRASTS_WITH` `HAS_MODIFICATION` `CONTRAINDICATED_FOR` 等。用于：方族来历（如"桂枝加葛根汤由桂枝汤加葛根"）、变方、两方鉴别、症状→方剂的反向召回、前端子图可视化。
- **记忆**：保证多轮追问时不丢病例；长期记忆用向量按语义召回历史咨询。

### 2.8 辨证打分（可解释，非黑箱）

`core/syndrome.py`：每个方剂有手工整理的**辨证画像**（`knowledge/data/profiles_*.json`）：方证、病机、治法、核心症状权重(1–3)、要求"无"的症状（如麻黄汤要求无汗）、排除症状、典型脉舌、君臣佐使、鉴别要点、禁忌、关键条文。
`得分 = Σ命中权重 + 近义部分分 + 脉舌加分 − 冲突/禁忌惩罚`；置信度＝覆盖率，并随证据量收敛（单一症状只会得到很低的置信度并触发追问）。**LLM 不参与打分**，医学结论可复现、可审计。

### 2.9 LLM 的角色：与本体 / 知识图谱 / RAG 的分工

**一句话**：LLM 在本项目是**表达层**，不是知识层，**不参与任何医学判断**。它做的事随时可以被丢弃而不影响结论的正确性。

#### 只用在两个地方

代码里 `self.llm.*` 的调用点只有两处（`core/` 下除 `llm.py` 外）：

| 位置 | 作用 | 默认状态 |
|---|---|---|
| `core/agent.py` `_polish()` | 把已生成的结构化答案（症状对应、条文、病机、方义、鉴别）改写为更自然的文字 | **开启**（配了 key 就用） |
| `core/agent.py` `planner.plan()` | 意图识别与子任务规划 | **关闭**（`PLANNER_MODE=rule`） |

`core/websearch.py` 共用同一个 `DEEPSEEK_API_KEY`，但走的是 `/v1/tools/search`、`/v1/tools/fetch` 两个**搜索接口**，属于 RAG 的外部补充语料，不是 LLM 生成。

它**不做**三件事：不抽症状（`extractor.py` 是词表）、不打分（`syndrome.py` 中 `llm` 出现 0 次）、不选方（`engine.rank()` 是加权求和）。

#### 四层知识的分工

| 组件 | 回答什么问题 | 运行时参与 | 失灵会怎样 |
|---|---|---|---|
| **知识图谱** `kg_*` 表 | "桂枝加葛根汤从哪首方来？""这两方什么关系？" | 参与（`kg_expand`、`contrast_between`） | 少一块关系推理，候选方还在 |
| **RAG** `kb_chunks` + pgvector | "原文怎么说的？""哪条条文支持这个判断？" | 参与（`retrieve`、`clauses`） | 证据变少，答案还在但引用变弱 |
| **本体** `ontology/*.ttl` | "三两这个剂量挂在谁身上？""这条 CQ 该答几条？" | **不参与线上问答**，走旁路（前端浏览 + `check_ontology.py` 验收） | 线上回答完全不受影响 |
| **LLM** DeepSeek | "怎么把这段话写得像人说的？" | 可选，且可回退 | 退回模板，功能完整 |

其中**本体是旁路的**，这点容易被误解，需要说清：它不参与运行时推理，作用是①给知识建模立规矩（剂量必须挂中间类 `Ingredient`、条号 1–398、禁止"克"），②用 SHACL + 8 条 CQ 做质量守门。它是"宪法"，不是"执行机构"。

#### 一次问答里谁先谁后

```
问题
 ├─ 护栏（规则）                    ← 拦截急症 / 注入，与 LLM 无关
 ├─ 症状抽取（词表）                 ← 无 LLM
 ├─ 规划（规则；可选 LLM）
 ├─ 辨证打分（加权公式）             ← 无 LLM，结论在这步就定了
 ├─ KG 扩展 + RAG 检索 + 条文溯源    ← 事实来源
 ├─ 用药安全审查（规则）
 ├─ 模板合成                       ← 论证结构在这步就定了
 ├─ LLM 润色（可选）                ← 只改措辞
 └─ 输出护栏                       ← 校验条号 / 方名 / 克数，不过则丢弃 LLM 输出
```

关键点：**结论在 LLM 介入之前就已经完整**。LLM 拿到的是"已定好方、定好条文、定好禁忌"的结构化对象，它没有机会改判断，只有机会改说法。

#### 为什么这样切分

1. **可复现**：同一病例问两次，候选方、置信度、引用条文必须一致。温度再低 LLM 也不保证这点，加权公式保证。
2. **可审计**：`agent_audit` 记录的是"哪个方、什么风险、用了哪些证据"。若结论由 LLM 生成，审计链只能记录"我问了模型"，等于没有。
3. **防幻觉**：实测中 LLM 润色会写出"第 16 条""桂枝一散"这类原文没有的东西，因此输出护栏把它的输出与本次检索证据逐条比对，对不上就**整段丢弃、回退模板**——这也是 LLM 输出可以安全当作"装饰"的原因。
4. **能降级**：未配置 key 时全部功能可用，只是文字朴素。教学工具不能因为 API 欠费就上不了课。
5. **成本与延迟**：全程只有一次调用（润色），不参与多轮检索；推理模型另需预留思考 token 预算（`llm_reasoning_budget`）。

#### 接入方式与联网检索（读取 `config.env`）

在项目根目录 `config.env` 配置 `DEEPSEEK_API_KEY`（及可选的 `DEEPSEEK_BASE_URL`、`DEEPSEEK_MODEL`）即可启用；未配置时使用模板生成回答，**全部功能可用**。

- **LLM 润色**：润色结果必须通过输出护栏（条号/方名须在本次检索证据或知识库内、不得含现代克数），不通过或被截断/为空时**自动回退模板**。兼容推理模型：额外预留思考 token 预算。
- **联网检索（DeepSeek Search）与网页抓取（Fetch）**：`POST {DEEPSEEK_BASE_URL}/v1/tools/search`、`/v1/tools/fetch`，作为 Agent 工具 `web_search` 接入。由 `DEEPSEEK_SEARCH_MODE` 控制：`fallback`（本地古籍证据不足才联网）/ `supplement`（总是补充）/ `primary`（联网结果排前）/ `off`。检索结果摘要过短时再用 Fetch 抓正文（最多 `DEEPSEEK_FETCH_LIMIT` 条）。
- **联网结果的边界**：只作为“联网参考”证据展示（附原文链接），**不参与辨证打分**，也不改变候选方剂与置信度；查询词只含"伤寒论 + 方名 + 规范化症状词"，**不会带用户原话、年龄、孕产、基础病等个人信息**；Fetch 会拒绝内网/本机/非 http(s) 地址（防 SSRF）；超时、429/5xx 会重试后静默降级为空。

#### 已知边界

- `llm.stream()` 已实现但**当前未接入**：前端的打字机效果是对模板文本按 40 字切片模拟的，不是真流式。
- **症状抽取纯词表**，口语覆盖有限（如"脑仁疼"抽不出）。这是最值得用 LLM 增强的一环，但会牺牲可复现性，故未做（见 §8）。
- **本体与知识库是两套独立数据**（本体 7 首方 vs 知识库 112 首），未打通；本体是建模示范与验收工具，不是线上知识源。
- 若要让 LLM 承担更多（抽取增强、病机解释生成），代价是可复现性与审计粒度——**这个取舍需单独评估后再动**。

## 3. 数据来源与处理


| 来源                        | 用途                                                                                                                                          |
| --------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| `伤寒论方剂整理.md`（提供） | 112 方的组成/煎服法/条文症状原文与白话、方族比较、方后注加减、林亿按语、剂量异文 → 由`knowledge/parser.py` 解析                              |
| `457-伤寒论.txt`（提供）    | 398 条原文。GB18030 编码，含转码错字（如"大盒饭"→大便、"根据"→依），在解析时修正                                                            |
| `corpus/*.txt`              | 从公开仓库[xiaopangxia/TCM-Ancient-Books](https://github.com/xiaopangxia/TCM-Ancient-Books) 下载的古籍文本（8 部），用于 RAG 补充历代注家论述 |
| `knowledge/data/*.json`     | **手工整理**：症状词表（含口语别名与否定说法）、药物简表、六经概要、鉴别要点、安全规则、112 方辨证画像                                        |

> 手工整理部分（画像权重、药物性味、安全规则）是我依据《伤寒论》原文与通行教材观点归纳的，**未经中医专家审校**。上线给真实学习者之前，应由中医师审校，见 §8。

## 4. 目录结构

```
TCMRxAgent/
├── 伤寒论方剂整理.md  457-伤寒论.txt   # 提供的参考文件
├── corpus/                              # 额外古籍语料（RAG）
├── docs/docs-oa/                        # 本体架构文档：业务访谈记录、术语表、冲突矩阵、CQ 清单、设计卡
├── ontology/                            # OWL 2 本体（Turtle）：概念层 + SHACL + 示例数据 + CQ 查询
│   ├── ontology.ttl  shapes.ttl  data.ttl  queries.rq
├── scripts/check_ontology.py            # 本体验收脚本（pyshacl + 逐条 CQ，见 §2.6）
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

三种跑法任选其一。**推荐方式 A（本地开发）**：三个服务各自热重载，改动即时生效。

### 5.0 前置条件

| 依赖 | 版本 | 检查命令 |
|---|---|---|
| Python | 3.10+ | `python3 -V` |
| Node.js | 18+ | `node -v` |
| PostgreSQL | 14+ | `psql --version` |
| pgvector 扩展 | 0.5+ | `psql -d postgres -tAc "SELECT 1 FROM pg_available_extensions WHERE name='vector'"`（有输出即可） |

pgvector 缺失时 Agent 启动会报 `extension "vector" is not available`。Homebrew 用户注意：`brew install pgvector` 默认只装进 postgresql@17/@18，若运行的是 postgresql@16，需针对它源码安装（命令见 §5.5）。

### 5.1 配置（一次性）

**本项目的所有环境变量集中写在项目根目录 `config.env`**（数据库连接、服务端口与密钥、`DEEPSEEK_*`、联网检索、嵌入等，见文件内分组注释）。配置优先级：进程环境变量 > `.env` > `config.env`。`config.env` 含真实密钥，已在 `.gitignore` 中排除，请勿提交。

```bash
cd /path/to/TCMRxAgent              # 项目根目录
[ -f config.env ] || cp .env.example config.env   # 仅在缺失时复制，避免覆盖已有真实密钥
```

最少只需确认数据库四项：

```bash
grep -E '^(PGHOST|PGPORT|PGUSER|TCM_PGDATABASE)=' config.env
# PGHOST=localhost  PGPORT=5432  PGUSER=postgres  TCM_PGDATABASE=tcmrx
```

- `PGUSER` 必须是数据库里**真实存在**的角色（一般安装默认是 `postgres`）。填了不存在的角色会报 `FATAL: role "xxx" does not exist`——示例 URL 里的 `tcm` 只是 Docker 容器内的角色，本机通常没有。
- 库名用 `TCM_PGDATABASE`（默认 `tcmrx`）；*不读取通用的 `PGDATABASE`*，因为共用的 `config.env` 里它常是其他项目的库名。也可直接设 `DATABASE_URL` 覆盖以上全部。
- 若启动日志出现「连接角色 'tcm' 不存在，改用 PGUSER='postgres' 重试」，说明**当前终端**还留着旧教程里的 `export DATABASE_URL=...tcm...`（shell 变量优先级最高，会盖过 `config.env`）。程序会自动回退、正常启动；想消掉告警就执行 `unset DATABASE_URL`，或改用新终端。
- **数据库不用手工创建**：Agent 启动时会自动连接维护库 `postgres` 建库（需 `CREATEDB` 权限），已存在则跳过；认证失败、端口不通等错误会原样报出，不会被误判成"库不存在"。`PG_AUTO_CREATE=false` 可关闭。

### 5.2 方式 A：本地开发（推荐，已验证）

三个终端，都从项目根目录开始。首次启动 Agent 会自动建表并摄取知识库（112 方 / 398 条原文 / 约 2700 文本块，约 3 秒）。

**终端 1 —— Python Agent（:8000）**

```bash
cd agent
python3 -m venv .venv && source .venv/bin/activate     # 可选，但推荐
pip install -r requirements.txt
uvicorn tcmagent.api:app --port 8000 --reload
```

首次启动日志会显示"知识库为空，正在自动摄取"，看到 `Application startup complete` 即可。

**终端 2 —— Node 后台（:3001）**

```bash
cd backend
npm install
npm start
# 预期输出：[tcmrx-backend] listening on :3001  agent=http://localhost:8000
```

**终端 3 —— 前端（:5173）**

```bash
cd frontend
npm install
npm run dev
# 预期输出：➜  Local:   http://localhost:5173/
```

浏览器打开 **http://localhost:5173**。

> **不想开前端 dev server**：在 `frontend/` 执行 `npm run build`，之后只启动终端 1、2，直接访问 **http://localhost:3001**（后台会托管 `frontend/dist`，单端口即可用）。

### 5.3 方式 B：Docker

```bash
[ -f config.env ] || cp .env.example config.env   # 首次；已有则跳过
docker compose up --build
# 打开 http://localhost:3001
```

compose 起三个容器：`pgvector`(5432) / `agent`(8000) / `backend`(3001，同源托管前端构建产物)。配置全部来自 `config.env`，compose 仅覆盖容器内必须变化的 `DATABASE_URL`、`AGENT_URL`、`STATIC_DIR`。

> ⚠️ 开发环境没有 Docker，`docker-compose.yml` 与两个 Dockerfile **未经实际构建验证**（见 §8）。构建失败时请改用方式 A。

### 5.4 启动自检

```bash
curl -s localhost:8000/healthz      # Agent
curl -s localhost:3001/api/health   # 后台（内含 Agent 状态）
```

期望关键字段：

```json
{"status":"ok","db":true,"knowledge":true,"llm":true,
 "ingest":{"formulas":112,"clauses":398,"chunks":2706}}
{"backend":"ok","db":true,"agent":{"status":"ok","knowledge":true}}
```

- `db:false` → 数据库未连上，回看 §5.1 的角色/端口。
- `knowledge:false` → 知识库为空：`cd agent && python -m tcmagent.knowledge.ingest`。
- `llm:false` → 未配置 `DEEPSEEK_API_KEY`，属正常：全部功能仍可用（模板生成）。

本体层单独验收（不依赖数据库）：

```bash
python3 scripts/check_ontology.py     # SHACL 校验 + 8 条 CQ，全部达标时退出码 0
```

### 5.5 常见启动问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `FATAL: role "tcm" does not exist` | shell 里残留了旧的 `export DATABASE_URL=postgresql://tcm:...`（进程环境变量优先级高于 `config.env`） | 程序会自动改用 `PGUSER`（默认 `postgres`）并打印「连接角色不存在，改用 PGUSER 重试」；彻底修复：`unset DATABASE_URL` |
| `数据库连接串无效：invalid dsn: missing "="` | 连接串里的密码是中文占位符（如「密码」），psycopg2 无法解析非 ASCII 密码 | 删掉密码（本机 trust 认证）或填真实密码 |
| `extension "vector" is not available` | 未安装 pgvector | `brew install pgvector`；postgresql@16 见下方源码安装 |
| `EADDRINUSE` :8000 / :3001 / :5173 | 端口被占用 | Agent `--port 8001`（同时改 `AGENT_URL`）；后台 `PORT=3002 npm start`；前端 `npm run dev -- --port 5174` |
| `生产环境必须设置 JWT_SECRET` | `NODE_ENV=production` 且仍用默认密钥 | 在 `config.env` 填入强随机 `JWT_SECRET` |
| 访问 :3001 白屏 / 404 | 未构建前端 | `cd frontend && npm run build`，或改用 :5173 |
| `ModuleNotFoundError: No module named 'rdflib'` | 依赖未装全 | `pip install -r agent/requirements.txt` |

pgvector 源码安装（Homebrew postgresql@16）：

```bash
git clone --branch v0.8.7 https://github.com/pgvector/pgvector.git /tmp/pgvector-src
cd /tmp/pgvector-src && PG_CONFIG=/opt/homebrew/opt/postgresql@16/bin/pg_config make && make install
```

### 5.6 命令行体验（不用前后端）

```bash
cd agent && python -m tcmagent.cli "发热恶寒，无汗而喘，头痛身痛，脉浮紧" --trace
```

### 5.7 可调配置（`.env.example`）

`DEEPSEEK_*`（LLM）、`DEEPSEEK_SEARCH_*` / `DEEPSEEK_FETCH_*`（联网检索/抓取）、`PG_AUTO_CREATE`、`EMBEDDING_PROVIDER=hash|openai`、`EMBEDDING_DIM`、`INTERNAL_KEY`、`JWT_SECRET`、`ALLOW_ANONYMOUS`、`RATE_LIMIT_PER_MIN`。
**生产环境必须修改 `JWT_SECRET`（否则后台拒绝启动）、`INTERNAL_KEY`、`USER_HASH_SALT`。**
切换嵌入模型后需同步 `EMBEDDING_DIM` 并重新摄取。

## 6. API 速览（Node 后台）


| 方法 路径                                                   | 说明                                                        |
| ----------------------------------------------------------- | ----------------------------------------------------------- |
| `POST /api/auth/register` `login` `GET /api/auth/me`        | 注册/登录（bcrypt + JWT）；游客用请求头`X-Anonymous-Id`     |
| `POST /api/chat`                                            | 问答（JSON）                                                |
| `POST /api/chat/stream`                                     | 问答（SSE：`meta` → `trace`* → `delta`* → `final`）      |
| `GET/PATCH/DELETE /api/conversations[/:id]`                 | 会话列表/详情/重命名/删除（严格按用户隔离）                 |
| `POST /api/messages/:id/feedback`                           | 👍/👎 反馈                                                  |
| `GET /api/formulas[/:name]` `GET /api/graph/:name`          | 方剂百科 / 知识图谱子图                                     |
| `GET /api/ontology` `/api/ontology/data` `/api/ontology/cq` | 本体概念层 / 示例数据 / CQ 验收结果（透传 Agent，无需登录） |
| `GET /api/me/learning` `DELETE /api/me/data`                | 学习画像 / 删除我的全部数据                                 |
| `GET /api/health`                                           | 健康检查（后台+库+Agent）                                   |

Python Agent 另有 `/tools`、`/ontology`、`/ontology/data`、`/ontology/cq`（本体，见 §2.6）、`/audit/verify`（审计哈希链校验）、`/search`（RAG 调试）、`/admin/reingest`，由内部密钥保护。

## 7. 测试与验证

```bash
# Python：单元（无需DB）+ 集成（需 PostgreSQL+pgvector）
cd agent
TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5432/tcmrx python -m pytest tests -q
python -m eval.run_eval              # 离线评测基线
# Node 后台（真实 PG + 桩 Agent）
cd backend && TEST_DATABASE_URL=... npm test
# 前端
cd frontend && npm test && npm run build
# 本体（SHACL + CQ 回归，无需数据库）
python scripts/check_ontology.py
```

本项目开发过程中的实测结果：

- Python：**129 项**通过（知识解析、抽取、辨证、护栏、规划、RAG/KG、多轮对话、记忆隔离、审计链篡改检测、API、自动建库、DeepSeek 搜索/抓取/LLM 回退）。未设置 `TEST_DATABASE_URL` 且未装 `pgserver` 时，集成测试自动跳过。**测试会强制关闭 LLM 与联网**（即使 `config.env` 里有真实密钥），所以结果确定、不花钱，联网相关用例全部用 mock。
- Node 后台：**19 项**通过（含自动建库、本体透传）。前端逻辑：3 项通过（JSX 相关 3 项在纯 node 下跳过，由 `npm run build` 保证可编译）。
- 本体：`scripts/check_ontology.py` 通过——SHACL 校验无违规，8 条 CQ 命中行数与期望一致（CQ-01 组成 5 行、CQ-08 主治条文 6 行等）；另做了负向测试（把剂量改成"9克"确认 SHACL 确实拦截）。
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
