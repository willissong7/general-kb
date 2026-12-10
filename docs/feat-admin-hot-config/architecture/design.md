# 详细架构设计：可视化热配置、`/admin` 浅色重构与双源并行检索

> **版本里程碑**：`feat-admin-hot-config`（v2.1）  
> **文档状态**：设计评审中（确认后按 [tasks.md](./tasks.md) 分阶段实施）  
> **关联文档**：[需求规格说明书 (`requirements.md`)](../product/requirements.md) · [任务拆分清单 (`tasks.md`)](./tasks.md)

---

## 一、总体架构变更概览

本次 v2.1 演进在严格保全 **4 容器极简拓扑**（`qdrant` + `infinity-models` + `kb-server` + `kb-agent`，配合独立外部公用 `local-llm-service`）的前提下，围绕三条主线展开：
1. **配置体系精简与双端热同步**：5 文件精简为 1 份极简 `.env` + `kb-server` 独立配置库 `app_config.db` + `kb-agent` 推拉双保险热同步。
2. **`/admin` 浅色系现代控制台重构**：全量迁移为浅色视觉 Token，新增 7 分组可视化「⚙️ 系统配置」页。
3. **本地 + 外部权威网站双源并行检索（Parallel Sub-Agent）**：在 `kb-agent` LangGraph 中引入可插拔双源并行子检索分支，支持权威站点白名单、超时熔断与双源出处溯源。

---

## 二、现有配置文件精简与三层生效边界

### 2.1 存量 5 文件精简对照

| 现有文件 | 改造后定位 | 是否必填 | 精简与兼容策略 |
| :--- | :--- | :---: | :--- |
| **`.env`** | **唯一必填部署配置** | **是** | 仅保留容器启动期基础设施连接（Qdrant / Infinity / 公用 LLM 默认地址 / Embedding & Rerank 模型 / DB 路径），去掉与 YAML 重复项 |
| **`config/system.yaml`** | 可选初始种子（Seed） | 否 | 仅在配置库为空（首次启动）时读取导入一次；新部署可不建 |
| **`config/kb_server.yaml`** | 可选初始种子（Seed） | 否 | 剥离基础设施连接段；业务段（`taxonomy`/`admin_ui`/检索参数）入库可视化维护 |
| **`config/kb_agent.yaml`** | 可选初始种子（Seed） | 否 | `prompts`/`profile_schema`/`intent`/`guardrails`/`chat_ui`/LLM 与联网策略全部入库 |
| **`config/jieba_dict.txt`** | 可选初始种子 + 在线维护 | 否 | 首次启动自动导入配置库，后续在 `/admin` 在线编辑并热重载 `jieba` |

### 2.2 精简后的 `.env.example`

```dotenv
# === 1. 向量与推理基础设施（静态，修改需重启容器）===
QDRANT_URL=http://qdrant:6333
# QDRANT_API_KEY=
QDRANT_ALIAS=kb_active
QDRANT_INITIAL_COLLECTION=kb_active_v1

INFINITY_URL=http://infinity-models:7997
EMBEDDING_MODEL=Qwen/Qwen3-Embedding-0.6B
EMBEDDING_DIM=1024
RERANKER_MODEL=BAAI/bge-reranker-v2-m3
HF_ENDPOINT=https://hf-mirror.com

# === 2. 公用 LLM 默认接入地址（亦可在 /admin 热切换）===
LLM_BASE_URL=http://host.docker.internal:8081/v1
LLM_MODEL_NAME=Qwen3-8B-Q4_K_M

# === 3. 容器内部数据路径（默认无需修改）===
MCP_SERVER_URL=http://kb-server:8000/mcp/sse
AUTH_DB_PATH=/app/data/server/auth.db
CONFIG_DB_PATH=/app/data/server/app_config.db
AGENT_DB_PATH=/app/data/agent_chat.db
```

### 2.3 配置三层生效边界矩阵

| 生效层级 | 包含配置项 | 存储位置 | 生效方式 |
| :--- | :--- | :--- | :--- |
| **A. 实时热生效**<br>*(占 90% 高频变更)* | 品牌文案（`system`/`admin_ui`/`chat_ui`）、**系统提示词**（`prompts`）、**公用 LLM 地址/模型**、**网络数据源与权威站点白名单**（`web_search`）、检索参数（`default_top_k`/`low_confidence_threshold`/`prefetch_limit`）、意图与安全护栏（`intent`/`guardrails`）、档案表单（`profile_schema`）、`jieba` 补充词典 | `app_config.db` | 保存后 **`kb-server` 立即生效**、**`kb-agent` 秒级热同步**（免重启） |
| **B. 新入库生效** | 文档分类规则（`taxonomy.categories`/`default_category`）、自定义打标器（`custom_taggers`）、父子分块尺寸（`parent/child chunk size`） | `app_config.db` | 新上传文档立即生效；保存时 UI 提示“历史文档如需生效请执行全量重刷” |
| **C. 静态基础设施** | `QDRANT_*`、`INFINITY_URL`、`EMBEDDING_*`、`RERANKER_MODEL`、端口与卷映射 | `.env` | `/admin` 只读展示，标注“修改需改 `.env` 并重启容器” |

---

## 三、热配置存储与双端同步机制

### 3.1 独立配置库 Schema（`data/server/app_config.db`）
与 `auth.db` 物理分离，保持 IAM 认证子包纯净：

```sql
CREATE TABLE IF NOT EXISTS app_config_state (
    id              INTEGER PRIMARY KEY CHECK (id = 1),
    version         INTEGER NOT NULL DEFAULT 1,
    config_json     TEXT    NOT NULL,
    jieba_dict_text TEXT    NOT NULL DEFAULT '',
    updated_by      TEXT    NOT NULL DEFAULT 'system_seed',
    updated_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS app_config_history (
    version         INTEGER PRIMARY KEY,
    config_json     TEXT    NOT NULL,
    jieba_dict_text TEXT    NOT NULL DEFAULT '',
    change_summary  TEXT    NOT NULL DEFAULT '',
    updated_by      TEXT    NOT NULL DEFAULT 'admin',
    created_at      TEXT    NOT NULL
);
```

### 3.2 统一配置模型（`UnifiedDynamicConfig`）

```python
class RetrievalParamsConfig(BaseModel):
    default_top_k: int = Field(default=5, ge=1, le=20)
    low_confidence_threshold: float = Field(default=0.25, ge=0.0, le=1.0)
    prefetch_limit: int = Field(default=30, ge=5, le=100)
    parent_chunk_size: int = Field(default=1000, ge=200, le=4000)
    child_chunk_size: int = Field(default=280, ge=80, le=1000)
    child_chunk_overlap: int = Field(default=50, ge=0, le=300)

class LlmRuntimeConfig(BaseModel):
    base_url: str = Field(default="http://host.docker.internal:8081/v1", min_length=1)
    model_name: str = Field(default="Qwen3-8B-Q4_K_M", min_length=1)
    request_timeout: float = Field(default=120.0, ge=10.0, le=600.0)

class WebSearchConfig(BaseModel):
    enabled: bool = False
    trigger_mode: Literal["parallel", "fallback", "manual"] = "parallel"
    provider: Literal["duckduckgo", "tavily", "serper", "bocha", "searxng"] = "duckduckgo"
    api_key: str = ""                 # 响应给前端时自动掩码，提交空/掩码值时保留原密文
    endpoint_url: str = ""            # 仅 searxng 或自定义代理时使用（如 http://host.docker.internal:8082）
    allowed_domains: list[str] = Field(default_factory=list)
    domain_mode: Literal["strict", "prefer"] = "strict"   # strict=仅白名单站点, prefer=白名单优先
    max_results: int = Field(default=4, ge=1, le=10)
    timeout_seconds: float = Field(default=8.0, ge=2.0, le=30.0)
    fetch_page_snippet: bool = True   # 是否对 Top-K 白名单结果执行 1 跳网页正文抓取与清洗
    fetch_timeout_seconds: float = Field(default=4.0, ge=1.0, le=15.0)
    max_snippet_chars: int = Field(default=1500, ge=300, le=4000)

class UnifiedDynamicConfig(BaseModel):
    system: SystemConfig = Field(default_factory=SystemConfig)
    admin_ui: AdminUiConfig = Field(default_factory=AdminUiConfig)
    taxonomy: TaxonomyConfig = Field(default_factory=TaxonomyConfig)
    retrieval: RetrievalParamsConfig = Field(default_factory=RetrievalParamsConfig)
    llm: LlmRuntimeConfig = Field(default_factory=LlmRuntimeConfig)
    web_search: WebSearchConfig = Field(default_factory=WebSearchConfig)
    profile_schema: ProfileSchemaConfig = Field(default_factory=ProfileSchemaConfig)
    prompts: AgentPromptsConfig = Field(default_factory=AgentPromptsConfig)
    intent: IntentConfig = Field(default_factory=IntentConfig)
    guardrails: GuardrailsConfig = Field(default_factory=GuardrailsConfig)
    chat_ui: ChatUiConfig = Field(default_factory=ChatUiConfig)
```

### 3.3 双端热同步时序

```mermaid
sequenceDiagram
    participant Admin as "管理员 (/admin)"
    participant Server as "kb-server (配置 SSOT)"
    participant DB as "app_config.db"
    participant Agent as "kb-agent (RemoteConfigCache)"
    participant Chat as "终端用户 (/chat)"

    Admin->>Server: "PUT /api/admin/config (新配置 JSON)"
    Server->>Server: "Pydantic 全量校验 + 正则编译预检 + API Key 密文保留合并"
    alt "校验失败"
        Server-->>Admin: "422 返回精确出错字段与错误信息"
    else "校验通过"
        Server->>DB: "事务写入 app_config_state (version+1) + app_config_history"
        Server->>Server: "原子刷新 ConfigRuntime + 更新 retriever/ingest_engine + 热重载 jieba"
        Server--)Agent: "异步通知 POST /internal/reload-config"
        Server-->>Admin: "200 OK (返回新 version 与 requires_reindex 提示)"
    end
    Note over Agent: "即使推送失败，5s 轻量防抖轮询 GET /api/config/runtime?since_version=N 自动拉齐"
    Chat->>Agent: "发起提问 / 刷新页面"
    Agent-->>Chat: "按最新 Prompt / 护栏 / LLM / 联网策略 / UI 实时响应"
```

---

## 四、本地 + 外部权威网站双源并行检索架构（Parallel Sub-Agent）

### 4.1 LangGraph 双源并行检索拓扑

在现有 `kb-agent` 7 节点状态机基础上，将 `mcp_retrieve` 升级为 **双源并行调度节点（`parallel_retrieve`）**，通过 `asyncio.gather()` 并发运行两个独立子检索器（Sub-Agent），兼顾低延迟与单路熔断隔离：

```mermaid
flowchart TD
    Q["用户提问 + 会话历史 + 用户档案"] --> N1["Node 1: intent_router<br/>意图分诊与高危预检"]
    N1 -->|"寒暄"| N6["Node 6: generate_answer<br/>流式回复"]
    N1 -->|"专业检索"| N2["Node 2: query_rewrite<br/>多轮指代消解生成独立检索词"]

    N2 --> D{"联网检索判定<br/>(enabled & trigger_mode & 用户开关)"}
    D -->|"仅本地 / fallback 首次"| L1["Local Sub-Agent<br/>kb-server MCP 混合检索 + Rerank"]
    D -->|"parallel 并行双源"| SPLIT["asyncio.gather 并发派发"]

    SPLIT --> SA["Local Sub-Agent<br/>本地知识库检索 (MCP + Rerank)"]
    SPLIT --> SB["Web Sub-Agent<br/>权威专业网站检索 (白名单 + 8s 熔断)"]

    SA --> MERGE["Node 4: evidence_fusion & crag_eval<br/>双源去重融合 + 置信度评估"]
    SB -->|"成功 / 超时静默降级"| MERGE
    L1 --> FB{"fallback 模式且<br/>本地低置信?"}
    FB -->|"是"| SB2["Web Sub-Agent 兜底检索"]
    SB2 --> MERGE
    FB -->|"否"| MERGE

    MERGE --> N5["Node 5: context_trimmer<br/>Token 预算分配 (本地优先 + 网络补充)"]
    N5 --> N6["Node 6: generate_answer<br/>汇总输出 + 双源角标 [L1]/[W1]"]
    N6 --> N7["Node 7: safety_guard<br/>红线校验 + 底部双源出处卡片"]
```

### 4.2 Web Sub-Agent 与 Search + Fetch 两段式流水线设计（`src/kb_common/web_search.py`）

```mermaid
flowchart LR
    Q["独立检索词"] --> S["Step 1: Search<br/>SearXNG JSON / 云搜索 API"]
    S --> F["白名单域名二次校验<br/>+ SSRF 公网 URL 过滤"]
    F --> C{"开启抓取网页正文?<br/>fetch_page_snippet"}
    C -->|"否"| OUT["返回短摘要 [W1]/[W2]"]
    C -->|"是"| G["Step 2: 并发 1 跳 Fetch<br/>asyncio.gather (4s 超时 · ≤2MB)"]
    G --> E["HTML 正文清洗抽取<br/>剥离脚本/导航/广告 -> 截断 1500 字"]
    E -->|"正文有效 (≥120字)"| OUT2["返回清洗正文 (fetched_full_text=true)"]
    E -->|"超时 / 403 / JS 空壳"| FB["静默回退原始短摘要 (fetched_full_text=false)"]
    FB --> OUT2
```

1. **独立公用 SearXNG 服务部署（`E:\Gitee\local-searxng-service\`）**：
   - 目录结构与 `local-llm-service/` 保持一致：`docker-compose.yml`（镜像 `searxng/searxng:latest`，容器名 `local_searxng_server`，端口 `8082:8080`）、`searxng/settings.yml`（启用 `formats: [html, json]`、关闭 `limiter` 内网限流、按需启用 `bing` / `baidu` / `wikipedia` / `pubmed` / `github` 等引擎）、`README.md`。
   - `general-kb` 容器内已配置 `extra_hosts: host.docker.internal:host-gateway`，直接在 `/admin` 填 `http://host.docker.internal:8082` 即可免 Key 调用。
2. **统一证据数据结构（`WebEvidenceItem`）**：
   ```python
   class WebEvidenceItem(BaseModel):
       source_type: Literal["web"] = "web"
       citation_id: str          # 如 "W1", "W2"
       title: str                # 网页标题
       url: str                  # 原始权威页面链接
       domain: str               # 站点域名（如 "who.int" / "dxy.cn"）
       snippet: str              # 清洗后的核心正文或短摘要片段
       fetched_full_text: bool = False  # 标识是否成功抓回 1 跳网页正文
       published_date: str = ""  # 可选发布时间
   ```
3. **1 跳正文抓取器安全与清洗设计（`_fetch_and_extract_page`）**：
   - **严禁递归二级外链**：仅抓取搜索引擎直接返回的 Top-K URL（最多 1 跳），杜绝延迟不可控与无关内容污染；
   - **流式读取 + 2MB 上限**：使用 `client.stream("GET", url)` 检查 `Content-Type` 必须为 `text/html` 或 `text/plain`，累计读取超过 `2 MB` 立即中止；
   - **重定向 SSRF 防护**：每次重定向后复检最终 `resp.url` 必须通过 `is_safe_public_url()`，防止公网 302 跳转到 `127.0.0.1` 或内网 IP；
   - **启发式正文提取**：先移除 `<script>`、`<style>`、`<noscript>`、`<nav>`、`<header>`、`<footer>`、`<aside>`、`<form>`、`<iframe>`，优先定位 `<article>` / `<main>` / `[role="main"]` 容器，按段落 `<p>` / `<li>` / `<h2>-<h4>` 提取并规范化空白；若提取结果 `< 120` 字（典型 JS 渲染空壳页或反爬拦截页），自动回退保留搜索引擎短摘要。
4. **可插拔搜索引擎适配器**：
   - `SearXNGProvider`（免 Key · 本地自建元搜索，强烈推荐搭配 1 跳正文抓取）；
   - `DuckDuckGoProvider`（免 Key · 公网免费入口）；
   - `BochaProvider`（国内云 API · 中文优选）；
   - `TavilyProvider` / `SerperProvider`（海外云 API）。

### 4.3 双源 Prompt 融合与出处规范
- **编号隔离**：本地知识库片段编号为 `[L1]`、`[L2]`…；网络权威片段编号为 `[W1]`、`[W2]`…（若仅本地无网络证据，向下兼容显示 `[1]`、`[2]`）。
- **System Prompt 双源指令增强**：
  1. 明确要求同时参考【本地知识库证据】与【权威网络补充证据】，并在句末使用对应角标（如 `[L1]`、`[W1]`）；
  2. **冲突仲裁规则**：若网络信息与本地知识库存在冲突，必须以本地权威资料为准，并客观注明两者差异；
  3. **低置信拒答条件更新**：仅当**本地证据与网络证据同时为空/低置信**时才触发拒答；若本地未命中但权威网站命中，需明确提示“本地知识库暂未收录，以下内容参考自外部权威网站 `[W1]`”。
- **SSE 事件与前端展示**：
  - `sources` 事件新增 `web_sources: [...]` 字段及 `web_search_meta: {enabled, status, count, latency_ms, note}`；
  - `/chat` 轨迹条实时呈现：`🔍 本地召回 5 条 · 🌐 权威网络召回 3 条 (1.2s)`；
  - 回答底部参考区拆分为两块清晰卡片：**`📚 本地知识库出处`**（书名/文件名 + 页码 + 原文展开）与 **`🌐 权威网络出处`**（域名标签 + 标题 + 摘要 + 新窗口打开链接）。

---

## 五、`/admin` 浅色系视觉重构设计规范

与 `/chat` 浅色系保持同一套设计语言，彻底替换现有暗黑配色变量：

| 视觉层级 | 浅色 Token（重构后） | 用途说明 |
| :--- | :--- | :--- |
| **全局画布背景** | `#f8fafc`（Slate 50） | 柔和护眼浅灰白底，避免纯白刺眼 |
| **顶栏 / 侧边导航** | `#ffffff` + `1px solid #e2e8f0` | 清爽白底顶栏，轻底边分割 |
| **内容卡片底板** | `#ffffff` + `1px solid #e2e8f0` + `box-shadow: 0 1px 3px rgba(15,23,42,0.06)` | 现代 SaaS 浅色卡片质感 |
| **次级内舱 / 输入框底** | `#f1f5f9`（悬停/只读） / `#ffffff`（编辑态，`border: #cbd5e1`） | 表单层级清晰，聚焦态 `border: #2563eb` + 轻蓝外环 |
| **主文字 / 次文字** | `#0f172a`（主标题与正文）/ `#475569`（副标）/ `#64748b`（提示） | 对比度 $\ge 7:1$，长文本阅读舒适 |
| **主强调色** | `#2563eb`（主按钮）/ `#eff6ff`（激活态浅蓝底） | 与 `/chat` 品牌调性一致 |
| **语义状态色** | 正常 `#059669`（底 `#ecfdf5`）· 警告 `#d97706`（底 `#fffbeb`）· 危险 `#dc2626`（底 `#fef2f2`） | 清晰区分健康状态、入库提示与删除操作 |
| **60s 遥测波形图** | 浅灰网格 `#e2e8f0`，高饱和实线（CPU `#2563eb` / 内存 `#059669` / 显存 `#7c3aed`）+ 12% 透明填充 | 浅底清晰锐利 |

---

## 六、后端接口全量清单（`kb-server` + `kb-agent`）

| 服务 | 方法与路径 | 权限 | 用途 |
| :---: | :--- | :---: | :--- |
| `kb-server` | `GET /api/config/runtime` | 只读 | 支持 `?since_version=N` 防抖拉取运行时配置（含脱敏/内网所需字段） |
| `kb-server` | `GET /api/admin/config` | `require_admin` | 读取全量可编辑配置（API Key 掩码）、版本号、只读 `.env` 摘要 |
| `kb-server` | `PUT /api/admin/config` | `require_admin` | 强校验 → 落库递增版本 → 热刷新 `kb-server` & `jieba` → 异步通知 `kb-agent` |
| `kb-server` | `POST /api/admin/config/test-llm` | `require_admin` | 探测指定公用 LLM `/v1/models` 连通性与模型列表 |
| `kb-server` | `POST /api/admin/config/test-web-search` | `require_admin` | 测试当前网络搜索配置与权威站点白名单，返回样例命中结果 |
| `kb-server` | `GET /api/admin/config/presets` | `require_admin` | 获取内置场景预设（`general` / `parenting` / `tech_docs`） |
| `kb-server` | `POST /api/admin/config/apply-preset` | `require_admin` | 套用预设（默认保留已配 LLM 与联网 API Key） |
| `kb-server` | `GET /api/admin/config/history` | `require_admin` | 查询最近 20 次历史版本摘要 |
| `kb-server` | `POST /api/admin/config/rollback/{version}` | `require_admin` | 一键回滚至指定历史版本并热生效 |
| `kb-server` | `GET /api/admin/config/export` | `require_admin` | 导出配置 JSON 包（默认不含明文 API Key） |
| `kb-server` | `POST /api/admin/config/import` | `require_admin` | 导入配置 JSON 包校验并热生效 |
| `kb-agent` | `POST /internal/reload-config` | 内网 | 供 `kb-server` 推送触发立即同步最新配置 |

---

## 七、安全与存量兼容清单

1. **老实例零损迁移**：升级首次启动若 `app_config.db` 为空，自动读取现有 `config/*.yaml`、`config/jieba_dict.txt` 与 `.env` 生成 `version=1`。
2. **密钥安全**：`web_search.api_key` 在 `GET /api/admin/config` 中返回掩码（如 `tvly-****89ab`），保存时若提交原掩码或占位符则自动保留数据库原值；导出 JSON 默认剥离密钥。
3. **静默降级保障**：外网断开、搜索引擎限流或超时，Web Sub-Agent 自动熔断降级，本地知识库检索与问答 100% 稳定运行。
4. **既有功能零破坏**：保留全部 MCP 工具协议、`auth.db` 独立鉴权、Qdrant 蓝绿别名切换、`/chat` 多轮会话与档案功能。
