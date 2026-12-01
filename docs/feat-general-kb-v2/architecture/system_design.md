# General-KB（v2.0）系统总体架构与详细设计

> **定位**：面向个人、家庭与小团队自用的全本地化**通用领域知识库与多用户 AI 问答底座**（单实例专注单领域，通过独立部署支持多领域），集成 **Qdrant 混合向量库**、**Infinity GPU 嵌入与重排引擎**、**`llama.cpp` 本地量化大模型**、**显式 7 节点 LangGraph 智能体**、**FastMCP 协议服务**与 **配置驱动双端 Web 控制台**，实现 100% 本地闭环与零云端数据外泄。  
> **领域解耦与配置契约详解**：参见同目录 [design.md](./design.md) 与 [tasks.md](./tasks.md)。

---

## 1. 硬件基线与模型算力规划

系统面向 **32 GB RAM + NVIDIA 16 GB VRAM** 宿主机设计，5 容器全量运行时实测显存占用约 **13.0 / 16.0 GB**（预留 ~3.0 GB 裕量给 KV Cache、批处理与宿主机桌面渲染）：

| 组件 | 承载模型 / 规格 | 运行引擎 | 显存占用（实测） | 关键参数 |
| :--- | :--- | :--- | :---: | :--- |
| **稠密向量化** | `Qwen/Qwen3-Embedding-0.6B` | `infinity-models` (`:7997`) | ~4.2 GB（双模型合计） | `1024` 维 Cosine，检索指令前缀由 `kb_server.yaml` 配置，支持 `.env` 切换 `4B` |
| **交叉编码重排** | `BAAI/bge-reranker-v2-m3` | `infinity-models` (`:7997`) | 计入上项 | Top-30 候选精排输出 Top-5，低置信阈值 `0.25` |
| **稀疏词法检索** | `jieba` + 可选 `config/jieba_dict.txt` + Qdrant IDF | `kb-server` / `qdrant` (CPU) | 0 GB | `jieba_dict.txt` 作为默认词典的增量补充词表共同参与分词，缺失优雅降级 |
| **本地量化大模型** | `Qwen3-8B-Q4_K_M.gguf` | `llama.cpp:server-cuda` (`:8081`) | ~8.4 GB | `8192` 上下文、`--jinja`、实测 ~49 tok/s，支持 `/no_think`（严禁引入 Ollama） |

---

## 2. 系统运行机制全景架构

全系统划分为**终端与协议接入**、**应用编排与智能体中枢**、**本地 GPU 推理集群**、**本地持久化存储与资产底座**四大功能域，覆盖按组件配置只读挂载、离线文档入库、在线混合检索、7 节点智能体流式问答与独立认证子包鉴权主干链路：

![General-KB (v2.0) 全本地通用知识库与智能体全景架构](./images/system_architecture.svg)

### 2.1 容器服务清单（5 容器 Docker Compose 编排）

| 服务名 | 容器名 | 宿主机端口 | 核心职责 | 核心技术栈 |
| :--- | :--- | :--- | :--- | :--- |
| **`qdrant`** | `parenting_kb_qdrant` | `6333` / `6334` | 存储 Dense + Sparse 双路向量与开放 Payload（底座字段 + 领域自定义字段）；执行原生 RRF 混合召回、动态过滤与 Alias 原子切换 | `qdrant/qdrant` (Rust) |
| **`infinity-models`** | `parenting_kb_infinity` | `7997` | 单容器 GPU 托管 Embedding 与 Reranker 双模型，提供高吞吐异步批处理推理接口 | `michaelf34/infinity`、PyTorch/CUDA、`transformers` |
| **`llm-server`** | `parenting_kb_llm` | `8081` | 本地量化大模型推理服务，暴露标准 OpenAI 兼容接口（`/v1/chat/completions`），严禁引入 Ollama | `ghcr.io/ggml-org/llama.cpp:server-cuda` |
| **`kb-server`** | `parenting_kb_server` | `8088` | 1. 混合检索、Qdrant `payload_schema` 实时自省与父子合并中枢<br>2. FastMCP 服务（`/mcp/sse` + Stdio，动态工具名 + `get_kb_schema`）<br>3. 内置独立认证子包 `src/kb_server/auth/`（独占 `auth.db`）与配置化 `/admin` 控制台 | Python 3.11、FastAPI、FastMCP、LlamaIndex、`jieba`、`aiosqlite` |
| **`kb-agent`** | `parenting_kb_agent` | `8090` | 1. 显式 7 节点 LangGraph 通用智能体与 SSE 流式服务（由 `kb_agent.yaml` 驱动）<br>2. 会话与通用用户档案持久化（独占 `agent_chat.db`），单向调 `kb-server` 鉴权与检索<br>3. 浅色配置化 `/chat` 智能问答台 | Python 3.11、FastAPI、LangGraph、`langchain-openai`、`aiosqlite` |
| **`kb_ingest`** | *(共用模块 / CLI Profile)* | 无 | 多格式文档解析、表格保护、父子分块、配置化分类与 `custom_taggers` 关键字打标、增量写入与蓝绿重刷 | `PyMuPDF`、`ebooklib`、`python-docx`、`qdrant-client` |

### 2.2 源码与配置目录职责边界

```text
config/                  # 只读挂载 ./config:/app/config:ro（纯静态配置，不打包进镜像）
├── README.md            # 配置文件说明手册与 jieba_dict.txt 补充词典原理
├── system.yaml          # 全局公共名片（4 字段：id / name / subtitle / disclaimer）
├── kb_server.yaml       # 仅 kb-server & kb_ingest 读取（存储/Qdrant/MCP/分类/入库打标/admin_ui）
├── kb_agent.yaml        # 仅 kb-agent 读取（存储/上游/profile_schema/prompts/intent/guardrails/chat_ui）
└── jieba_dict.txt       # [可选] 仅 kb-server & kb_ingest 读取的 jieba 补充词典

src/
├── kb_common/           # app_config 三组件配置加载、运行配置、通用模型、SPI 接口、Sparse 编码、Qdrant 别名与自省
├── kb_ingest/           # 文档解析（PDF/EPUB/DOCX/MD）、表格保护、父子切片与动态打标、入库引擎与 CLI
├── kb_server/
│   ├── auth/            # 独立认证子包（仓储/密码/Router/鉴权依赖，零反向依赖检索与 Qdrant 代码）
│   └── ...              # 混合检索（filters 白名单容错）、Infinity 客户端、FastMCP、/admin 后端与前端
└── kb_agent/            # 7 节点 LangGraph 状态机、声明式护栏、通用 user_profiles 仓储、/chat 后端与前端
```

---

## 3. 混合检索与向量库精细化设计（Qdrant + LlamaIndex）

### 3.1 Collection Alias 蓝绿零停机重刷
- 在线服务面向 `kb_server.yaml` 中配置的活跃别名（默认 `kb_active`，育儿存量实例为 `parenting_kb`）读写，物理 Collection 按版本命名（`*_v1`、`*_v2`...）。
- 切换向量模型或重建索引时，`kb_ingest` 在后台新建目标 Collection 全量写入，校验通过后通过 Qdrant `update_collection_aliases` 原子切换别名，实现**零停机、无新旧向量混杂**。

### 3.2 Parent-Child 父子分块与开放 Payload 分层
- **子块（Child Node，约 280 字，重叠 50 字）**：前置注入 `[来源 - 章节路径]` 上下文，生成 `dense` + `sparse` 双路向量存入 Qdrant。
- **父块（Parent Node，约 1000 字完整小节或完整表格）**：检索命中子块后按 `parent_id` 去重还原完整 `parent_text`，送入 `bge-reranker-v2-m3` 精排；结构化表格整表保护（`is_table=true`）。
- **Qdrant Payload 分层与 SSOT 自省**：
  - **系统固定底座字段**：`doc_id`、`node_id`、`parent_id`、`parent_text`、`source`、`file_name`、`doc_type`、`chapter_path`、`page_number`、`category`、`is_table`、`created_at`、`_node_content` / `_node_type`。
  - **自由扩展自定义字段**：一期由 `kb_server.yaml` 的 `taxonomy.custom_taggers` 按正则关键字扫描父切片自动打标写入并建 `KEYWORD` 索引（亦兼容外部刷数程序直写，二期预留 `plugins/kb_ingest/extractors/` SPI 插件）。
  - **白名单容错与默认值兜底**：`kb-server` 通过 Qdrant 原生 `get_collection().payload_schema` 实时自省真实索引字段；检索收到 `filters` 时，非法字段自动忽略防 0 召回，单值命中配置了 `default_value` 的 `custom_taggers` 字段时自动扩展为 `IN [值, default_value]`，结果统一回填 `SearchHit.extra_fields`。

---

## 4. 显式 7 节点 LangGraph 智能体编排（`kb-agent`）

### 4.1 状态机流转拓扑

```mermaid
flowchart TD
    START(["用户输入 + 通用用户档案 (user_profiles) + 会话上下文"]) --> N1["1. intent_router (意图分诊与高危预检)"]
    N1 -->|"chitchat (日常寒暄)"| N5["5. context_budget (长上下文裁剪)"]
    N1 -->|"domain_rag / high_risk"| N2["2. query_rewrite (多轮指代消解 + 实时 Schema 传参)"]
    N2 --> N3["3. mcp_retrieve (MCP 混合检索与重排)"]
    N3 --> N4["4. evidence_grader (CRAG 证据评估与熔断)"]
    N4 -->|"低置信/空命中 且 attempts < 2 (放宽过滤重写)"| N2
    N4 -->|"高置信命中 或 attempts >= 2 (熔断保底)"| N5
    N5 --> N6["6. answer_gen (流式回答生成)"]
    N6 --> N7["7. safety_guard (声明式安全护栏 + 输出提醒卡)"]
    N7 --> END(["结构化 SSE 推送 + SQLite 持久化"])
```

### 4.2 核心节点职责
1. **`intent_router`**：读取 `kb_agent.yaml` 的 `intent.chitchat_patterns` 与 `guardrails.red_flag_rules`（启动期预编译正则，耗时 < 1ms），确定性分诊为 `chitchat` / `domain_rag` / `high_risk`。
2. **`query_rewrite`**：多轮追问或重试时，结合近期对话、用户档案（自动跳过空字段且限 600 字）与 `kb-server` 实时返回的 Qdrant `payload_schema`，还原独立检索词并按需提炼 `filters`。
3. **`mcp_retrieve`**：通过 MCP `ClientSession` 调用从 `kb-server` 动态获取的 `search_tool_name`；CRAG 第 2 次重试自动放宽 `filters` 并扩大 `top_k=8`。
4. **`evidence_grader`**：解析通用格式引用片段（来源/章节/页码/分类/通用 `| 标签:`/得分/原文），执行 `MAX_RETRIEVAL_ATTEMPTS = 2` 硬熔断与低置信保守拒答判定。
5. **`context_budget`**：按最近 6 轮、最大 4200 字符预算裁剪历史对话，稳定运行在 `Qwen3-8B` 的 `8192` 上下文窗口内。
6. **`answer_gen`**：流式调用 `llama.cpp`（基于通用循证骨架 + `kb_agent.yaml` `prompts`），实时分离 `<think>` 思考块与正文 Markdown。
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

## 5. 多用户认证、数据隔离与双 SQLite 分治存储架构

### 5.1 按域分治与纯单向依赖
- **IAM 认证域（`data/server/auth.db`）**：由 `kb-server` 内独立认证子包 **`src/kb_server/auth/`** 独占读写，承载 `users` 与 `auth_tokens`。子包零反向依赖检索/Qdrant 代码，未来可零重写独立为第 6 容器。
- **对话与用户档案域（`data/agent/agent_chat.db`）**：由 `kb-agent` 独占读写，承载 `chat_sessions`、`chat_messages` 与通用 **`user_profiles(user_id, data_json, updated_at)`**（启动时幂等迁移存量 `baby_profiles`）。`kb-agent` 单向调用 `kb-server:8000/api/v1/auth/*` 完成登录与 Token 校验。
- `/mcp/sse`、`/health`、`/api/v1/domain/schema`、`/api/v1/admin/ui-config`、`/api/v1/chat/ui-config` 保持免登录。

### 5.2 双库实体关系模型

```mermaid
erDiagram
    users ||--o{ auth_tokens : "auth.db (kb-server/auth独占)"
    chat_sessions ||--o{ chat_messages : "agent_chat.db (kb-agent独占)"
    users ||--o{ chat_sessions : "user_id 逻辑隔离"
    users ||--o| user_profiles : "user_id 逻辑隔离"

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
        TEXT data_json "按 kb_agent.yaml profile_schema 动态存储"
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
`kb-server` 通过 FastMCP（SSE `/mcp/sse` + Stdio `python -m kb_server.mcp_stdio`）对外暴露三个标准工具（服务名与检索工具名由 `config/kb_server.yaml` 动态配置）：
- `<search_tool_name>(query, collection_name?, category?, source?, filters?, top_k=5)`（默认 `search_kb`，育儿实例可配 `search_parenting_kb`）：返回带来源、章节、页码、分类、通用标签、得分与完整父段落的格式化证据，低置信时附加 `[LOW_CONFIDENCE]` 标记。
- `get_kb_schema(collection_name?)`：实时返回当前活跃 Collection 的 Qdrant `payload_schema`、自定义索引字段、合法分类与检索工具名。
- `list_kb_sources()`：列出当前活跃知识库已收录的全部文档、片段数量及覆盖分类。

> 详细部署排障与配置说明参见 [部署指南](../guides/deployment.md)、[config/README.md](../../../config/README.md) 与 [使用指南](../guides/user_guide.md)；双端界面交互规范参见 [双端 UI/UX 设计规范](../product/ui_design.md)。
