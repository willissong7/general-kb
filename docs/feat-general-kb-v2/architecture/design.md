# 通用本地知识库与智能体系统（v2.0）架构与领域解耦设计方案

> **分支版本**：`feat/general-kb-v2`  
> **设计原则**：通用底座下沉、领域个性上移；**单实例专注单领域**（多领域通过部署多套独立实例实现，不在单实例内强耦合多领域路由）；**配置按组件严格隔离**（`system.yaml` + `kb_server.yaml` + `kb_agent.yaml`），并以 **Qdrant 自身 `payload_schema` 为自定义字段唯一事实来源（SSOT）**。

---

## 1. 架构定位与核心边界

### 1.1 核心定位
将现有经过完整验证的 5 容器育儿知识库系统（`Qdrant` + `Infinity GPU` + `llama.cpp` + `LangGraph` + `FastMCP` + 双 SQLite）抽象为一套**通用、全本地化、零云端数据外泄的领域知识库与智能问答底座**。

不同行业的部署者（家长/育儿、医生/临床医学、律师/法规案例、厨师/菜谱工艺、工程师/运维手册）均可直接复用同一套底层代码与 Docker 编排，**无需修改一行源码**，只需填写当前实例的组件配置文件（`config/` 目录）并上传本领域文档，即可快速构建专属智能知识库系统。

### 1.2 单实例单领域与根目录职责边界（硬约束）
- **一套运行环境只专注一个领域**：系统内部不设多领域切换器，也不在仓库中堆积 `domains/parenting`、`domains/cooking` 等多领域目录。
- **多领域扩展方式**：如需同时运营“育儿”与“菜谱”两个知识库，分别部署两套独立实例（独立端口、独立 `data/` 卷、独立 `config/` 目录），实现物理级资源、数据、词典、提示词与权限隔离。
- **根目录四分离规范**：
  ```text
  config/                        # 纯静态配置（仅 YAML 与词典，严禁放可执行代码）
  ├── README.md                  # 配置文件说明手册（写清每个文件的用途、加载方与 jieba_dict.txt 补充词典原理）
  ├── system.yaml                # 全局名片（仅 4 行公共品牌信息）
  ├── kb_server.yaml             # 仅 kb-server & kb_ingest 读取（Qdrant / 入库 / MCP / /admin）
  ├── kb_agent.yaml              # 仅 kb-agent 读取（SQLite 档案模板 / Prompt / 意图 / 护栏 / /chat）
  └── jieba_dict.txt             # [可选] 仅 kb-server & kb_ingest 读取，作为 jieba 默认词典的补充词表共同参与分词
  plugins/                       # [二期预留] 可执行 SPI 插件（按宿主模块分目录，热插拔）
  └── kb_ingest/
      └── extractors/            # 继承 BaseMetadataExtractor 的 *.py 实现类
  src/                           # 通用底座核心源码
  data/                          # 运行时持久化数据卷（Qdrant / 双 SQLite / 模型 / 原始文档）
  ```
  > 仓库仅提交通用空白模板 `config/*.example.yaml` 及参考示例文档，不内置特定行业生产配置。

---

## 2. 存量“育儿领域”耦合点全链路深度剖析

经逐文件扫描 `src/` 全部源码（16 个文件存在领域硬编码），下表完整还原了每个育儿专用字段/规则在系统 5 大链路中的真实作用，以及通用化后的去耦合解法：

| 育儿专用要素 | 当前在系统中的真实用途（全链路追踪） | 通用化抽象方案与归属配置 |
| :--- | :--- | :--- |
| **`age_stage`（月龄段）** | 1. **入库 (`chunker.py`)**：正则扫描父切片自动打标写入 Qdrant Payload<br>2. **存储 (`qdrant_admin.py`)**：为 `age_stage` 建 `KEYWORD` 索引<br>3. **检索 (`retrieval.py`)**：按 `IN [目标月龄, "通用"]` 硬过滤<br>4. **Agent (`graph.py` / `guards.py`)**：从档案取月龄传给 MCP，并触发 `0-3月+发热` 红旗<br>5. **前端 (`admin.html` / `chat.html`)**：下拉筛选框与快捷标签 | **彻底移除 `age_stage` 硬编码，不再造 `filter_facets` 中间层**：<br>- **写入侧（`kb_server.yaml`）**：一期通过 `taxonomy.custom_taggers` 配置化正则关键字匹配写入 Qdrant 并建 `KEYWORD` 索引（天然兼容外部程序直写，二期预留 `plugins/kb_ingest/extractors/` SPI 插件）；零自定义字段亦可开箱即用<br>- **发现与查询侧**：`kb-server` 直接读取 Qdrant 原生 `payload_schema` 作为唯一事实来源，通过 `get_kb_schema()` 暴露给 Agent，并在 `search_kb` 提供通用 `filters: dict` 透传 |
| **`category`（主题分类）** | 1. **入库 (`chunker.py`)**：按关键词词表归类为 `疾病护理`/`喂养`/`睡眠`/`生长发育`/`疫苗`/`综合育儿`<br>2. **存储/检索**：建 `KEYWORD` 索引，支持过滤与 `/admin` ECharts 环形图统计<br>3. **MCP (`mcp_app.py`)**：在工具描述中枚举合法分类 | 抽象为 **`kb_server.yaml` → `taxonomy.categories`**（`default_category` + `{name, keywords[]}` 列表）：<br>- 入库切片器动态读取配置做关键词打标<br>- `/admin` 分类筛选与环形图自动展示当前领域的真实分类，零硬编码 |
| **`baby_profiles`（宝宝档案）** | 1. **存储 (`kb_agent/storage.py`)**：固定列（`name`/`age_stage`/`birth_date`/`weight_kg`/`allergies`/`feeding_mode`/`notes`）+ 30 天过期检测<br>2. **Agent (`prompts.py` / `graph.py`)**：拼装为文本注入 System Prompt 与查询改写 Prompt<br>3. **前端 (`chat.html`)**：固定表单弹窗与侧栏摘要卡 | 抽象为 **`kb_agent.yaml` → `profile_schema` + SQLite `user_profiles`**：<br>- `profile_schema` 仅定义空白表单结构（与 Qdrant 字段零耦合）；实际用户填写的数据按 `user_id` 存入 SQLite `user_profiles(user_id, data_json, updated_at)`<br>- 运行期由 `kb-agent` 结合「用户档案 + Qdrant 实时 `payload_schema`」自动决定提炼 `filters` 或融入查询词<br>- 法律/技术文档库设 `enabled: false`，侧栏自动隐藏档案入口 |
| **`pediatric_dict.txt`（专业词典）** | **入库与检索 (`sparse.py` / `engine.py` / `retrieval.py`)**：加载至 `jieba` 提升医学专词（如“对乙酰氨基酚”“热性惊厥”）的 BM25 稀疏切词精度 | 抽象为 **可选领域词典 `config/jieba_dict.txt`**（仅 `kb-server` & `kb_ingest` 读取）：<br>- 存在则自动加载进 `jieba`；不存在或为空则优雅降级为 `jieba` 默认词典，零报错 |
| **Agent 与向量提示词** | 1. **`kb_agent/prompts.py`**：写死了“智能育儿顾问”“《崔玉涛育儿百科》”等角色与约束<br>2. **`kb_common/config.py`**：写死了 Embedding 检索指令 `"Given a parenting or pediatric health question..."` | 按组件拆分：<br>- Agent 提示词归 **`kb_agent.yaml` → `prompts`**（底层只留通用循证骨架）<br>- Embedding 检索提示词归 **`kb_server.yaml` → `embed_query_instruction`**（内置通用默认值，普通用户无需改） |
| **儿科安全护栏与意图分诊** | **`kb_agent/guards.py`**：写死了寒暄正则、6 类儿科红旗正则、`0-3月+发热` 组合规则及用药剂量警示正则 | 拆分为 **`kb_agent.yaml` → `intent` + `guardrails`**（纯文本正则，与 `profile_schema` 零耦合）：<br>- `intent.chitchat_patterns` 驱动 Node 1 寒暄分流<br>- `guardrails.red_flag_rules` / `output_warning_rules` 驱动 Node 1 高危预检与 Node 7 红黄警示卡；低风险领域留空 `[]` 即可关闭 |
| **Qdrant 与 MCP 命名** | **`kb_common/config.py` / `kb_server/mcp_app.py`**：写死 `parenting_kb`、`parenting_kb_v1`、`FastMCP("parenting-kb")`、`search_parenting_kb` | 统一归 **`kb_server.yaml` → `qdrant` + `mcp`**；`kb-agent` 通过 `kb-server` 的 `get_kb_schema()` 动态获取检索工具名，不重复配置，保持单向依赖 |
| **双端 UI 品牌与预设内容** | **`chat.html` / `admin.html`**：写死标题、副标题、4 张育儿预设问题卡、底部医疗免责声明、`/admin` 检索示例 | 公共品牌归 **`system.yaml`**，`/admin` 专属文案归 **`kb_server.yaml` → `admin_ui`**，`/chat` 专属文案归 **`kb_agent.yaml` → `chat_ui`**；双端各暴露免登录 `ui-config` 接口动态渲染，彻底消除硬编码领域词 |

---

## 3. 按组件隔离的配置契约（`config/`）

> **配置加载、优先级与安全边界**：`config/` 目录通过 Docker Volume **只读挂载**（`./config:/app/config:ro`，不打包进镜像）供应用组件启动/运行时读取；优先级严格遵循 **`.env` 环境变量 > `config/*.yaml` > 代码内置默认值**。仓库仅提交 `config/*.example.yaml` 模板（真实生产配置不入库），敏感密钥（如可选 `QDRANT_API_KEY`）建议优先通过 `.env` 注入覆盖。

### 3.1 `config/system.yaml`（全局公共名片 — `kb-server` 与 `kb-agent` 共同读取）

仅存放极简的跨端公共品牌信息（4 个字段），绝不掺杂任何业务或存储配置：

```yaml
# config/system.yaml — 实例公共名片（kb-server & kb-agent 共享）
id: "general"                          # 实例唯一标识（如 parenting / cooking），用于日志与自检
name: "本地智能知识库助手"               # /chat、/admin 页面主标题与登录页品牌名
subtitle: "本地权威循证检索与问答"        # 页面副标题说明
disclaimer: "回答基于本地知识库生成，仅供辅助参考。"  # /chat 输入框底部免责声明
```

### 3.2 `config/kb_server.yaml`（知识库与检索域 — 仅 `kb-server` 与 `kb_ingest` 读取）

管辖 Qdrant 向量库、文档入库分类与关键字打标、FastMCP 对外命名及 `/admin` 后台展示。改动后**只需重启 `kb-server`**，完全不影响 `kb-agent`：

```yaml
# config/kb_server.yaml — 仅 kb-server & kb_ingest 消费
# 1. 本地存储与文件目录（对应 kb-server 独占 auth.db 与文档目录）
storage:
  auth_db_path: "/app/data/server/auth.db"        # kb-server 独占 SQLite 认证库
  raw_docs_dir: "/app/data/raw_docs"              # 原始上传文档目录
  jieba_dict_path: "/app/config/jieba_dict.txt" # 可选 jieba 专业分词词典

# 2. Qdrant 向量库连接与命名（.env 环境变量可覆盖）
qdrant:
  url: "http://qdrant:6333"                       # Qdrant 连接地址
  api_key: ""                                     # 可选，留空免密；真实密钥建议由 .env QDRANT_API_KEY 注入
  alias: "kb_active"                              # 活跃别名（育儿存量实例填 parenting_kb）
  initial_collection: "kb_active_v1"              # 首次建库物理集合名（育儿存量实例填 parenting_kb_v1）

# 3. Infinity 向量与重排推理服务连接
infinity:
  url: "http://infinity-models:7997"

# 4. MCP 服务与工具命名（多套独立实例接入同一外部客户端时防重名冲突）
mcp:
  server_name: "local-kb"              # FastMCP 服务名（原写死 "parenting-kb"）
  search_tool_name: "search_kb"        # 检索工具名（原写死 "search_parenting_kb"；kb-agent 自动向 kb-server 拉取该名）
  tool_description: "在本地知识库中检索权威资料片段并返回出处页码。"

# 5. 向量模型检索提示词前缀（仅搜索提问转向量时拼接，入库不加；内置通用默认值，普通用户无需修改）
embed_query_instruction: "Instruct: Given a user question, retrieve relevant passages from the knowledge base.\nQuery: "

# 6. 文档主题分类与入库打标规则（仅在 kb_ingest 入库切片时生效）
taxonomy:
  default_category: "综合资料"
  categories:
    - name: "核心规范"
      keywords: ["标准", "规范", "指南"]
    - name: "常见问题"
      keywords: ["排查", "故障", "问答"]
  # [可选] 一期自定义字段入库关键字打标（扫描父切片全文写入 Qdrant Payload 并自动建 KEYWORD 索引；不需要留空 []）
  custom_taggers: []
  # 示例（育儿月龄）：
  # - field: "age_stage"
  #   default_value: "通用"
  #   patterns:
  #     "0-3月": "(新生儿|满月|0[-~到至]3个?月|[123]个?月(内|大|宝宝|婴儿))"
  #     "3-6月": "([3456]个?月|3[-~到至]6个?月|半岁)"

# 7. /admin 管理后台专属文案
admin_ui:
  search_placeholder: "输入测试问题验证混合检索与重排效果..."
```

### 3.3 `config/kb_agent.yaml`（智能体与对话域 — 仅 `kb-agent` 读取）

管辖 SQLite 用户档案表单模板、7 节点 LangGraph 提示词、意图分流、安全护栏及 `/chat` 问答台展示。改动后**只需重启 `kb-agent`**，完全不影响 `kb-server` 与向量库：

```yaml
# config/kb_agent.yaml — 仅 kb-agent 消费
# 1. 本地存储（kb-agent 独占 SQLite 对话与档案库）
storage:
  agent_db_path: "/app/data/agent_chat.db"        # 宿主机对应 ./data/agent/agent_chat.db

# 2. 上游服务连接地址（.env 环境变量可覆盖）
upstream:
  llm_base_url: "http://llm-server:8080/v1"       # llama.cpp OpenAI 兼容接口
  mcp_server_url: "http://kb-server:8000/mcp/sse" # kb-server 内网 MCP SSE 地址

# 3. 用户个人档案表单模板（仅定义空白表单 Schema，与 Qdrant 零耦合；实际数据按 user_id 存于 SQLite user_profiles 表）
profile_schema:
  enabled: false
  title: "个人偏好档案"
  stale_days: 0                        # >0 时超过指定天数提醒更新（如育儿设 30）
  fields: []
  # 示例字段：
  # - key: "age_stage"
  #   label: "当前阶段"
  #   type: "select"                   # text | select | date | textarea
  #   options: ["0-3月", "3-6月", "6-12月", "1-3岁", "3岁以上"]
  # - key: "allergies"
  #   label: "过敏史/禁忌"
  #   type: "textarea"
  #   placeholder: "例如：青霉素过敏、海鲜忌口"

# 4. 智能体提示词配置（与底层通用循证骨架自动拼接）
prompts:
  role_instruction: "你是一位专业、严谨的本地知识库顾问，严格依据检索到的本地权威资料回答问题。"
  style_instruction: "表达结构清晰、分点呈现，结论先行。"
  rewrite_domain_hint: "将口语化追问改写为适合专业知识库检索的规范独立查询词。"

# 5. 意图分流配置（对应 7 节点流程图 Node 1 intent_router）
intent:
  chitchat_patterns:                   # 命中则判为 chitchat，直接跳过知识库检索快速回复
    - "^(你好|您好|hi|hello|谢谢|再见|你是谁)[！!。.~～\\s]*$"

# 6. 可插拔安全护栏（对应 Node 1 高危预检 + Node 7 safety_guard；纯文本正则，与 profile_schema 零耦合；低风险领域留空 []）
guardrails:
  red_flag_rules: []
  # 示例：
  # - label: "高危急症"
  #   pattern: "(抽搐|呼吸困难|昏迷|新生儿.{0,6}发[烧热])"
  #   alert_title: "紧急就医提示"
  #   alert_message: "请立即前往医院急诊就诊。"
  #   must_contain_pattern: "(就医|医院|急诊|120)"
  output_warning_rules: []

# 7. /chat 问答台专属文案与快捷入口
chat_ui:
  welcome_title: "今天想检索什么知识？"
  welcome_subtitle: "优先检索本地权威资料并标注来源出处，支持多轮追问与原文溯源。"
  input_placeholder: "输入你的问题...（Enter 发送，Shift+Enter 换行）"
  preset_cards:
    - title: "快速上手"
      prompt: "帮我总结知识库里最核心的参考资料有哪些？"
```

### 3.4 逐字段详解与现网源码/流程图对应字典

#### A. `config/system.yaml`（公共名片）

| 字段路径 | 类型 | 对应现网位置与消费方 | 作用与缺省行为 |
| :--- | :--- | :--- | :--- |
| `id` | `string` | `kb-server` / `kb-agent` 启动加载 | 实例唯一标识（如 `parenting`、`cooking`），用于日志与配置自检 |
| `name` | `string` | `chat.html` / `admin.html` 标题与登录页 | 页面主标题与品牌名；缺省为 `"本地智能知识库助手"` |
| `subtitle` | `string` | `chat.html` 侧栏与登录页副标题 | 副标题说明；缺省为 `"本地权威循证检索与问答"` |
| `disclaimer` | `string` | `chat.html` 输入框底部免责文案 | 页面底部免责声明文案（如医疗免责/法律免责/通用参考声明） |

#### B. `config/kb_server.yaml`（仅 `kb-server` & `kb_ingest`）

| 字段路径 | 类型 | 对应现网位置与消费方 | 作用与缺省行为 |
| :--- | :--- | :--- | :--- |
| `storage.auth_db_path` / `raw_docs_dir` / `jieba_dict_path` | `string` | `kb_common/config.py` & `docker-compose.yml`（原 `AUTH_DB_PATH` / `RAW_DOCS_DIR` / `PEDIATRIC_DICT_PATH`） | `kb-server` 独占 SQLite 认证库路径、原始文档目录与可选分词词典路径（`.env` 可覆盖） |
| `qdrant.url` / `qdrant.api_key` | `string` | `kb_common/config.py` + `qdrant_admin.py` | Qdrant 连接地址与可选 API Key（留空免密；真实密钥建议走 `.env` `QDRANT_API_KEY` 覆盖） |
| `qdrant.alias` | `string` | `kb_common/config.py`（原 `qdrant_alias`） | 默认 Qdrant 活跃别名（未在 `.env` 覆盖 `QDRANT_ALIAS` 时生效）；存量育儿实例填 `parenting_kb` |
| `qdrant.initial_collection` | `string` | `kb_common/config.py`（原 `qdrant_initial_collection`） | 首次初始化时的物理集合名；存量育儿实例填 `parenting_kb_v1` |
| `infinity.url` | `string` | `kb_common/config.py`（原 `INFINITY_URL`） | Infinity GPU Embedding/Rerank 推理服务地址 |
| `mcp.server_name` | `string` | `kb_server/mcp_app.py`（原写死 `FastMCP("parenting-kb")`） | FastMCP 服务注册名，多套实例接入同一外部客户端时防冲突 |
| `mcp.search_tool_name` | `string` | `kb_server/mcp_app.py`（原写死 `search_parenting_kb`） | 检索工具名（默认 `search_kb`）；`kb-agent` 通过 `get_kb_schema()` 动态获取，无需重复配置 |
| `mcp.tool_description` | `string` | `kb_server/mcp_app.py` docstring | 动态拼入检索工具描述，供外部 `agy` / Claude / Codex 理解当前知识库领域 |
| `embed_query_instruction` | `string` | `kb_common/config.py`（原写死 `query_instruction`） | 给 `Qwen3-Embedding` 看的检索提示词前缀（仅搜索提问时拼接，入库不加）；有通用默认值，普通用户无需改 |
| `taxonomy.default_category` | `string` | `kb_ingest/chunker.py`（原默认 `"综合育儿"`） | 当文档片段未命中任何分类关键词时的兜底分类名（如 `"综合资料"`） |
| `taxonomy.categories[]` | `list` | `kb_ingest/chunker.py` + `admin.html` 环形图/筛选 + `mcp_app.py` | 每项含 `name` 和 `keywords[]`；入库自动归类写入 Qdrant `category` 字段，`/admin` 环形图与筛选自动读取 |
| `taxonomy.custom_taggers[]` | `list` | `kb_ingest/chunker.py`（原 `_AGE_PATTERNS` + `infer_age_stages()`） | **[可选，仅入库期生效]** 一期通过正则关键字扫描父切片全文（`[书名 - 章节] 正文`）自动打标写入 Qdrant 并建 `KEYWORD` 索引；每项含 `field`、`default_value`、`patterns`。不需要时留空 `[]` |
| `admin_ui.search_placeholder` | `string` | `admin.html` 混合检索 Playground | Playground 搜索框占位提示语 |

#### C. `config/kb_agent.yaml`（仅 `kb-agent`）

| 字段路径 | 类型 | 对应现网位置与消费方 | 作用与缺省行为 |
| :--- | :--- | :--- | :--- |
| `storage.agent_db_path` | `string` | `kb_agent/config.py`（原 `AGENT_DB_PATH`） | `kb-agent` 独占 SQLite 对话与档案库路径（`.env` 可覆盖） |
| `upstream.llm_base_url` / `mcp_server_url` | `string` | `kb_agent/config.py`（原 `LLM_BASE_URL` / `MCP_SERVER_URL`） | 本地 `llama.cpp` 推理地址与 `kb-server` 内网 MCP SSE 地址（`.env` 可覆盖） |
| `profile_schema.enabled` | `bool` | `chat.html` 侧栏 + `kb_agent/graph.py` | `false` 时 `/chat` 自动隐藏档案入口（如律师/纯文档库场景） |
| `profile_schema.title` | `string` | `chat.html` 侧栏摘要卡与弹窗标题（原 `"宝宝档案"`） | 档案名称（如 `"宝宝档案"`、`"厨房偏好"`） |
| `profile_schema.stale_days` | `int` | `kb_agent/storage.py`（原固定 30 天过期检测） | 超过指定天数未更新时标记 `is_stale=true` 提醒复核；填 `0` 表示永不过期 |
| `profile_schema.fields[]` | `list` | `chat.html` 动态表单 + `kb_agent/prompts.py`（Node 2 & Node 6） | 仅定义空白表单 Schema（实际数据按 `user_id` 存 SQLite `user_profiles.data_json`）；每项含 `key`、`label`、`type`（`text` / `select` / `date` / `textarea`）、`placeholder` / `options[]` |
| `prompts.role_instruction` | `string` | `kb_agent/prompts.py` → **7 节点图 Node 6 `answer_gen`** | 替换 System Prompt 首句专家角色定位；底层循证规则（必须查库、引用角标 `[1]`、低置信拒答）由底座自动拼接 |
| `prompts.style_instruction` | `string` | `kb_agent/prompts.py` → **7 节点图 Node 6 `answer_gen`** | 控制回答语气与排版风格（如“温和同理”或“专业简洁”） |
| `prompts.rewrite_domain_hint` | `string` | `kb_agent/prompts.py` → **7 节点图 Node 2 `query_rewrite`** | 指导多轮指代消解时向本领域专业术语靠拢 |
| `intent.chitchat_patterns[]` | `list[str]` | `kb_agent/guards.py` `classify_intent()` → **Node 1 `intent_router`** | 命中寒暄正则直接判为 `chitchat` 跳过检索快速回复；未命中且非高危时走 `domain_rag` |
| `guardrails.red_flag_rules[]` | `list` | `kb_agent/guards.py`（原 `_RED_FLAG_RULES`）→ **Node 1 + Node 7 `safety_guard`** | 高危红旗纯文本正则（每项含 `label`、`pattern`、`alert_title`、`alert_message`、可选 `must_contain_pattern`）；低风险领域填 `[]` 关闭 |
| `guardrails.output_warning_rules[]` | `list` | `kb_agent/guards.py`（原 `_DOSAGE_ASSERTION_PATTERN`）→ **Node 7 `safety_guard`** | 扫描模型生成正文的高敏正则；命中推送琥珀色 `warning` 提醒卡（含 `pattern`、`alert_title`、`alert_message`） |
| `chat_ui.welcome_title` / `welcome_subtitle` / `input_placeholder` / `preset_cards[]` | `string` / `list` | `chat.html` 欢迎空态页与底部输入框 | 动态渲染欢迎标题、副标题、输入框提示及最多 4 张快捷提问卡（每项 `{title, prompt}`） |

- **`profile_schema` 前端多字段自适应与后端 Token 保护**：
  1. **弹窗自适应**：编辑弹窗按 `fields` 动态渲染，`text`/`select`/`date` 桌面端 2 列网格并排、`textarea` 跨 2 列独占整行；弹窗整体 `max-h-[85vh]`、头尾固定、中间表单区独立滚动，多字段不溢出不遮挡保存按钮。
  2. **侧栏摘要自适应**：侧栏档案卡仅展示前 2~3 个非空已填字段（超出折叠显示 `+N 项`），避免撑爆侧栏。
  3. **Prompt Token 保护**：`prompts.py` 拼装档案时自动跳过空字段，且对整段档案文本设置安全长度上限（默认 600 字符），防止挤占本地 `Qwen3-8B` 8192 上下文窗口。

### 3.5 跨行业零代码适配验证（同一套代码底座）

| 行业实例 | `kb_server.yaml`（分类与入库） | `kb_agent.yaml`（档案模板与护栏） | `config/jieba_dict.txt` |
| :--- | :--- | :--- | :--- |
| **育儿实例（兼容现网）** | `qdrant.alias: parenting_kb`；6 类育儿分类；`custom_taggers`: `age_stage` | 档案 `enabled: true`、`stale_days: 30`；6 类儿科红旗 + 用药剂量提醒 | 儿科专业词典 |
| **医生临床实例** | 分类：内科/外科/药理/检验；`custom_taggers` 可选或留空 | 档案 `enabled: false`；危重指征红旗 + 处方药/诊断免责提醒 | 临床医学/药品通用名词典 |
| **厨师菜谱实例** | 分类：热菜/凉菜/汤羹/烘焙/酱料；`custom_taggers` 留空 | 档案 `enabled: true`（忌口/辣度/厨具）；护栏留空 `[]` | 食材/调料/烹饪技法词典 |
| **律师法规实例** | 分类：民商/劳动/刑法/知识产权；`custom_taggers` 留空 | 档案 `enabled: false`；仅配 `output_warning_rules` 法律免责提醒 | 法律术语与案由词典 |

---

## 4. 核心运行机制设计

### 4.1 Qdrant 字段分层

Qdrant Payload 为 Schemaless JSON，分为两层：

| 层级 | 字段清单 | 归属方 | 说明 |
| :--- | :--- | :--- | :--- |
| **系统固定底座字段** | `text`、`parent_text`、`source`、`page`、`chapter`、`chunk_id`、`parent_id`、`category`、`doc_hash` | 框架固定 | 所有领域 100% 通用，零自定义字段时即可开箱完成 Dense + BM25 + Rerank 检索 |
| **自由扩展业务字段** | 任意领域自定义键值对（如 `age_stage`、`effective_date`、`cook_time_min`） | 领域写入侧自主决定 | 无需在 YAML 维护查询映射表；写入并建索引后，`kb-server` 通过 Qdrant 原生 `payload_schema` 自动感知 |

### 4.2 自定义字段写入机制（一期关键字匹配 + 二期 SPI 插件预留）

普通场景（只用固定底座字段 + `category`）不需要任何配置；当领域需要往 Qdrant 写入自定义业务字段时，分阶段支持：

1. **一期实现：配置化正则关键字匹配（`kb_server.yaml` → `taxonomy.custom_taggers[]`）**
   - 沿用现网 `kb_ingest/chunker.py` 已验证的逻辑：对每个父切片全文（`[书名 - 章节路径] 父切片正文`）执行 `patterns` 正则匹配，命中的所有标签写入数组字段（如 `age_stage: ["0-3月"]`），未命中则写入 `[default_value]`，并自动在 Qdrant 创建 `KEYWORD` 索引。
   - **严格边界**：`custom_taggers` **仅在 `kb_ingest` 入库阶段消费**，不与 `kb_agent.yaml` 的 `profile_schema` 耦合；查询侧依然以 Qdrant 原生 `payload_schema` 为唯一事实来源。
2. **外部程序直写兼容（天然支持）**
   - 若外部刷数程序直接往 Qdrant 写入任意自定义字段并建好索引，无需在 `custom_taggers` 中登记，服务端通过 Qdrant `payload_schema` 自动感知。
3. **二期预留：SPI 插件化扩展（`plugins/kb_ingest/extractors/` 目录自动扫描）**
   - 可执行扩展插件统一置于根目录 **`plugins/<宿主模块>/<扩展点>/`**（如 `plugins/kb_ingest/extractors/*.py`，未来可扩展 `plugins/kb_ingest/parsers/`、`plugins/kb_agent/guards/`），与纯静态配置目录 `config/` 彻底隔离。
   - 底座在 `src/kb_common/interfaces.py` 中用 `abc.ABC` 定义抽象接口 `BaseMetadataExtractor`；用户将继承并实现该接口的 `.py` 文件放入 `plugins/kb_ingest/extractors/` 后，`kb_ingest` 启动时通过 `importlib` + `inspect` 自动扫描实例化并依次执行（一期保留契约定义，暂不强制实现）：

```python
# src/kb_common/interfaces.py — 底座抽象接口（SPI 契约）
from abc import ABC, abstractmethod
from typing import Any

class BaseMetadataExtractor(ABC):
    """自定义元数据提取插件抽象基类（用户实现类放至 plugins/kb_ingest/extractors/*.py，系统自动扫描加载）"""

    @abstractmethod
    def extract(self, chunk_ctx: dict[str, Any]) -> dict[str, Any]:
        """
        入参 chunk_ctx（底座只读传入，包含当前切片完整上下文）：
        {
            "text": str,                # 当前切片正文
            "parent_text": str,         # 所属父切片上下文（切片缺主语时可向上追溯）
            "chapter": str,             # 当前章节标题（如 "第3章 0-3个月新生儿护理"）
            "source": str,              # 文档来源名/书名（如 "崔玉涛育儿百科.pdf"）
            "page": int | None,         # 页码（EPUB/MD 等无页码格式为 None）
            "chunk_index": int,         # 当前切片在文档内的序号（从 0 开始）
            "doc_meta": dict[str, Any]  # 上传或 CLI 传入的文档级显式元数据
        }

        返回值 dict[str, Any]（需要写入 Qdrant Payload 的自定义业务字段）：
        - Key 规则：任意非系统保留字段名（不可覆盖 text/parent_text/source/page/chapter/chunk_id/parent_id/doc_hash）；
                    返回 "category" 时可覆盖默认关键词分类；值为 None 的键自动忽略。
        - Value 类型与自动建索引规则（底座按 Python 类型自动在 Qdrant 建对应索引）：
            * str / list[str] -> Qdrant KEYWORD 索引
            * bool            -> Qdrant BOOL 索引
            * int             -> Qdrant INTEGER 索引
            * float           -> Qdrant FLOAT 索引
        - 容错规则：单切片插件抛出异常时，底座捕获并记录告警、跳过本切片自定义字段，绝不中断整本书入库。
        """
        ...
```

### 4.3 Qdrant 原生 Schema 发现与检索透传闭环

```mermaid
flowchart LR
    subgraph W["1. 数据写入侧 (领域自治)"]
        ING["内置 kb_ingest<br/>一期: kb_server.yaml custom_taggers<br/>二期预留: plugins/kb_ingest/extractors/"]
        EXT["外部刷数程序 (自由写自定义字段)"]
    end

    subgraph S["2. 服务端 (kb-server + Qdrant SSOT)"]
        QDR["Qdrant Collection<br/>Payload + 原生 payload_schema (唯一事实来源)"]
        API["kb-server<br/>1. get_kb_schema() 实时读取 payload_schema + 返回工具名<br/>2. search_kb(query, category, source, filters)<br/>3. 按真实索引字段做白名单容错校验"]
    end

    subgraph C["3. 智能体调用侧"]
        AGT["内部 kb-agent<br/>读取 kb_agent.yaml + SQLite user_profiles<br/>query_rewrite 结合档案与实时 Schema 传参"]
        MCP["外部 MCP 客户端<br/>调用 get_kb_schema() 后按需传 filters"]
    end

    ING -->|"写入 Payload 并自动建索引"| QDR
    EXT -->|"按外部逻辑写入并建索引"| QDR
    QDR -->|"实时自省 payload_schema"| API
    AGT -->|"透传 filters 或融入 query 语义检索"| API
    MCP -->|"按真实字段传 filters 调用 search_kb"| API
    API -->|"白名单校验后翻译为 Qdrant Filter"| QDR
```

- **唯一事实来源（零配置漂移）**：`kb-server` 新增只读 MCP 工具 **`get_kb_schema()`**（及 HTTP `GET /api/v1/domain/schema`），实时调用 Qdrant `get_collection().payload_schema` 返回当前活跃集合真实存在的可过滤字段名、索引类型、合法 `categories` 以及 `mcp.search_tool_name`。
- **通用 `filters` 透传、默认值兜底与白名单容错**：检索工具接收可选参数 `filters: dict | None`（例如 `{"age_stage": "6-12月"}`）。`kb-server` 对照 Qdrant 真实 `payload_schema` 校验：合法索引字段翻译为 Qdrant Filter 执行（若该字段在 `kb_server.yaml` 的 `custom_taggers` 中配置了 `default_value` 如 `"通用"` 且传入单值，自动扩展为 `IN [值, default_value]` 防漏召回）；不存在的字段名自动忽略并记录告警，退化为全库混合检索 + Rerank，**绝不报错、绝不因幻觉字段导致 0 召回**。
- **检索结果通用回传（去除 `| 月龄:` 硬编码）**：代码内部 `SearchHit` 模型将原 `age_stage` 属性升级为通用 `extra_fields: dict`（自动收集除系统固定底座字段之外的所有自定义 Payload 字段）；MCP 格式化输出与 `kb_agent` 引用解析统一改为通用 `| 标签: ...`（无自定义字段时省略），`/chat` 引用抽屉按通用徽章展示。
- **`kb-agent` 运行期动态桥接**：`kb_agent.yaml` 与 Qdrant 字段在配置层 **100% 零耦合**。运行期 `kb-agent` 从 `kb-server` 拉取实时 Schema 与工具名，`query_rewrite` 结合「本轮提问 + 用户档案 + 实时 `payload_schema`」：有匹配索引字段则提炼入 `filters`，无匹配字段则直接融入 `rewritten_query` 走混合检索 + Rerank 精排。

### 4.4 安全护栏（`guardrails`）运行时执行机制

`guardrails` 挂载在 7 节点状态机的 **Node 1 `intent_router`** 与 **Node 7 `safety_guard`**，所有正则在 `kb-agent` 启动加载 `config/kb_agent.yaml` 时一次性预编译校验（语法错误启动即报错，单次匹配 < 1ms）：

```mermaid
flowchart LR
    Q["用户提问 query"] --> N1["Node 1 intent_router<br/>遍历 red_flag_rules.pattern"]
    N1 -->|"命中 ≥1 条"| HR["标记 high_risk<br/>收集命中规则列表"]
    N1 -->|"未命中 / 配置为空"| RAG["正常检索与生成"]
    HR --> N6["Node 6 answer_gen<br/>Prompt 注入高危提醒<br/>仍正常查库生成回答"]
    RAG --> N7["Node 7 safety_guard"]
    N6 --> N7
    N7 --> A1["1. 处理命中的 red_flag_rules:<br/>- 签发红色 critical 警示卡 (同标题自动合并)<br/>- 若配置 must_contain_pattern 且正文漏提,<br/>  文末自动追加兜底横幅"]
    N7 --> A2["2. 扫描回答正文 output_warning_rules:<br/>- 命中则签发琥珀色 warning 提醒卡<br/>- 不修改模型正文"]
    A1 --> UI["/chat 前端渲染警示卡"]
    A2 --> UI
```

- **输入预检（`red_flag_rules`）**：使用 `re.search` 扫描用户原始提问，支持同时命中多条；命中后不阻断查库，而是升级为 `high_risk` 分支并在生成后签发红色 `critical` 警示卡（相同 `alert_title` 自动去重合并）；若配置了 `must_contain_pattern` 且回答正文漏提关键指引，文末强制追加兜底提示。
- **输出后检（`output_warning_rules`）**：模型生成完正文后，按正则扫描回答内容；命中则在回答下方附加琥珀色 `warning` 提醒卡（不篡改正文）。
- **行业按需配置指南**：高风险领域（育儿/临床）两者皆配；中风险领域（法律/运维）仅配 `output_warning_rules`；低风险领域（菜谱/笔记）两项均留空 `[]`，护栏静默跳过。

---

## 5. 通用知识库系统总体架构（基于当前 5 容器演进）

### 5.1 架构复用与改造边界

```mermaid
flowchart TD
    SYS["config/system.yaml (4行公共名片)"]
    CFGS["config/kb_server.yaml + jieba_dict.txt"]
    CFGA["config/kb_agent.yaml"]

    SYS -->|"只读挂载"| SRV["kb-server (:8088)<br/>检索中枢 + FastMCP + IAM(auth.db) + /admin"]
    CFGS -->|"仅 kb-server & kb_ingest 读取"| SRV
    CFGS -->|"仅 kb-server & kb_ingest 读取"| ING["kb_ingest (离线入库引擎)<br/>动态分类 + 关键字自定义打标 + 领域词典"]

    SYS -->|"只读挂载"| AGT["kb-agent (:8090)<br/>7节点 LangGraph + 通用护栏 + /chat + agent_chat.db"]
    CFGA -->|"仅 kb-agent 读取"| AGT

    AGT -->|"单向: MCP search / get_kb_schema + IAM 鉴权"| SRV
    SRV -->|"Dense + Rerank"| INF["infinity-models (:7997)"]
    AGT -->|"OpenAI 推理流"| LLM["llm-server llama.cpp (:8081)"]
    SRV -->|"RRF 混合召回 + payload_schema 自省"| QDR["Qdrant (:6333)"]
    ING -->|"蓝绿写入切别名"| QDR
```

- **100% 复用不动的核心底座**：
  - 5 容器 Docker Compose 编排与 16 GB 显存模型栈（`Qdrant`、`Infinity`、`llama.cpp` `Qwen3-8B-Q4_K_M`、`kb-server`、`kb-agent`）；
  - 双 SQLite 按域分治（`data/server/auth.db` 归 `kb-server`、`data/agent/agent_chat.db` 归 `kb-agent`）与纯单向依赖；
  - 7 节点 LangGraph 状态机拓扑、CRAG 熔断、Token 预算裁剪、SSE 协议、浅色 `/chat` 与暗色 `/admin` 视觉框架、跨平台一键部署脚本。
- **需要抽象升级的 5 个代码层**：
  1. **`kb_common/app_config.py`（新增）**：定义 3 个强类型 Pydantic 配置模型与加载器（`SystemConfig`、`ServerConfig`、`AgentConfig`），分别读取 `config/system.yaml`、`config/kb_server.yaml`、`config/kb_agent.yaml`（任一文件缺失均优雅回退内置通用默认值，确保零配置可启动）；并在 `kb_common/config.py` 中预留可选 `.env` 项 `QDRANT_API_KEY`。
  2. **`src/kb_server/auth/`（`kb-server` 内的独立认证子模块）**：将原 `kb_server/auth.py` 及散落在 `kb_server/main.py` 中的登录/改密/用户管理路由统一收口为独立子包 `src/kb_server/auth/`（包含仓储、密码哈希、FastAPI 认证 Router 与鉴权依赖 `require_admin` / `require_user`，**严禁反向引用 `kb_server` 任何检索/Qdrant 代码**）；当前明确归属 `kb-server` 进程挂载运行（保持 5 容器极简部署），未来若需拆分为第 6 个独立认证容器只需将整个 `auth/` 子目录拎出即可零重写独立部署。
  3. **`kb_ingest/chunker.py` & `kb_server/{retrieval,mcp_app,main}.py`**：
     - 分类打标与 `custom_taggers` 正则打标从 `ServerConfig` 动态读取，并自动在 Qdrant 创建对应 `KEYWORD` 索引；
     - `retrieval.py` 支持通用 `filters: dict` 白名单过滤与 `get_collection().payload_schema` 实时自省；
     - `mcp_app.py` 暴露动态命名的检索工具、`get_kb_schema`、`list_kb_sources`；`main.py` 挂载 `kb_server.auth` 路由并暴露 `GET /api/v1/domain/schema` 与 `/admin` 所需的 `GET /api/v1/admin/ui-config`。
  4. **`kb_agent/{prompts,guards,graph,storage,main}.py`**：
     - `storage.py` 新增通用 `user_profiles(user_id, data_json, updated_at)` 表（兼容自动读取旧 `baby_profiles` 平滑迁移）；
     - `prompts.py` 与 `guards.py` 从 `AgentConfig` 驱动模板、意图分流与安全护栏（含启动正则预编译校验与 600 字档案 Token 保护）；
     - `main.py` 暴露 `GET /api/v1/chat/ui-config` 供 `/chat` 动态渲染。
  5. **`chat.html` & `admin.html`**：各自从对应 `ui-config` 接口动态加载标题、副标题、欢迎页预设卡、自适应个人档案弹窗（支持 `text`/`select`/`date`/`textarea`、2 列网格 + 限高内滚 + 侧栏摘要折叠）、分类筛选、`/admin` Playground 可选自定义过滤键值输入（字段名实时读取 Qdrant `payload_schema`）与页脚免责声明，彻底去除页面内任何硬编码行业名词。

### 5.2 存量育儿实例平滑兼容策略
- 本机现有育儿数据（`parenting_kb_v1` 向量库、`auth.db`、`agent_chat.db`）**零损失平滑过渡**：
  - 本机 `config/` 下放置育儿版 `system.yaml`、`kb_server.yaml`（`qdrant.alias: parenting_kb`、`qdrant.initial_collection: parenting_kb_v1`、`mcp.server_name: parenting-kb`、`taxonomy.custom_taggers` 配 `age_stage` 5 条正则）、`kb_agent.yaml` 及 `jieba_dict.txt`；
  - 既有 Qdrant Payload 中的 `age_stage`、`category` 字段与新架构 100% 兼容（`kb-server` 通过 Qdrant `payload_schema` 自动发现 `age_stage`），**无需重刷向量库**；
  - `agent_chat.db` 启动时若检测到旧 `baby_profiles` 表有数据且 `user_profiles` 为空，自动迁移为 JSON 格式写入 `user_profiles`。

---

## 6. 分阶段实施规划（待评审确认后执行）

| 阶段 | 核心任务 | 验收标准 |
| :--- | :--- | :--- |
| **Stage 1：按组件配置契约与公共层** | 新增 `kb_common/app_config.py`（`SystemConfig` / `ServerConfig` / `AgentConfig`）、`config/*.example.yaml`、本机育儿 `config/*.yaml`、`QDRANT_API_KEY` 可选支持；`docker-compose.yml` 挂载 `./config:/app/config:ro` | 三套配置加载、缺失回退与非法正则启动校验单测通过 |
| **Stage 2：认证子模块收口 + 入库与检索解耦** | 在 `kb_server` 内整理独立认证子包 `src/kb_server/auth/`（零反向依赖检索代码）；改造 `sparse.py`、`chunker.py`（支持 `custom_taggers` 正则打标）、`qdrant_admin.py`、`retrieval.py`（通用 `filters` + `payload_schema` 自省）、`mcp_app.py`（动态工具名 + `get_kb_schema`） | `pytest tests -q` 全绿，育儿存量向量库与 `auth.db` 零重刷直接命中 |
| **Stage 3：Agent 与双端 UI 配置化** | 改造 `prompts.py`、`guards.py`、`graph.py`、`storage.py`（`user_profiles` 平滑迁移）、`chat.html`（含多字段自适应弹窗）、`admin.html` | 切换 `config/*.yaml` 为“菜谱/通用”配置后，双端 UI、档案表单、护栏与回答风格全部自动切换，无头 Edge 零 JS 异常 |
| **Stage 4：文档与部署脚本收口** | 更新通用化说明、附带 1 套非育儿参考配置示例（如 `docs/feat-general-kb-v2/example_cooking/`），全量回归验收 | 单元测试 + 双端真实浏览器 E2E 全绿 |
