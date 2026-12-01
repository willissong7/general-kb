# 通用本地知识库系统（v2.0）实施任务清单

> **关联分支**：`feat/general-kb-v2`  
> **设计依据**：[design.md](./design.md)  
> **执行纪律**：严格按 Stage 1 → Stage 4 推进；每个 Stage 完成必须通过对应的单元测试或无头浏览器验收门禁，严禁跳过验证。

---

## Stage 1：按组件配置契约与公共层

- [x] **1.1 新增组件配置模型与加载器**：新建 `src/kb_common/app_config.py`，定义 `SystemConfig`、`ServerConfig`、`AgentConfig`（Pydantic 强类型），分别读取 `config/system.yaml`、`config/kb_server.yaml`、`config/kb_agent.yaml`；支持文件缺失优雅回退内置通用默认值、`.env > YAML > 默认值` 优先级，以及 `intent` / `guardrails` 正则启动期预编译校验。
- [x] **1.2 更新公共运行配置与模型**：
  - 修改 `src/kb_common/config.py`：对接 `ServerConfig`，将 `query_instruction` 默认值改为通用中性话术，新增可选 `qdrant_api_key: Optional[str] = None`。
  - 修改 `src/kb_common/models.py`：`SearchHit` 将 `age_stage` 升级为通用 `extra_fields: dict[str, Any]`；`SearchRequest` 支持通用 `filters: dict[str, Any] | None`。
- [x] **1.3 新增配置模板、说明手册与本机育儿过渡配置**：
  - 仓库提交通用模板与说明：`config/README.md`（写清每个配置文件的职责、消费组件、优先级以及 `jieba_dict.txt` 作为 jieba 默认词典补充词表共同参与分词的原理）、`config/system.example.yaml`、`config/kb_server.example.yaml`、`config/kb_agent.example.yaml`。
  - 更新 `.gitignore`：忽略本机实例生产配置 `config/system.yaml`、`config/kb_server.yaml`、`config/kb_agent.yaml`、`config/jieba_dict.txt`。
  - 在本机生成育儿过渡配置（兼容现网 `parenting_kb` 与 `age_stage` 5 条正则），供现网零重刷回归。
- [x] **1.4 容器只读挂载配置目录**：修改 `docker-compose.yml`，为 `kb-server`、`kb-ingest`、`kb-agent` 挂载 `./config:/app/config:ro`（不打包进镜像）。
- [x] **1.5 Stage 1 验证门禁**：新增配置加载、缺失回退、`.env` 覆盖与非法正则启动报错单元测试，执行 `.venv\Scripts\pytest.exe tests -q` 全绿。

---

## Stage 2：认证子模块收口 + 入库与检索解耦

- [x] **2.1 在 `kb_server` 内整理独立认证子包 `src/kb_server/auth/`**：
  - 将原 `src/kb_server/auth.py` 及散落在 `src/kb_server/main.py` 中的登录/改密/用户管理路由统一收口到子包 `src/kb_server/auth/`（仓储、密码哈希、FastAPI 认证 Router、`require_user` / `require_admin` 依赖），**严禁反向依赖 `kb_server` 任何检索/Qdrant 代码**。
  - `src/kb_server/main.py` 通过 `include_router` 挂载该子包（归属清晰、保持 5 容器极简部署，将来拆服务直接把 `auth/` 整个目录拎出去即可）。
- [x] **2.2 词典与入库切片解耦**：
  - 修改 `src/kb_common/sparse.py`：从 `ServerConfig.storage.jieba_dict_path` 加载可选分词词典，缺失或为空优雅降级。
  - 修改 `src/kb_ingest/chunker.py` & `engine.py`：动态读取 `ServerConfig.taxonomy.categories` 与 `custom_taggers` 执行父切片分类与正则打标，自动为自定义字段在 Qdrant 建 `KEYWORD` 索引。
- [x] **2.3 Qdrant 管理与混合检索解耦**：
  - 修改 `src/kb_common/qdrant_admin.py`：透传可选 `api_key`，新增 `get_payload_schema()` 实时自省当前集合真实索引字段，支持动态索引创建。
  - 修改 `src/kb_server/retrieval.py`：支持通用 `filters: dict` 白名单容错校验（无效字段自动忽略防 0 召回）；单值过滤命中配置了 `default_value` 的 `custom_taggers` 字段时自动扩为 `IN [值, default_value]`；结果回填 `SearchHit.extra_fields`。
- [x] **2.4 MCP 服务与服务端接口升级**：
  - 修改 `src/kb_server/mcp_app.py`：读取 `ServerConfig.mcp` 动态注册 `server_name`、`search_tool_name`、`tool_description`；检索输出改用通用 `| 标签: ...`；新增 `get_kb_schema()` 只读工具。
  - 修改 `src/kb_server/main.py`：新增 `GET /api/v1/domain/schema`（返回实时 `payload_schema`、`categories`、`search_tool_name`）与免登录 `GET /api/v1/admin/ui-config`。
- [x] **2.5 Stage 2 验证门禁**：补充 `kb_server.auth`、动态打标、通用 `filters` 与 `get_kb_schema` 单元测试，执行 `.venv\Scripts\pytest.exe tests -q` 全绿；验证育儿存量 Qdrant 向量库零重刷直接命中。

---

## Stage 3：Agent 配置化与双端 UI 动态渲染

- [x] **3.1 Agent 配置与通用用户档案存储**：
  - 修改 `src/kb_agent/config.py`：整合 `AgentConfig` 与 `.env` 覆盖。
  - 修改 `src/kb_agent/storage.py`：新增通用表 `user_profiles(user_id, data_json, updated_at)`；启动时自动检测旧 `baby_profiles` 数据并平滑迁移；按 `profile_schema.stale_days` 动态判定过期。
- [x] **3.2 提示词、意图分流与安全护栏配置化**：
  - 修改 `src/kb_agent/prompts.py`：保留底座通用循证骨架，动态注入 `AgentConfig.prompts`；档案拼装自动跳过空字段并执行 600 字符 Token 上限保护。
  - 修改 `src/kb_agent/guards.py`：移除全部育儿硬编码，改为由 `AgentConfig.intent` 与 `guardrails` 驱动 Node 1 寒暄/高危预检与 Node 7 红黄警示卡及 `must_contain_pattern` 兜底；引用解析支持通用 `| 标签:`。
- [x] **3.3 LangGraph 状态机动态桥接**：
  - 修改 `src/kb_agent/graph.py`：从 `kb-server` 动态获取 `search_tool_name` 与 Qdrant 实时 `payload_schema`；`query_rewrite` 结合用户档案与实时 Schema 生成查询词及可选 `filters`；CRAG 重试自动放宽 `filters`。
  - 修改 `src/kb_agent/main.py`：暴露免登录 `GET /api/v1/chat/ui-config` 及通用 JSON 读写接口 `GET/PUT /api/v1/profile`。
- [x] **3.4 双端前端零硬编码动态渲染**：
  - 修改 `src/kb_agent/static/chat.html`：动态加载品牌标题、副标题、欢迎页、预设提问卡、底部免责声明；实现自适应个人档案弹窗（支持 `text` / `select` / `date` / `textarea`、桌面端 2 列网格 + 弹窗 `max-h-[85vh]` 限高内滚 + 侧栏前 2~3 项摘要折叠）；引用抽屉通用渲染 `extra_fields` 徽章。
  - 修改 `src/kb_server/static/admin.html`：动态加载品牌标题、动态分类筛选与 ECharts 环形图；Playground 支持基于 Qdrant `payload_schema` 的可选自定义过滤键值调试。
- [x] **3.5 Stage 3 验证门禁**：执行 `.venv\Scripts\pytest.exe tests -q` 全绿；通过真实无头 Edge CDP 打开 `/chat` 与 `/admin`，校验实际 DOM 渲染与 **零 JS 运行时异常**。

---

## Stage 4：跨领域切换验证、文档与收口

- [x] **4.1 非育儿参考示例与切换验证**：新增 `docs/feat-general-kb-v2/example_cooking/`（`system.yaml`、`kb_server.yaml`、`kb_agent.yaml`），切换本机配置实测双端 UI、档案表单、护栏与回答风格自动切换为菜谱领域。
- [x] **4.2 育儿现网全量回归验收**：切回本机育儿配置，回归验证多用户登录（`willis` / `nami`）、宝宝档案平滑迁移、存量 Qdrant 混合检索、`/chat` 问答流与 `/admin` 控制台（含无头浏览器 E2E）。
- [x] **4.3 洁净度清理与上下文快照**：清理测试产生的临时会话与临时文件，更新 `.gemini/CURRENT-STATE.md` 与 `.gemini/MEMORY.md`。
