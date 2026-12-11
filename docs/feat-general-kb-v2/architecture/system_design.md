# General-KB（v2.0）系统总体架构与详细设计

> **定位**：面向个人、家庭与小团队自用的全本地化**通用领域知识库与多用户双源 AI 问答底座**（单实例专注单领域，通过独立部署支持多领域），集成 **Qdrant 混合向量库**、**Infinity GPU 嵌入与重排引擎**、**显式 7 节点双源 LangGraph 智能体**、**FastMCP 协议服务**与 **浅色 Web 热配置控制台**，并解耦对接独立的本地公用 **LLM 服务（`llama.cpp`）** 与 **SearXNG 元搜索引擎**，实现 100% 自主可控。  
> **专题设计详解**：领域解耦与 `payload_schema` SSOT 见 [design.md](./design.md)，热配置中心与双源 1 跳检索见 [feat-admin-hot-config/architecture/design.md](../../feat-admin-hot-config/architecture/design.md)。

---

## 1. 硬件基线与模型算力规划

系统面向 **32 GB RAM + NVIDIA 16 GB VRAM** 宿主机设计，核心 4 容器 + 独立公用 LLM/SearXNG 全量运行时实测显存占用约 **12.6~13.2 / 16.0 GB**（预留 ~3.0 GB 裕量给 KV Cache、批处理与宿主机桌面渲染）：

| 组件 | 承载模型 / 规格 | 运行引擎 | 显存占用（实测） | 关键参数 |
| :--- | :--- | :--- | :---: | :--- |
| **稠密向量化** | `Qwen/Qwen3-Embedding-0.6B` | `infinity-models` (`:7997`) | ~3.5~4.2 GB（双模型合计） | `1024` 维 Cosine，支持 `.env` 切换 `4B` |
| **交叉编码重排** | `BAAI/bge-reranker-v2-m3` | `infinity-models` (`:7997`) | 计入上项 | Top-30 候选精排输出 Top-5，低置信阈值可在 `/admin` 热调（默认 `0.25`） |
| **稀疏词法检索** | `jieba` + 热重载行业词典 + Qdrant IDF | `kb-server` / `qdrant` (CPU) | 0 GB | 词典存 `app_config.db`（首次由内置预设初始化，`/admin` 保存即热重载） |
| **公用量化大模型** | `Qwen3-8B-Q4_K_M.gguf` *(独立公用)* | `local-llm-service` (`llama.cpp:server-cuda`, `:8081`) | ~7.0~8.4 GB | `8192` 上下文、`--jinja`、支持 `/no_think`；`/admin` 可实时切换任意 OpenAI 兼容接口（严禁引入 Ollama） |
| **公用元搜索引擎** | SearXNG（Bing/Baidu/Wiki/PubMed/GitHub）*(独立公用)* | `local-searxng-service` (`:8082`) | 0 GB（CPU 0.1~1c / RAM 100M~256M） | 免 Key、开启 `format=json`；配合 `kb-agent` 内置 1 跳网页正文安全抓取清洗器 |

---

## 2. 系统运行机制全景架构

全系统划分为**终端与协议接入**、**应用编排与智能体中枢**、**本地 GPU 推理集群**、**本地持久化存储与资产底座**四大功能域，覆盖按组件配置只读挂载、离线文档入库、在线混合检索、7 节点智能体流式问答与独立认证子包鉴权主干链路：

![General-KB (v2.0) 全本地通用知识库与智能体全景架构](./images/system_architecture.svg)

### 2.1 容器服务清单（4 核心容器 + 2 项独立公用基础服务）

| 服务名 | 容器名 | 宿主机端口 | 核心职责 | 核心技术栈 |
| :--- | :--- | :--- | :--- | :--- |
| **`qdrant`** | `general_kb_qdrant` | `6333` / `6334` | 存储 Dense + Sparse 双路向量与开放 Payload（底座字段 + 自定义标签字段）；执行原生 RRF 混合召回、动态过滤与 Alias 原子切换 | `qdrant/qdrant` (Rust) |
| **`infinity-models`** | `general_kb_infinity` | `7997` | 单容器 GPU 托管 Embedding 与 Reranker 双模型，提供高吞吐异步批处理推理接口 | `michaelf34/infinity`、PyTorch/CUDA、`transformers` |
| **`kb-server`** | `general_kb_server` | `8088` | 1. 混合检索、Qdrant `payload_schema` 实时自省与父子合并中枢<br>2. FastMCP 服务（`/mcp/sse` + Stdio，动态工具名 + `get_kb_schema`）<br>3. 独立认证子包 `auth/`（独占 `auth.db`）+ **配置中心（独占 `app_config.db`）** + 浅色 `/admin` 热配置控制台 | Python 3.11、FastAPI、FastMCP、LlamaIndex、`jieba`、`aiosqlite` |
| **`kb-agent`** | `general_kb_agent` | `8090` | 1. 显式 7 节点双源 LangGraph 智能体（本地 MCP `[L1]` + Web Sub-Agent `[W1]` 1 跳正文抓取）与 SSE 流式服务<br>2. `RemoteConfigManager` 接收 `kb-server` 配置热推（5s 防抖拉取 + `/internal/reload-config`）<br>3. 会话与通用用户档案持久化（独占 `agent_chat.db`）+ 浅色 `/chat` 问答台 | Python 3.11、FastAPI、LangGraph、`langchain-openai`、`httpx`、`BeautifulSoup`、`aiosqlite` |
| **`kb_ingest`** | *(共用模块 / CLI Profile)* | 无 | 多格式文档解析、表格保护、父子分块、配置化分类与 `custom_taggers` 正则打标、增量写入与蓝绿重刷 | `PyMuPDF`、`ebooklib`、`python-docx`、`qdrant-client` |
| **`local-llm-service`** *(独立公用)* | `local_llm_server` | `8081` | 跨项目共享的本地量化大模型推理服务，暴露标准 OpenAI 兼容接口（`/v1/chat/completions`），严禁引入 Ollama | `ghcr.io/ggml-org/llama.cpp:server-cuda` |
| **`local-searxng-service`** *(独立公用)* | `local_searxng_server` | `8082` | 跨项目共享的免 Key 元搜索引擎，开启 JSON 输出供双源检索与 `/admin` 实测调用（配额 `CPU 0.1~1c / RAM 100M~256M`） | `searxng/searxng:latest` |

### 2.2 源码与配置目录职责边界

```text
start.bat                # Windows 唯一双击运维入口（彩色导航菜单，调度 scripts/manage.ps1）
sql/                     # 独立 SQLite DDL (ddl/*.sql) 与幂等种子 DML (dml/*.sql)
scripts/
├── manage.ps1           # Windows 运维控制台内核（部署/启停/重建/预检/认证切换/局域网放行）
├── init_db.py           # 零第三方依赖 SQL 执行器（执行 sql/ddl 与 sql/dml）
└── download_models.py   # 零第三方依赖阿里魔搭并行模型下载器（4 线程 + 独立进度条）

src/
├── kb_common/           # 跨包共享层：UnifiedDynamicConfig、gateway_auth、sql_loader、web_search、Sparse、Qdrant 别名与自省、SPI 接口
├── kb_ingest/           # 文档解析（PDF/EPUB/DOCX/MD）、表格保护、父子切片与动态打标、入库引擎与 CLI
├── kb_server/
│   ├── auth/            # 独立认证子包（仓储/密码/Router/鉴权依赖，独占 auth.db）
│   ├── config_store.py  # 热配置持久化（独占 app_config.db）与 config_presets.py（3 套场景预设）
│   ├── config_router.py # ServerConfigRuntime、/api/config/runtime、/api/admin/config/* 热配置与连通性测试接口
│   ├── tasks.py         # 异步入库任务管理器与 telemetry.py（60s CPU/RAM/GPU 监控采样器）
│   └── ...              # 混合检索（filters 白名单容错）、Infinity 客户端、FastMCP、浅色 /admin 控制台
└── kb_agent/            # RemoteConfigManager、7 节点双源 LangGraph 状态机、声明式护栏、通用 user_profiles 仓储、/chat 问答台
```

---

## 3. 混合检索与向量库精细化设计（Qdrant + LlamaIndex）

### 3.1 Collection Alias 蓝绿零停机重刷
- 在线服务面向 `.env` 中 `QDRANT_ALIAS` 配置的活跃别名（默认 `kb_active`，育儿存量实例为 `parenting_kb`）读写，物理 Collection 按版本命名（`*_v1`、`*_v2`...）。
- 切换向量模型或重建索引时，`kb_ingest` 在后台新建目标 Collection 全量写入，校验通过后通过 Qdrant `update_collection_aliases` 原子切换别名，实现**零停机、无新旧向量混杂**。

### 3.2 Parent-Child 父子分块与开放 Payload 分层
- **子块（Child Node，约 280 字，重叠 50 字）**：前置注入 `[来源 - 章节路径]` 上下文，生成 `dense` + `sparse` 双路向量存入 Qdrant。
- **父块（Parent Node，约 1000 字完整小节或完整表格）**：检索命中子块后按 `parent_id` 去重还原完整 `parent_text`，送入 `bge-reranker-v2-m3` 精排；结构化表格整表保护（`is_table=true`）。
- **Qdrant Payload 分层与 SSOT 自省**：
  - **系统固定底座字段**：`doc_id`、`node_id`、`parent_id`、`parent_text`、`source`、`file_name`、`doc_type`、`chapter_path`、`page_number`、`category`、`is_table`、`created_at`、`_node_content` / `_node_type`。
  - **自由扩展自定义字段**：由 `app_config.db`（`/admin` 热配置）中的 `taxonomy.custom_taggers` 按正则关键字扫描父切片自动打标写入并建 `KEYWORD` 索引（亦兼容外部刷数程序直写，二期预留 `plugins/kb_ingest/extractors/` SPI 插件）。
  - **白名单容错与默认值兜底**：`kb-server` 通过 Qdrant 原生 `get_collection().payload_schema` 实时自省真实索引字段；检索收到 `filters` 时，非法字段自动忽略防 0 召回，单值命中配置了 `default_value` 的 `custom_taggers` 字段时自动扩展为 `IN [值, default_value]`，结果统一回填 `SearchHit.extra_fields`。

---

## 4. 显式 7 节点 LangGraph 智能体编排（`kb-agent`）

### 4.1 状态机流转拓扑

```mermaid
flowchart TD
    START(["用户输入 + 通用用户档案 (user_profiles) + 会话上下文"]) --> N1["1. intent_router (意图分诊与高危预检)"]
    N1 -->|"chitchat (日常寒暄)"| N5["5. context_budget (长上下文裁剪)"]
    N1 -->|"domain_rag / high_risk"| N2["2. query_rewrite (多轮指代消解 + 实时 Schema 传参)"]
    N2 --> N3["3. mcp_retrieve (本地 MCP + Web Sub-Agent 双源并行)"]
    N3 --> N4["4. evidence_grader (双源融合 [L1]/[W1] + CRAG 评估与熔断)"]
    N4 -->|"低置信/空命中 且 attempts < 2 (放宽过滤重写)"| N2
    N4 -->|"高置信命中 或 attempts >= 2 (熔断保底)"| N5
    N5 --> N6["6. answer_gen (流式回答生成)"]
    N6 --> N7["7. safety_guard (声明式安全护栏 + 输出提醒卡)"]
    N7 --> END(["结构化 SSE 推送 + SQLite 持久化"])
```

### 4.2 核心节点职责
1. **`intent_router`**：读取热配置（`app_config.db`）的 `intent.chitchat_patterns` 与 `guardrails.red_flag_rules`（热刷新时预编译正则，耗时 < 1ms），确定性分诊为 `chitchat` / `domain_rag` / `high_risk`。
2. **`query_rewrite`**：多轮追问或重试时，结合近期对话、用户档案（自动跳过空字段且限 600 字）与 `kb-server` 实时返回的 Qdrant `payload_schema`，还原独立检索词并按需提炼 `filters`。
3. **`mcp_retrieve`**：通过 MCP `ClientSession` 调用从 `kb-server` 动态获取的 `search_tool_name`；当 `/admin` 启用联网检索且触发条件满足时，通过 `asyncio.gather` 与 **Web Sub-Agent（默认 SearXNG + 1 跳安全网页正文抓取清洗）** 并行执行；CRAG 第 2 次重试自动放宽 `filters` 并扩大 `top_k=8`。
4. **`evidence_grader`**：融合本地证据 `[L1]` 与权威网络证据 `[W1]`（含 `fallback` 兜底模式触发、域名白名单 `strict`/`prefer` 过滤、SSRF 防护与超时静默降级），执行 `MAX_RETRIEVAL_ATTEMPTS = 2` 硬熔断与低置信保守拒答判定。
5. **`context_budget`**：按最近 6 轮、最大 4200 字符预算裁剪历史对话，稳定运行在 `Qwen3-8B` 的 `8192` 上下文窗口内。
6. **`answer_gen`**：流式调用外部公用 LLM（基于通用循证与双源融合骨架 + 热配置 `prompts`），实时分离 `<think>` 思考块与正文 Markdown。
7. **`safety_guard`**：消费命中的 `red_flag_rules`（签发去重合并的红色 `critical` 警示卡 + `must_contain_pattern` 漏提兜底横幅）与 `output_warning_rules`（扫描正文签发琥珀色 `warning` 提醒卡）。

### 4.3 结构化 SSE 事件协议（`POST /api/v1/chat/stream`）

| 事件 `type` | 核心载荷 | 前端呈现 |
| :--- | :--- | :--- |
| `meta` | `session_id`, `title`, `user_message_id` | 绑定当前会话与标题 |
| `step` | `node`, `status`, `label`, `detail` | 实时推理轨迹折叠条 |
| `citations` | `items[]`（来源/章节/页码/分类/`extra_fields`/得分/原文） | 回答底部可点击引用胶囊与原文弹窗 |
| `thinking` | `content` | 可折叠「深度思考过程」区块 |
| `token` | `content` | 主回答 Markdown 流式渲染 |
| `safety_alert` | `alerts[]`（`critical` / `warning`） | 独立红/琥珀警示卡片（低风险领域关闭时无推送） |
| `done` | `session_id`, `message_id`, `title`, `latency_ms` | 结束流式并更新侧栏与耗时 |
| `error` | `message` | 异常提示 |

---

## 5. 多用户认证、数据隔离与三 SQLite 分治存储架构

### 5.1 按域分治与纯单向依赖
- **IAM 认证域（`data/server/auth.db`）**：由 `kb-server` 内独立认证子包 **`src/kb_server/auth/`** 独占读写，承载 `users` 与 `auth_tokens`。子包零反向依赖检索/Qdrant 代码，未来可零重写独立为独立容器。
- **动态热配置域（`data/server/app_config.db`）**：由 `kb-server` 的 `ConfigStore` 独占读写，承载 `app_config_current` 与 `app_config_history`（统一保存品牌与 Base64 Icon、公用 LLM、网络数据源、检索分块、分类与 `custom_taggers`、`jieba` 词典、提示词、安全护栏、档案表单，支持 20 版历史回滚）；保存后自动通过 `POST /internal/reload-config` 推送至 `kb-agent`。
- **对话与用户档案域（`data/agent/agent_chat.db`）**：由 `kb-agent` 独占读写，承载 `chat_sessions`、`chat_messages`（`citations_json` 无迁移兼容 `source_type: local|web`）与通用 **`user_profiles(user_id, data_json, updated_at)`**。`kb-agent` 单向调用 `kb-server:8000/api/v1/auth/*` 与 `/api/config/runtime`。
- `/mcp/sse`、`/health`、`/api/v1/domain/schema`、`/api/v1/admin/ui-config`、`/api/v1/chat/ui-config`、`/api/config/runtime` 保持免登录。

### 5.2 三库实体关系模型

```mermaid
erDiagram
    users ||--o{ auth_tokens : "auth.db (kb-server/auth独占)"
    app_config_current ||--o{ app_config_history : "app_config.db (kb-server独占)"
    chat_sessions ||--o{ chat_messages : "agent_chat.db (kb-agent独占)"
    users ||--o{ chat_sessions : "user_id 逻辑隔离"
    users ||--o| user_profiles : "user_id 逻辑隔离"

    app_config_current {
        INTEGER id PK
        INTEGER version
        TEXT config_json "UnifiedDynamicConfig 全量 JSON"
        TEXT jieba_dict_text
        TEXT updated_by
        TEXT updated_at
    }

    app_config_history {
        INTEGER version PK
        TEXT config_json
        TEXT jieba_dict_text
        TEXT change_summary
        TEXT updated_by
        TEXT created_at
    }

    users {
        TEXT id PK
        TEXT username UK
        TEXT display_name
        TEXT password_hash
        TEXT role "admin | member"
        INTEGER is_active
        INTEGER must_change_password
        TEXT last_login_at
        TEXT created_at
    }

    auth_tokens {
        TEXT token PK
        TEXT user_id FK
        TEXT expires_at
        TEXT created_at
    }

    user_profiles {
        TEXT user_id PK
        TEXT data_json "按热配置 profile_schema 动态存储"
        TEXT updated_at
    }

    chat_sessions {
        TEXT id PK
        TEXT user_id
        TEXT title
        INTEGER pinned
        TEXT collection_name
        TEXT created_at
        TEXT updated_at
    }

    chat_messages {
        TEXT id PK
        TEXT session_id FK
        TEXT role
        TEXT content
        TEXT thinking
        TEXT citations_json
        TEXT trace_json
        TEXT safety_alerts_json
        TEXT feedback
        INTEGER latency_ms
        TEXT created_at
    }
```

---

## 6. 离线入库与外部 MCP 协同机制

### 6.1 异步非阻塞入库与运维任务
`kb-server` 将文件上传入库、目录增量扫描、单文档重刷与全量蓝绿重刷封装为后台异步任务（`TaskManager`），请求立即返回 `task_id` 并通过 `/api/v1/admin/tasks` 实时上报进度，不阻塞在线检索与 MCP 调用。

### 6.2 外部 MCP 工具契约
`kb-server` 通过 FastMCP（SSE `/mcp/sse` + Stdio `python -m kb_server.mcp_stdio`）对外暴露三个标准工具（默认服务名 `local-kb`、检索工具名 `search_kb`，可通过 `.env` `MCP_SERVER_NAME` / `MCP_SEARCH_TOOL_NAME` 覆盖）：
- `<search_tool_name>(query, collection_name?, category?, source?, filters?, top_k=5)`（默认 `search_kb`，育儿实例可配 `search_parenting_kb`）：返回带来源、章节、页码、分类、通用标签、得分与完整父段落的格式化证据，低置信时附加 `[LOW_CONFIDENCE]` 标记。
- `get_kb_schema(collection_name?)`：实时返回当前活跃 Collection 的 Qdrant `payload_schema`、自定义索引字段、合法分类与检索工具名。
- `list_kb_sources()`：列出当前活跃知识库已收录的全部文档、片段数量及覆盖分类。

> 详细部署排障与使用说明参见 [部署指南](../guides/deployment.md) 与 [使用指南](../guides/user_guide.md)；双端界面交互规范参见 [双端 UI/UX 设计规范](../product/ui_design.md)。
