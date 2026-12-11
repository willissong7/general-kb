# 通用本地知识库与智能体系统（v2.0）领域解耦与配置架构设计

> **分支版本**：`feat/general-kb-v2`（结合 `feat-admin-hot-config` 已演进至 Web 热配置中心与双源检索；热配置协议与 1 跳网页正文抓取详见 [feat-admin-hot-config/architecture/design.md](../../feat-admin-hot-config/architecture/design.md)）  
> **设计原则**：通用底座下沉、领域个性上移；**单实例专注单领域**（多领域通过部署多套独立实例实现，不在单实例内强耦合多领域路由）；**彻底去除静态 YAML 业务配置**，动态业务配置统一收口至 `/admin` 与 `app_config.db`（首次安装由 `scripts/init_db.py` 与容器启动自动执行 `sql/ddl/` + `sql/dml/` 幂等初始化），并以 **Qdrant 自身 `payload_schema` 为自定义字段唯一事实来源（SSOT）**。

---

## 1. 架构定位与核心边界

### 1.1 核心定位
将系统抽象为一套**通用、全本地化、自主可控的领域知识库与多用户双源问答底座**：核心由 **4 容器**（`Qdrant` + `Infinity GPU` + `kb-server` + `kb-agent`）组成，解耦对接独立常驻的本地公用 **LLM 服务**（`local-llm-service` / `llama.cpp`）与 **SearXNG 元搜索引擎**（`local-searxng-service`）。

不同行业的部署者（家长/育儿、医生/临床医学、律师/法规案例、厨师/菜谱工艺、工程师/运维手册）均可直接复用同一套底层代码与 Docker 编排，**无需修改一行源码**，只需在 **`/admin` → 系统热配置** 选择场景预设或在线调整配置并上传本领域文档，即可快速构建专属智能知识库系统。

### 1.2 单实例单领域与根目录职责边界（硬约束）
- **一套运行环境只专注一个领域**：系统内部不设多领域路由，也不在仓库中堆积 `domains/parenting`、`domains/cooking` 等多领域代码目录。
- **多领域扩展方式**：如需同时运营“育儿”与“研发文档”两个知识库，分别部署两套独立实例（独立端口、独立 `data/` 卷），共用同一套 `local-llm-service` 与 `local-searxng-service`。
- **根目录职责边界**：
  ```text
  start.bat                      # Windows 唯一双击运维入口（彩色导航菜单）
  sql/                           # 独立 SQLite DDL 建表脚本与 DML 种子数据（ddl/ + dml/）
  scripts/                       # 运维内部脚本（manage.ps1 / init_db.py / download_models.py）
  plugins/                       # [二期预留] 可执行 SPI 插件（按宿主模块分目录，热插拔）
  └── kb_ingest/
      └── extractors/            # 继承 BaseMetadataExtractor 的 *.py 实现类
  src/                           # 通用底座核心源码
  data/                          # 运行时持久化数据卷（Qdrant / 三 SQLite / 模型 / 原始文档）
  ```

---

## 2. 存量“育儿领域”耦合点全链路解耦方案

下表还原了每个行业专用要素在系统 5 大链路中的真实作用，以及通用化后的去耦合解法：

| 原行业耦合要素 | 在系统中的真实用途 | 通用化抽象方案与配置归属 |
| :--- | :--- | :--- |
| **`age_stage`（月龄段）** | 1. **入库 (`chunker.py`)**：正则扫描父切片自动打标写入 Qdrant Payload<br>2. **存储 (`qdrant_admin.py`)**：为 `age_stage` 建 `KEYWORD` 索引<br>3. **检索 (`retrieval.py`)**：按 `IN [目标月龄, "通用"]` 过滤<br>4. **Agent (`graph.py`)**：从用户档案推导过滤条件传给 MCP<br>5. **前端 (`admin.html` / `chat.html`)**：筛选与徽章展示 | **彻底移除 `age_stage` 硬编码**：<br>- **写入侧（`/admin` → `taxonomy.custom_taggers`）**：配置化正则打标写入 Qdrant 并自动建 `KEYWORD` 索引（天然兼容外部程序直写，二期预留 `plugins/kb_ingest/extractors/` SPI 插件）；零自定义字段亦可开箱即用<br>- **发现与查询侧**：`kb-server` 直接读取 Qdrant 原生 `payload_schema` 为唯一事实来源，通过 `get_kb_schema()` 暴露给 Agent，并在 `search_kb` 提供通用 `filters: dict` 透传 |
| **`category`（主题分类）** | 入库归类写入 Qdrant `category`、`/admin` 环形图统计与筛选 | 抽象为 **`taxonomy.categories`**（`default_category` + `{name, keywords[]}`），在 `/admin` 在线维护 |
| **`baby_profiles`（宝宝档案）** | 按 `user_id` 存个人画像、30 天过期提醒、注入 Prompt 与检索过滤 | 抽象为 **`profile_schema` + SQLite `user_profiles(user_id, data_json, updated_at)`**；法律/技术文档库设 `enabled: false` 自动隐藏 |
| **`pediatric_dict.txt`（专业词典）** | 加载至 `jieba` 提升领域专词的 BM25 稀疏切词精度 | 收口至 `app_config.db`（由内置预设初始化，并在 `/admin` 在线热重载） |
| **Agent 与向量提示词** | 角色定位、回答风格、查询改写指令、Embedding 检索前缀 | Agent 提示词归 `/admin` → `prompts`（底层只留通用循证与双源融合骨架）；Embedding 前缀内置通用默认值 |
| **安全护栏与意图分诊** | 寒暄分流、高危红旗预检、输出提醒卡 | 抽象为 **`intent.chitchat_patterns`** + **`guardrails.red_flag_rules` / `output_warning_rules`**（纯文本正则，`/admin` 内置沙箱实时测试，低风险领域留空 `[]` 关闭） |
| **Qdrant 与 MCP 命名** | 向量库别名、初始集合名、FastMCP 服务名与检索工具名 | 静态底层连接（Qdrant/Infinity/模型路径）归 `.env`；`kb-agent` 通过 `get_kb_schema()` 动态发现检索工具名 |
| **双端 UI 品牌与图标** | 页面标题、副标题、系统 Logo/Favicon、欢迎卡片、免责声明 | 统一归 `app_config.db`（`system` / `admin_ui` / `chat_ui`，含 Base64 `icon_base64` 存库上传），双端通过免登录 `ui-config` 接口实时渲染 |

---

## 3. 配置分层与热生效契约（现行形态）

系统将配置清晰拆分为两层，彻底告别“手改多份 YAML + 重启容器”：

| 层级 | 存储介质 | 覆盖范围 | 生效方式 |
| :--- | :--- | :--- | :--- |
| **静态基础设施层** | `.env` | Qdrant / Infinity 地址、Embedding & Reranker 模型路径与维度、容器端口、`QDRANT_API_KEY` | 启动期读取（修改需重启容器） |
| **动态业务与运行层** | `data/server/app_config.db`（`UnifiedDynamicConfig`） | 品牌与 Base64 Icon、公用 LLM 地址/模型、网络数据源（默认 SearXNG + 1 跳正文抓取 + 域名白名单）、检索与分块参数、文档分类与 `custom_taggers`、`jieba` 词典、提示词、安全护栏、个人档案表单、`/chat` 快捷卡片 | **`/admin` 保存即热生效**（`kb-server` 热刷新并 `POST /internal/reload-config` 推送至 `kb-agent`；支持 3 套场景预设、20 版历史回滚、JSON 导入导出） |

> 首次安装可执行 `python scripts/init_db.py --preset general|parenting|tech_docs` 执行 `sql/ddl/` 与 `sql/dml/` 初始化全部 SQLite 数据库（不手动执行时，`kb-server` / `kb-agent` 首次启动也会自动读取 `sql/` 幂等初始化）；字段细则参见 [feat-admin-hot-config/architecture/design.md](../../feat-admin-hot-config/architecture/design.md)。

### 跨行业零代码适配矩阵（同一套代码底座）

| 行业实例 | 分类与自定义标签器 (`taxonomy`) | 个人档案与护栏 (`profile_schema` / `guardrails`) | `jieba` 词典 |
| :--- | :--- | :--- | :--- |
| **育儿顾问（内置预设）** | 喂养/疾病/睡眠/疫苗；`custom_taggers`: `age_stage` 月龄 | 档案 `enabled: true`、`stale_days: 30`；儿科红旗 + 用药剂量提醒 | 儿科专业词典 |
| **研发技术文档（内置预设）** | 架构/接口/运维/中间件；`custom_taggers` 可按需增 `component` | 档案 `enabled: false`；高危运维命令输出提醒 | 架构与中间件术语 |
| **通用本地知识库（内置预设）** | 操作规范/技术文档/参考资料；`custom_taggers` 留空 | 档案 `enabled: false`；护栏留空 `[]` | 按需补充 |
| **菜谱 / 法律等自定义场景** | 在 `/admin` 按需增删分类与标签器 | 按风险等级自由开关档案与正则护栏 | 在 `/admin` 在线热重载 |

---

## 4. 核心运行机制设计

### 4.1 Qdrant Payload 分层

Qdrant Payload 为 Schemaless JSON，分为两层：

| 层级 | 字段清单 | 归属方 | 说明 |
| :--- | :--- | :--- | :--- |
| **系统固定底座字段** | `doc_id`、`node_id`、`parent_id`、`parent_text`、`source`、`file_name`、`doc_type`、`chapter_path`、`page_number`、`category`、`is_table`、`created_at` | 框架固定 | 所有领域 100% 通用，零自定义字段时即可开箱完成 Dense + BM25 + Rerank 检索 |
| **自由扩展业务字段** | 任意领域自定义键值对（如 `age_stage`、`effective_date`、`component`） | 领域写入侧自主决定 | 写入并建索引后，`kb-server` 通过 Qdrant 原生 `payload_schema` 自动感知 |

### 4.2 自定义字段写入机制（一期正则标签器 + 二期 SPI 插件预留）

1. **一期实现（已上线）：配置化正则标签器（`/admin` → `taxonomy.custom_taggers[]`）**
   - 对每个父切片全文（`[书名 - 章节路径] 父切片正文`）执行 `patterns` 正则匹配，命中的所有标签写入数组字段（如 `age_stage: ["0-3月"]`），未命中写入 `[default_value]`，并自动在 Qdrant 创建 `KEYWORD` 索引。
   - **严格边界**：`custom_taggers` 仅在 `kb_ingest` 入库阶段消费，查询侧始终以 Qdrant 原生 `payload_schema` 为唯一事实来源。
2. **外部程序直写兼容（天然支持）**：外部刷数程序直接往 Qdrant 写入任意自定义字段并建好索引，服务端通过 `payload_schema` 自动感知。
3. **二期预留：SPI 插件化扩展（`plugins/kb_ingest/extractors/` 目录自动扫描）**：
   - 底座在 `src/kb_common/interfaces.py` 定义抽象接口 `BaseMetadataExtractor`，实现类放入 `plugins/kb_ingest/extractors/*.py` 后自动加载（单切片异常隔离，绝不中断整本书入库）：

```python
# src/kb_common/interfaces.py — 底座抽象接口（SPI 契约）
from abc import ABC, abstractmethod
from typing import Any

class BaseMetadataExtractor(ABC):
    """自定义元数据提取插件抽象基类（用户实现类放至 plugins/kb_ingest/extractors/*.py）"""

    @abstractmethod
    def extract(self, chunk_ctx: dict[str, Any]) -> dict[str, Any]:
        """入参包含 text/parent_text/chapter/source/page/chunk_index/doc_meta；
        返回非系统保留字段的 dict，按 Python 类型自动在 Qdrant 建 KEYWORD/BOOL/INTEGER/FLOAT 索引。"""
        ...
```

### 4.3 Qdrant 原生 Schema 发现与检索透传闭环

```mermaid
flowchart LR
    subgraph W["1. 数据写入侧 (领域自治)"]
        ING["内置 kb_ingest<br/>一期: /admin custom_taggers<br/>二期预留: plugins/kb_ingest/extractors/"]
        EXT["外部刷数程序 (自由写自定义字段)"]
    end

    subgraph S["2. 服务端 (kb-server + Qdrant SSOT)"]
        QDR["Qdrant Collection<br/>Payload + 原生 payload_schema (唯一事实来源)"]
        API["kb-server<br/>1. get_kb_schema() 实时读取 payload_schema + 返回工具名<br/>2. search_kb(query, category, source, filters)<br/>3. 按真实索引字段做白名单容错校验"]
    end

    subgraph C["3. 智能体调用侧"]
        AGT["内部 kb-agent<br/>RemoteConfigManager + SQLite user_profiles<br/>query_rewrite 结合档案与实时 Schema 传参"]
        MCP["外部 MCP 客户端<br/>调用 get_kb_schema() 后按需传 filters"]
    end

    ING -->|"写入 Payload 并自动建索引"| QDR
    EXT -->|"按外部逻辑写入并建索引"| QDR
    QDR -->|"实时自省 payload_schema"| API
    AGT -->|"透传 filters 或融入 query 语义检索"| API
    MCP -->|"按真实字段传 filters 调用 search_kb"| API
    API -->|"白名单校验后翻译为 Qdrant Filter"| QDR
```

- **唯一事实来源**：`kb-server` 通过只读 MCP 工具 `get_kb_schema()`（及 `GET /api/v1/domain/schema`）实时返回 Qdrant `payload_schema` 中的真实可过滤字段、合法分类与检索工具名。
- **通用 `filters` 白名单容错与默认值兜底**：合法索引字段翻译为 Qdrant Filter（配置了 `default_value` 如 `"通用"` 且传单值时自动扩展为 `IN [值, default_value]`）；非法字段自动忽略并告警，绝不导致 0 召回。
- **通用引用回传**：`SearchHit.extra_fields` 自动收集全部自定义 Payload 字段，前端按通用徽章渲染。

### 4.4 安全护栏（`guardrails`）运行时执行机制

`guardrails` 挂载在 7 节点状态机的 **Node 1 `intent_router`** 与 **Node 7 `safety_guard`**，所有正则在热配置加载/更新时一次性预编译校验（非法正则保存即拦截，单次匹配 < 1ms）：

```mermaid
flowchart LR
    Q["用户提问 query"] --> N1["Node 1 intent_router<br/>遍历 red_flag_rules.pattern"]
    N1 -->|"命中 ≥1 条"| HR["标记 high_risk<br/>收集命中规则列表"]
    N1 -->|"未命中 / 配置为空"| RAG["正常双源检索与生成"]
    HR --> N6["Node 6 answer_gen<br/>Prompt 注入高危提醒<br/>仍正常查库生成回答"]
    RAG --> N7["Node 7 safety_guard"]
    N6 --> N7
    N7 --> A1["1. 处理命中的 red_flag_rules:<br/>- 签发红色 critical 警示卡 (同标题自动合并)<br/>- 若配置 must_contain_pattern 且正文漏提,<br/>  文末自动追加兜底横幅"]
    N7 --> A2["2. 扫描回答正文 output_warning_rules:<br/>- 命中则签发琥珀色 warning 提醒卡<br/>- 不修改模型正文"]
    A1 --> UI["/chat 前端渲染警示卡"]
    A2 --> UI
```

---

## 5. 系统协作拓扑与存量兼容

```mermaid
flowchart TD
    CFG["data/server/app_config.db<br/>热配置中心 (20版回滚 + Icon + jieba)"]
    SRV["kb-server (:8088)<br/>检索中枢 + FastMCP + IAM(auth.db) + 浅色 /admin"]
    ING["kb_ingest (离线入库引擎)<br/>动态分类 + custom_taggers + 热重载词典"]
    AGT["kb-agent (:8090)<br/>7节点双源 LangGraph + RemoteConfigManager + /chat + agent_chat.db"]
    INF["infinity-models (:7997)<br/>Embedding + Reranker"]
    QDR["Qdrant (:6333)<br/>RRF 混合召回 + payload_schema 自省"]
    LLM["local-llm-service (:8081)<br/>独立公用 llama.cpp OpenAI 兼容服务"]
    SEARX["local-searxng-service (:8082)<br/>独立公用 SearXNG 元搜索引擎"]

    CFG -->|"配置热加载与推送"| SRV
    SRV -->|"POST /internal/reload-config + GET /api/config/runtime"| AGT
    SRV -->|"共享热配置"| ING
    AGT -->|"单向: MCP search / get_kb_schema + IAM 鉴权"| SRV
    SRV -->|"Dense + Rerank"| INF
    SRV -->|"RRF 混合召回"| QDR
    ING -->|"蓝绿写入切别名"| QDR
    AGT -->|"OpenAI 推理流"| LLM
    AGT -->|"Web Sub-Agent + 1跳正文抓取"| SEARX
```

### 存量育儿实例平滑兼容
- 存量 Qdrant 向量库（`parenting_kb_v1`）、`auth.db`、`agent_chat.db` 零损失兼容；
- 既有 `age_stage`、`category` Payload 字段由 Qdrant `payload_schema` 自动感知，无需重刷；
- 旧 `baby_profiles` 表在启动时自动幂等迁移为通用 `user_profiles(user_id, data_json, updated_at)`；
- 首次安装可通过 `python scripts/init_db.py --preset parenting`（或在 `start.bat` 首次部署向导中选择 `parenting`）初始化育儿预设至 `app_config.db`。
