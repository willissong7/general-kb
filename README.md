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

## 快速开始与一键运维（Windows 统一入口）

项目根目录提供**唯一双击入口 [`start.bat`](./start.bat)**，内置彩色交互式中文控制台，自动兼容 **Docker Desktop** 与 **WSL2 Linux Docker Engine**，并自动适配 **NVIDIA GPU / 无独显 CPU 模式**（`docker-compose.cpu.yml`）。

### 方式一：双击交互式菜单（推荐）
直接双击项目根目录的 **`start.bat`**，按数字键执行对应操作：

```text
  [1] 首次一键部署（环境检查 / 配置向导 / 数据库初始化 / 模型 / 启动）
  [2] 启动服务（自动适配 GPU / CPU 模式）
  [3] 停止服务（安全停止，保留全部数据）
  [4] 重启服务（不重新构建镜像）
  [5] 重新构建并重启（拉取新代码后使用）
  ----------------------------------------------------------
  [6] 查看服务状态、健康检查与外部 LLM 连通性
  [7] 仅环境预检（只读检查，不动配置与容器）
  [8] 切换认证模式（local 独立登录 / gateway 统一网关）
  [9] 开启局域网访问（自动提权放行 8088 / 8090 防火墙）
  [0] 退出
```

**首次部署 (`[1]`) 自动引导流程**：
1. **环境检查与按需安装**：依次检测 Windows 版本、磁盘空间、Docker（缺失时二选一引导安装 Docker Desktop 或 WSL2 Linux Docker，安装前均需手动确认）、NVIDIA GPU、Python 3.10+ 及端口占用。
2. **交互式配置 `.env`**：选择认证模式（`local` 独立登录 / `gateway` 外部网关统一认证，选 `gateway` 时可自动生成 48 位防伪共享密钥）、初始业务预设（`general` / `parenting` / `tech_docs`）及外部 LLM API 地址与模型名。
3. **数据库 SQL 幂等初始化**：自动执行 `scripts/init_db.py` 加载独立建表与种子脚本（`sql/ddl/*.sql` + `sql/dml/*.sql`）。
4. **模型并行直连下载**：零第三方依赖通过 `scripts/download_models.py` 从阿里魔搭（ModelScope）4 线程并行下载 Embedding 与 Reranker 权重（每模型独立实时进度条，失败支持断点重试与硬拦截）。
5. **构建启动与全链路健康检查**：启动 4 核心容器（已内置资源限制：总预留 `896M` / 总上限 `6G`），自动轮询 `Infinity (:7997)`、`KB-Server (:8088)`、`KB-Agent (:8090)` 及外部 LLM 连通性，全部通过后打印访问地址与日志路径（`logs/manage-*.log`）。

### 方式二：命令行快捷直达

| 命令 | 说明 |
| :--- | :--- |
| `start.bat deploy` | 首次一键部署（支持追加 `-AutoApprove` / `-SkipModels` / `-CpuOnly`） |
| `start.bat start` / `stop` / `restart` | 日常启动 / 安全停止 / 重启全部容器 |
| `start.bat rebuild` | 重新构建镜像并重启（拉取新代码后使用） |
| `start.bat status` | 查看容器状态、三服务健康接口、当前认证模式与外部 LLM 连通性 |
| `start.bat check` | 仅环境预检（只读，不改动配置与容器） |
| `start.bat auth-mode` | 一键切换认证模式（`local` / `gateway`，自动重建 `kb-server` / `kb-agent` 生效） |
| `start.bat lan` | 开启局域网访问（自动弹出 UAC 放行 Windows 与 WSL2 Hyper-V 防火墙） |

> 数据库建表 DDL 与初始种子 DML 统一存放在 `sql/ddl/` 与 `sql/dml/`，由 `scripts/init_db.py` 及容器启动流程自动幂等执行。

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

> 同局域网手机或其他电脑只需将 `localhost` 替换为宿主机局域网 IP（Windows 下先运行 `start.bat lan` 或在菜单选 `[9]` 放行防火墙）。

---

## 文档导航

- [项目协作与文档治理规约 (`AGENTS.md`)](./AGENTS.md)
- [文档中心总目录 (`docs/README.md`)](./docs/README.md)
- [产品使用与多端 MCP 接入指南 (`user_guide.md`)](./docs/feat-general-kb-v2/guides/user_guide.md)
- [跨平台部署、模型选型与排障指南 (`deployment.md`)](./docs/feat-general-kb-v2/guides/deployment.md)
- [管理台热配置与双源检索设计 (`feat-admin-hot-config`)](./docs/feat-admin-hot-config/architecture/design.md)
- [v2.0 通用知识库系统架构设计 (`system_design.md`)](./docs/feat-general-kb-v2/architecture/system_design.md)
- [企业级生产 RAG 与概念知识库 (`docs/concepts/`)](./docs/concepts/README.md)
