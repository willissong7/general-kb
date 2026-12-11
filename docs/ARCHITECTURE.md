# General-KB 项目目录架构与文件放置规范

> 本文件作为每次会话启动必读的目录结构约束，所有新增、移动或重构文件操作必须严格遵守以下规则。

---

## 一、顶层目录职责

| 目录 | 职责说明 |
| :--- | :--- |
| `src/` | 全部 Python 业务源码，按 4 个限界域拆分为 `kb_common` / `kb_ingest` / `kb_server`（含独立认证子包 `auth/`） / `kb_agent` |
| `tests/` | 全部 `pytest` 单元测试与集成测试（`pyproject.toml` 锁定 `testpaths = ["tests"]`） |
| `start.bat` | Windows 唯一双击运维入口（彩色中文导航菜单，统一调度部署/启停/重建/预检/认证切换/局域网放行） |
| `sql/` | 独立 SQLite 建表脚本（`sql/ddl/*.sql`）与幂等种子数据（`sql/dml/*.sql`），容器镜像与宿主机共享 |
| `scripts/` | 部署与运维内部脚本：`manage.ps1`（运维内核）、`init_db.py`（零依赖 SQL 执行器）、`download_models.py`（零依赖并行模型下载器） |
| `docs/` | 按版本/特性隔离的文档中心（如 `parenting-kb-v1/`、`feat-general-kb-v2/`、`feat-admin-hot-config/`、`feat-gateway-auth/`），每个目录内部统一分为 `product/`、`architecture/`、`guides/` |
| `data/` | 本地运行时持久化数据与资产（除 `.gitkeep` 外均被 `.gitignore` 排除） |
| `logs/` | `start.bat` 运行日志落盘目录（不入 Git） |
| `.gemini/` | Gemini / AGY 会话上下文目录，存放 `MEMORY.md` 与 `CURRENT-STATE.md` |

---

## 二、文件放置规范

| 文件类型 | 唯一合法存放位置 | 说明 |
| :--- | :--- | :--- |
| 跨包共享契约、配置 Schema、网关鉴权、SQL 加载、Qdrant 管理、稀疏编码、联网检索 | `src/kb_common/` | 仅存放被多个包共同依赖的基础组件，严禁反向引用 `kb_server` / `kb_agent` |
| 文档解析、父子切片、入库引擎与 CLI | `src/kb_ingest/` | 离线 ETL 逻辑，被 `kb-server` 后台任务与 CLI 复用 |
| 混合检索、FastMCP、独立认证子包 (`auth/`)、热配置仓储 (`config_store.py`/`config_presets.py`)、任务/遥测 (`tasks.py`/`telemetry.py`)、`/admin` 后端 | `src/kb_server/` | 静态页放 `src/kb_server/static/admin.html`；`auth/` 严禁反向引用检索/Qdrant 代码 |
| 7 节点 LangGraph 状态机、安全护栏、会话仓储、`/chat` 后端 | `src/kb_agent/` | 静态页放 `src/kb_agent/static/chat.html` |
| 单元测试 | `tests/test_<module>.py` | 禁止散落至 `src/` 或根目录 |
| 数据库 DDL / DML 脚本 | `sql/ddl/`、`sql/dml/` | 容器启动与 `scripts/init_db.py` 共享的单一事实来源 |
| 运维与部署脚本 | 根目录 `start.bat` + `scripts/` | 用户唯一入口在根目录 `start.bat`，内部脚本统一拍平置于 `scripts/` |
| 产品需求、UI 规范 | `docs/<version>/product/` | `requirements.md`、`ui_design.md` |
| 系统架构设计及架构图资产 | `docs/<version>/architecture/` 与 `images/` | `system_design.md`、`design.md`、`tasks.md` 及全景架构图 SVG |
| 部署与使用指南 | `docs/<version>/guides/` | `deployment.md`、`user_guide.md` |
| 知识库技术原理与周边科普 | `docs/concepts/` | 按专题存放 `snake_case.md` 原理解析文档，由 `docs/concepts/README.md` 统一索引 |
| 本地离线模型权重 | `data/models/{embedding\|reranking\|llm}/{厂商}/{模型名}` | 一级按能力大类，二级按厂商，严禁混放或嵌套 `models/models/` |
| SQLite 数据库文件 | `data/server/auth.db`、`data/server/app_config.db`、`data/agent/agent_chat.db` | 按容器独占分治（认证 / 热配置 / 对话档案），严禁跨容器直连 |

---

## 三、命名约定

- **Python 包与模块**：`snake_case`（如 `config_store.py`、`qdrant_admin.py`）
- **测试文件**：`test_<domain>.py`（如 `test_agent.py`、`test_retrieval.py`）
- **文档文件**：小写 `snake_case.md`（规范文件 `README.md`、`AGENTS.md`、`ARCHITECTURE.md` 除外）
- **脚本文件**：小写 `snake_case.{py,ps1,bat,sh}`
- **Docker 服务与容器**：服务名 `kebab-case`（如 `kb-server`），容器名 `snake_case`（如 `general_kb_server`）

---

## 四、禁止事项

1. **禁止在根目录散落业务源码、临时脚本或测试文件**（根目录仅保留构建/编排/配置/总览文件）。
2. **禁止在 `docs/` 中使用 `_v2` / `_v3` / `_v4` 版本号后缀，禁止新建 `docs/archive/` 目录**（文档只保留最新形态）。
3. **禁止跨容器直连对方的 SQLite 文件**（`kb-server` 独占 `auth.db`，`kb-agent` 独占 `agent_chat.db`）。
4. **禁止提交运行时数据与敏感配置入 Git**（`.env`、`data/qdrant/`、`data/models/`、`data/server/`、`data/agent/`、`data/raw_docs/*.pdf`、`dist/`、`.venv/`）。
5. **禁止引入或改用 Ollama**，本地大模型固定使用 `llama.cpp:server-cuda`。
