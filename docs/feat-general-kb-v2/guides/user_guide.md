# 产品使用与多端 MCP 接入指南（通用热配置与双源检索版）

本手册介绍终端用户如何使用 **通用智能问答台 (`/chat`)**、管理员如何使用 **浅色管理与热配置控制台 (`/admin`)**，以及如何将本地知识库通过标准 **MCP 协议**接入各类主流 AI 客户端。

---

## 1. 服务入口与初始账号

| 服务入口 | 地址 | 适用对象 |
| :--- | :--- | :--- |
| 智能问答台 (`/chat`) | `http://localhost:8090/` | 全部注册用户 |
| 管理与热配置控制台 (`/admin`) | `http://localhost:8088/admin` | 仅限 `admin` 管理员 |
| MCP Server (SSE) | `http://localhost:8088/mcp/sse` | 免登录，供本地 AI 客户端调用 |
| Qdrant Dashboard | `http://localhost:6333/dashboard` | 底层向量库观测 |

### 初始账号

| 用户名 | 显示名 | 角色 | 初始密码 | 首次登录要求 |
| :--- | :--- | :--- | :--- | :--- |
| `willis` | 爸爸 | `admin` | `123456` | **必须修改初始密码**（≥6 位且不同于原密码） |
| `nami` | 妈妈 | `member` | `123456` | **必须修改初始密码**（≥6 位且不同于原密码） |

---

## 2. 智能问答台 (`/chat`) 使用教程

1. **登录与首次改密**：打开 `http://localhost:8090/`，输入账号密码登录；首次使用初始密码会弹出强制改密窗口，完成后自动进入个人独立工作区。页面左上角品牌 Logo 与浏览器标签页 Favicon 会自动同步 `/admin` 中上传的系统 Icon。
2. **动态个人档案**：若管理员在 `/admin` → **系统热配置 → 个人档案与快捷卡片** 中开启了个人档案，点击左侧个人档案卡片即可填写（支持文本、下拉、日期与多行备注，多字段弹窗自适应滚动；按 `user_id` 独立隔离，超过 `stale_days` 自动提示复核）。
3. **提问与双源交互**：
   - **极速直答 / 深度思考**：点击输入框左下角按钮一键切换（默认极速直答，开启深度思考可展开查看模型完整推理过程）。
   - **🌐 双源联网开关**：当管理员在 `/admin` 启用了网络数据源后，输入框左下角会出现 **`🌐 双源联网: 开`**（或 `联网兜底: 开`）胶囊按钮，用户可按单次提问自由开关联网补充。
   - **双源分组权威出处**：回答底部自动区分两组引用胶囊：
     - **`📚 本地知识库出处`（`[L1]`、`[L2]`）**：展示书名、页码与标签徽章，点击弹窗查看原文摘录与重排得分；
     - **`🌐 权威网络出处`（`[W1]`、`[W2]`）**：展示来源域名与网页标题，点击可查看抓取的正文摘要并直达原网页链接。
   - **可插拔安全警示**：当提问或回答命中 `/admin` 中配置的高危红旗或输出提醒规则时，回答下方会自动呈现红/琥珀警示卡片（低风险领域留空则不展示）。
   - **高效操作**：支持生成中点击「停止生成」、悬停用户消息「编辑重发」、回答底部「复制 / 重新生成 / 👍👎反馈」以及右上角「导出记录」为 Markdown 文件。
4. **独立会话管理**：左侧边栏按「置顶 / 今天 / 近 7 天 / 更早」自动分组，支持搜索、置顶、重命名与删除，不同账号间完全隔离。

---

## 3. 浅色管理与热配置控制台 (`/admin`) 使用教程

使用管理员账号（如 `willis`）登录 `http://localhost:8088/admin`（浅色极简工作台风格，支持 6 个主视图切换）：

### 3.1 系统总览与实时遥测
- 顶部 4 栏波形图每 2 秒刷新 CPU、内存、GPU 显存与 GPU 负载的 60 秒实时曲线，下方展示文档总数、向量切片数与分类分布饼图。

### 3.2 系统热配置（免改 YAML、免重启容器）
点击左侧导航 **「系统热配置」**，所有业务与运行参数统一持久化在 `data/server/app_config.db`，保存后自动向 `kb-server` 与 `kb-agent` 热推送生效（顶部支持 **3 套场景预设一键切换**：通用知识库 / 智能育儿顾问 / 研发技术文档，以及 **20 版本历史一键回滚**、**JSON 配置包导出/导入**）：

1. **品牌与页面文案**：在线修改系统名称、副标题、免责声明与 `/admin` 标题；支持上传自定义 **系统 Icon**（PNG/JPG/WebP/SVG/ICO，≤250KB，Base64 存库，一键恢复默认图标，实时同步至 `/admin`、`/chat` 与浏览器 Favicon）。
2. **公用 LLM 与检索参数**：配置外部公用 LLM 的 OpenAI 兼容地址（默认 `http://host.docker.internal:8081/v1`）、模型名与超时时间，内置 **「测试连通性」** 一键探测可用模型列表；同步热调召回 Top-K、低置信度拒答阈值与初筛候选数（底部只读展示 `.env` 静态基础设施状态）。
3. **🌐 网络数据源（双源协同检索）**：
   - **总开关与触发模式**：开启「已启用联网检索」，可选 `parallel`（本地+联网并行融合）、`fallback`（仅本地低置信时联网兜底）、`manual`（由用户在 `/chat` 手动勾选）。
   - **搜索引擎后端**：默认选用 **`SearXNG（免 API Key · 本地自建元搜索容器）`**，Endpoint 默认 `http://host.docker.internal:8082`；亦支持切换为免 Key 的 `DuckDuckGo` 或云 API（`Bocha 博查` / `Tavily` / `Serper`）。
   - **权威域名白名单模式**：
     - **`白名单优先 (prefer)`（推荐）**：优先将权威站点置顶，其余正常结果作为补充，避免中文检索因域名未命中而空返；
     - **`严格白名单 (strict)`**：仅采信白名单域名，彻底过滤营销号（需确保白名单覆盖目标语种的权威站点）。
   - **1 跳网页正文抓取与清洗**：默认勾选「抓取目标网页正文（1 跳清洗）」，对召回的 Top-K 目标网页并发安全抓取（`≤2MB` 限流 + 重定向 SSRF 复检 + HTML 去噪），支持配置单页超时与正文字符上限；单页反爬或超时自动静默回退原短摘要。
   - **测试搜索效果**：输入测试词点击 **「测试搜索效果」**，实时查看耗时、命中标题/域名与 **`正文已提取 · N字` / `短摘要回退`** 状态徽标。
4. **文档分类与分词词典**：在线增删文档分类关键字、自定义正则打标器，并直接编辑 `jieba` 补充词典（保存即刻热重载分词引擎，无需重启容器）。
5. **系统提示词与安全护栏**：分栏编辑角色指令、回答风格与改写提示，右侧实时预览拼装后的完整 System Prompt；在线维护高危红旗与输出提醒正则规则，并内置 **正则测试沙箱** 即时验证命中效果。
6. **个人档案与快捷卡片**：可视化配置 `/chat` 左侧动态个人档案字段（支持 `text`/`select`/`date`/`textarea`）与首页快捷提问卡片。

### 3.3 文档管理、索引重刷、检索调试与账号管理
1. **上传与增量入库**：将 PDF / EPUB / DOCX / TXT / MD 领域资料拖拽至「知识摄入舱」，点击上传即自动后台解析、父子切片、按当前热配置的分类与关键字打标并写入活跃向量库。
2. **版本化全量重刷与别名切换**：在「索引与版本」输入新版本号（如 `kb_active_v2`）即可后台全量重建索引，完成后一键原子切换活跃别名（零停机），并可删除旧版本释放磁盘。
3. **混合检索调试台 (Playground)**：输入问题、可选指定任意 Alias/Collection、动态分类及自定义过滤键值，直观查看 Dense+BM25+Rerank 重排得分柱状图与原文命中片段。
4. **用户账号管理**：支持新增账号、切换角色、启用/禁用、一键重置密码（对方下次登录强制改密）及删除账号。

---

## 4. 多端 MCP 客户端接入教程

本系统通过 FastMCP 暴露三个标准工具（默认服务名 `local-kb`、检索工具名 `search_kb`；如需自定义，可在 `.env` 中配置 `MCP_SERVER_NAME` 与 `MCP_SEARCH_TOOL_NAME` 后执行 `docker compose up -d --no-deps kb-server` 生效）：
- `<search_tool_name>(query, collection_name?, category?, source?, filters?, top_k?)`（默认 `search_kb`，育儿实例可配 `search_parenting_kb`）
- `get_kb_schema(collection_name?)`（实时返回 Qdrant `payload_schema`、自定义字段与合法分类）
- `list_kb_sources()`

支持 **SSE（推荐，跨平台免配置 Docker 权限）** 与 **Stdio** 两种接入方式。

### 4.1 Antigravity (`agy`)

编辑 `~/.gemini/antigravity/mcp_config.json`（Windows 为 `%USERPROFILE%\.gemini\antigravity\mcp_config.json`）：

```json
{
  "mcpServers": {
    "general-kb": {
      "serverUrl": "http://localhost:8088/mcp/sse"
    }
  }
}
```

### 4.2 Claude Code / Claude Desktop

**Claude Code CLI 一键注册**：
```bash
claude mcp add --transport sse general-kb http://localhost:8088/mcp/sse
```

**Claude Desktop**（编辑 `claude_desktop_config.json`，Stdio 模式）：
```json
{
  "mcpServers": {
    "general-kb": {
      "command": "docker",
      "args": ["exec", "-i", "general_kb_server", "python", "-m", "kb_server.mcp_stdio"]
    }
  }
}
```

### 4.3 Codex CLI

编辑 `~/.codex/config.toml`（Windows 为 `%USERPROFILE%\.codex\config.toml`）：

```toml
[mcp_servers.general-kb]
url = "http://localhost:8088/mcp/sse"
```

### 4.4 OpenCode

在项目或全局 `opencode.json` 中添加：

```json
{
  "mcp": {
    "general-kb": {
      "type": "remote",
      "url": "http://localhost:8088/mcp/sse",
      "enabled": true
    }
  }
}
```

### 4.5 Pi Agent / 通用 MCP 客户端

- **SSE 接入 URL**：`http://localhost:8088/mcp/sse`
- **Stdio 启动命令**：
  ```bash
  docker exec -i general_kb_server python -m kb_server.mcp_stdio
  ```
- **连通性自检**：
  ```bash
  curl -sf http://localhost:8088/health
  ```
  返回 `"status":"ok"` 且 `"qdrant":true, "infinity":true` 即表示 MCP 知识库已就绪。
