# General KB (本地通用智能知识库与双源循证问答系统)

基于 **Qdrant** + **LlamaIndex** + **Infinity GPU** + **LangGraph** + **FastMCP** 构建的全本地化通用知识库与多用户 AI 问答系统，支持对接外部公用 **LLM 服务**（如本地 `llama.cpp` / vLLM / 云端 OpenAI 兼容接口）与 **SearXNG 元搜索引擎**。核心采用 **4 容器 Docker Compose** 编排（可按需搭配独立公用 LLM / SearXNG 容器），提供：

- **智能问答台 (`/chat`, `:8090`)**：现代浅色对话体验（支持多账号登录与首次强制改密、独立历史会话与动态个人档案隔离、显式 7 节点循证 RAG、**本地知识库 `[L1]` + 权威网络 `[W1]` 双源并行检索与分组溯源**、输入框 `🌐 双源联网` 实时开关、动态系统 Icon/Favicon、可插拔安全警示、深度思考切换、停止生成与 Markdown 导出）
- **浅色管理与热配置控制台 (`/admin`, `:8088/admin`)**：
  - **可视化热配置中心（免改 YAML、免重启容器）**：7 大配置分组全覆盖（品牌文案与 **Base64 Icon 存库上传**、公用 LLM IP:端口与连通性探测、网络数据源与 **SearXNG + 1 跳网页正文抓取**、检索与分块参数、文档分类与 `jieba` 词典热重载、系统提示词实时预览与安全护栏正则测试、个人档案与快捷卡片），内置 **3 套场景预设**、**20 版本历史一键回滚** 与配置包导入导出
  - **运维与文档治理**：60 秒 CPU/RAM/GPU 实时遥测波形、拖拽上传入库、版本化全量重刷与 Alias 零停机切换、混合检索调试台 (Playground)、多角色账号管理
- **标准 MCP 服务 (`/mcp/sse` & Stdio)**：免登录供 Antigravity (`agy`)、Claude Code / Claude Desktop、Codex、OpenCode、Pi Agent 等外部 AI 客户端直接调用本地知识库

---

## 硬件与服务基线（实测）

- **内存**：32 GB RAM（最低 16 GB）
- **显卡**：NVIDIA 16 GB VRAM（`Infinity` + 独立公用 `local-llm-service` 满载实测约 `12.6~13.2 / 16.0 GB`）
- **公用基础服务解耦**：
  - `local-llm-service`（`http://host.docker.internal:8081/v1`）：独立常驻的 `llama.cpp` CUDA 推理服务，可被本机多个项目共享，亦可在 `/admin` 一键切换为其他 OpenAI 兼容地址
  - `local-searxng-service`（`http://host.docker.internal:8082`）：独立常驻的免 Key 元搜索引擎（资源配额 `CPU 0.1~1c / 内存 100M~256M`），配合内置 1 跳网页正文清洗器实现免费双源检索
- *其他显存规格（8 GB / 12 GB / 24 GB+ / 无独显）的模型选型与量化版对照表见 [部署指南附录](./docs/feat-general-kb-v2/guides/deployment.md#附录不同显存规格下的模型选型与量化版推荐)。*

---

## 一键部署与日常运维（Windows 统一入口）

双击项目根目录唯一的 **`start.bat`** 即可打开交互式中文导航菜单，所有安装、数据库 SQL 初始化与运维操作统一收敛在一个入口内（自动兼容 Docker Desktop / WSL2 及 GPU / CPU 模式）：

| 菜单 / 命令行直达 | 说明 |
| :--- | :--- |
| `start.bat` | 打开交互式导航菜单（推荐直接双击） |
| `start.bat deploy` | 首次一键部署（环境检查、认证模式与预设引导、执行 `sql/` 初始化、离线模型、启动与健康/LLM 连通性探测） |
| `start.bat start` / `stop` / `restart` | 日常启动 / 安全停止 / 重启全部容器（自动适配 GPU / CPU） |
| `start.bat rebuild` | 重新构建镜像并重启（拉取新代码后使用） |
| `start.bat status` | 查看容器状态、健康接口、当前认证模式与外部 LLM 连通性 |
| `start.bat check` | 仅环境预检（只读，不改动配置与容器） |
| `start.bat auth-mode` | 一键切换认证模式（`local` 独立登录 / `gateway` 统一网关，自动生成防伪密钥并重建生效） |
| `start.bat lan` | 开启局域网访问（自动提权放行 8088 / 8090 防火墙） |

> 数据库建表脚本与初始种子数据统一存放在 `sql/ddl/` 与 `sql/dml/`，由 `scripts/init_db.py` 及容器启动流程自动幂等执行。

---

## 服务入口与初始账号

| 服务 | 访问地址 | 说明 |
| :--- | :--- | :--- |
| 智能问答台 (`/chat`) | `http://localhost:8090/` | 全部注册成员登录（初始账号：`willis` 管理员 / `nami` 成员，初密 `123456`，首次登录强制改密） |
| 管理与热配置控制台 (`/admin`) | `http://localhost:8088/admin` | 仅限 `admin` 角色（如 `willis`）登录访问 |
| MCP Server (SSE) | `http://localhost:8088/mcp/sse` | 免登录，供外部 AI 客户端接入（服务名/工具名可在 `.env` 中通过 `MCP_SERVER_NAME` / `MCP_SEARCH_TOOL_NAME` 配置） |
| Qdrant Dashboard | `http://localhost:6333/dashboard` | 底层向量库管理面板 |
| 公用 LLM 服务 *(独立部署)* | `http://localhost:8081/v1` | `local-llm-service` OpenAI 兼容接口 |
| 公用 SearXNG *(独立部署)* | `http://localhost:8082/` | `local-searxng-service` 元搜索引擎 |

> 同局域网手机或其他电脑只需将 `localhost` 替换为宿主机局域网 IP（Windows 下先运行 `scripts\windows\enable_lan_access.bat` 放行防火墙）。

---

## 文档导航

- [项目协作与文档治理规约 (`AGENTS.md`)](./AGENTS.md)
- [文档中心总目录 (`docs/README.md`)](./docs/README.md)
- [产品使用与多端 MCP 接入指南 (`user_guide.md`)](./docs/feat-general-kb-v2/guides/user_guide.md)
- [跨平台部署、模型选型与排障指南 (`deployment.md`)](./docs/feat-general-kb-v2/guides/deployment.md)
- [管理台热配置与双源检索设计 (`feat-admin-hot-config`)](./docs/feat-admin-hot-config/architecture/design.md)
- [v2.0 通用知识库系统架构设计 (`system_design.md`)](./docs/feat-general-kb-v2/architecture/system_design.md)
- [企业级生产 RAG 与概念知识库 (`docs/concepts/`)](./docs/concepts/README.md)
