# 通用本地知识库系统（v2.0）— 需求规格说明书

## 1. 项目背景与目标

### 1.1 背景
在专业知识问答场景（如育儿护理、临床医学、法律法规、菜谱工艺、工程运维等）中，权威书籍与内部规范资料内容庞杂、细节密集，通用大语言模型容易产生“幻觉”或给出缺乏依据的回答。原有 v1 系统虽已在育儿领域跑通全本地化 5 容器闭环，但提示词、分类、月龄过滤、宝宝档案与安全护栏存在领域硬编码。

### 1.2 核心目标
在本地主机（32 GB 内存 + 16 GB 显存）上，基于 **Qdrant** 向量数据库与既有 5 容器架构，构建一套**通用、配置驱动、单实例专注单领域**的全本地化私有知识库与 AI 问答底座：
- **通用底座下沉、领域个性上移**：不同行业的部署者无需修改源码，只需编写 `config/` 下的组件配置文件（`system.yaml`、`kb_server.yaml`、`kb_agent.yaml`、可选 `jieba_dict.txt`）并上传本领域文档，即可快速构建专属智能知识库。
- **单实例单领域边界**：一套运行环境专注一个领域；如需运营多个领域，通过部署多套独立实例实现物理隔离。

---

## 2. 运行环境与约束

| 约束维度 | 规格 / 要求 | 说明 |
| --- | --- | --- |
| 宿主硬件 | 32 GB RAM / 16 GB VRAM | 5 容器全量运行显存约 13.0 GB，留足裕量 |
| 向量数据库 | Qdrant | 唯一向量存储与混合检索引擎，以原生 `payload_schema` 作为自定义字段唯一事实来源 |
| 部署方式 | Docker / Docker Compose | 5 容器编排，镜像与领域解耦，`./config:/app/config:ro` 只读挂载 |
| 数据隐私 | 全本地闭环运行 | 文档解析、向量化、重排、推理与双 SQLite 均在本地完成，零云端外泄 |

---

## 3. 功能需求 (Functional Requirements)

### 3.1 按组件隔离的配置化能力
1. **三份组件配置 + 补充词典**：
   - `config/system.yaml`：全局公共名片（`id`、`name`、`subtitle`、`disclaimer`）。
   - `config/kb_server.yaml`：仅 `kb-server` & `kb_ingest` 消费（存储路径、Qdrant 连接与别名、Infinity 地址、MCP 服务与工具名、Embedding 检索提示词、文档分类与 `custom_taggers`、`/admin` 文案）。
   - `config/kb_agent.yaml`：仅 `kb-agent` 消费（对话库路径、上游地址、用户档案空白表单模板 `profile_schema`、Agent 提示词、意图分流 `intent`、安全护栏 `guardrails`、`/chat` 文案与预设卡）。
   - `config/jieba_dict.txt`（可选）：作为 `jieba` 默认词典的增量补充词表，缺失优雅降级。
2. **零配置启动与优先级**：遵循 `.env > config/*.yaml > 内置通用默认值`，任一配置文件缺失均可正常启动。

### 3.2 文档管理、动态打标与增量入库
1. **多格式文档支持**：支持 PDF / EPUB / DOCX / Markdown / TXT 解析与结构化表格保护。
2. **配置化分类与自定义字段写入**：
   - 主题分类（`category`）由 `kb_server.yaml` 的 `taxonomy.categories` 动态驱动；
   - 一期支持通过 `taxonomy.custom_taggers` 按正则关键字扫描父切片写入 Qdrant 自定义字段并自动建 `KEYWORD` 索引（同时兼容外部刷数程序直写；二期预留 `plugins/kb_ingest/extractors/` SPI 插件接口）。
3. **幂等去重与蓝绿零停机重刷**：SHA-256 文档/分块去重，支持按文档删除、单文档重刷与 Collection Alias 原子切换。

### 3.3 混合检索、原生 Schema 自省与重排
1. **双路混合检索 + 重排**：Dense 语义向量 + Sparse BM25（`jieba` + 补充词典 + Qdrant IDF）RRF 召回 Top-30，父子合并后经 `bge-reranker-v2-m3` 精排输出 Top-5。
2. **通用 `filters` 白名单容错与默认值兜底**：实时自省 Qdrant `payload_schema`，非法过滤字段自动忽略防 0 召回；命中配置了 `default_value` 的自定义字段时自动扩展为 `IN [值, default_value]`；结果通过 `SearchHit.extra_fields` 通用回传。

### 3.4 智能体、安全护栏与 MCP 接入
1. **7 节点 LangGraph 通用智能体**：意图分诊、多轮改写（结合用户档案与实时 Qdrant Schema）、MCP 检索、CRAG 熔断（最多 2 次）、上下文预算裁剪、流式回答与思考拆分、声明式安全护栏（`red_flag_rules` 红卡 + `must_contain_pattern` 兜底 + `output_warning_rules` 黄卡，低风险领域留空关闭）。
2. **通用用户档案**：`profile_schema` 定义空白表单（支持 `text` / `select` / `date` / `textarea`），实际用户数据按 `user_id` 隔离存于 SQLite `user_profiles(user_id, data_json, updated_at)`（兼容旧 `baby_profiles` 平滑迁移）。
3. **动态 MCP 协议**：`kb-server` 按配置暴露动态检索工具、`get_kb_schema()` 与 `list_kb_sources()`，支持 SSE (`/mcp/sse`) 与 Stdio。

---

## 4. 非功能需求与验收标准

| 维度 | 指标与验收要求 |
| --- | --- |
| **检索延迟** | 单次混合检索 + Rerank 端到端 < 1.5s（本地 GPU 推理） |
| **存量兼容** | 现网育儿 Qdrant 向量库、双 SQLite（`auth.db` / `agent_chat.db`）零重刷、零丢数平滑过渡 |
| **跨领域切换** | 切换 `config/*.yaml`（如菜谱示例）重启对应容器后，双端 UI、档案表单、护栏与回答风格自动切换，无需改代码或重打镜像 |
| **工程门禁** | `pytest tests -q` 全绿；`/admin` 与 `/chat` 经真实无头浏览器 CDP 验证零 JS 运行时异常 |
