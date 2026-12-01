# 产品使用与多端 MCP 接入指南（v2.0 通用版）

本手册介绍终端用户如何使用 **通用智能问答台 (`/chat`)**、管理员如何使用 **知识库与账号管理台 (`/admin`)**，以及如何将本地知识库通过标准 **MCP 协议**接入各类主流 AI 客户端。

---

## 1. 服务入口与初始账号

| 服务入口 | 地址 | 适用对象 |
| :--- | :--- | :--- |
| 智能问答台 (`/chat`) | `http://localhost:8090/` | 全部注册用户 |
| 知识库与账号管理台 (`/admin`) | `http://localhost:8088/admin` | 仅限 `admin` 管理员 |
| MCP Server (SSE) | `http://localhost:8088/mcp/sse` | 免登录，供本地 AI 客户端调用 |
| Qdrant Dashboard | `http://localhost:6333/dashboard` | 底层向量库观测 |

### 初始家庭账号

| 用户名 | 显示名 | 角色 | 初始密码 | 首次登录要求 |
| :--- | :--- | :--- | :--- | :--- |
| `willis` | 爸爸 | `admin` | `123456` | **必须修改初始密码**（≥6 位且不同于原密码） |
| `nami` | 妈妈 | `member` | `123456` | **必须修改初始密码**（≥6 位且不同于原密码） |

---

## 2. 智能问答台 (`/chat`) 使用教程

1. **登录与首次改密**：打开 `http://localhost:8090/`，输入账号密码登录；首次使用初始密码会弹出强制改密窗口，完成后自动进入个人独立工作区。
2. **动态个人档案**：若当前领域在 `config/kb_agent.yaml` 中开启了 `profile_schema.enabled: true`，点击左侧个人档案卡片即可填写（支持文本、下拉、日期与多行备注，多字段弹窗自适应滚动；按 `user_id` 独立隔离，超过 `stale_days` 自动提示复核）。
3. **提问与交互**：
   - **极速直答 / 深度思考**：点击输入框左下角按钮一键切换（默认极速直答，开启深度思考可展开查看模型完整推理过程）。
   - **查看权威出处**：回答底部展示带书名、页码与通用标签徽章的引用胶囊，点击即可弹窗查看该页原文摘录与相关度得分。
   - **可插拔安全警示**：当提问或回答命中 `config/kb_agent.yaml` 中配置的高危红旗或输出提醒规则时，回答下方会自动呈现红/琥珀警示卡片（低风险领域留空配置则不展示）。
   - **高效操作**：支持生成中点击「停止生成」、悬停用户消息「编辑重发」、回答底部「复制 / 重新生成 / 👍👎反馈」以及右上角「导出记录」为 Markdown 文件。
4. **独立会话管理**：左侧边栏按「置顶 / 今天 / 近 7 天 / 更早」自动分组，支持搜索、置顶、重命名与删除，不同账号间完全隔离。

---

## 3. 管理控制台 (`/admin`) 使用教程

使用管理员账号（如 `willis`）登录 `http://localhost:8088/admin`：

1. **实时硬件遥测**：顶部 4 栏波形图每 2 秒刷新 CPU、内存、GPU 显存与 GPU 负载的 60 秒实时曲线。
2. **上传与增量入库**：将 PDF / EPUB / DOCX / MD 领域资料拖拽至「知识摄入舱」，点击上传即自动后台解析、父子切片、按 `kb_server.yaml` 分类与关键字打标并向量化写入活跃向量库。
3. **版本化全量重刷与别名切换**：在「向量库版本管理」输入新版本号（如 `kb_active_v2`）即可后台全量重建索引，完成后一键原子切换活跃别名（零停机），并可删除旧版本释放磁盘。
4. **混合检索调试台 (Playground)**：输入问题、可选指定任意 Alias/Collection、动态分类及自定义过滤键值（字段名实时读取 Qdrant `payload_schema`），直观查看 Dense+BM25+Rerank 重排得分柱状图与原文命中片段。
5. **用户账号管理**：页面底部支持新增账号、切换角色、启用/禁用、一键重置密码（对方下次登录强制改密）及删除账号。

---

## 4. 多端 MCP 客户端接入教程

本系统通过 FastMCP 暴露三个标准工具（服务名与检索工具名由 `config/kb_server.yaml` 的 `mcp` 节点配置）：
- `<search_tool_name>(query, collection_name?, category?, source?, filters?, top_k?)`（默认 `search_kb`，育儿实例可配 `search_parenting_kb`）
- `get_kb_schema(collection_name?)`（实时返回 Qdrant `payload_schema`、自定义字段与合法分类）
- `list_kb_sources()`

支持 **SSE（推荐，跨平台免配置 Docker 权限）** 与 **Stdio** 两种接入方式。

### 4.1 Antigravity (`agy`)

编辑 `~/.gemini/antigravity/mcp_config.json`（Windows 为 `%USERPROFILE%\.gemini\antigravity\mcp_config.json`）：

```json
{
  "mcpServers": {
    "parenting-kb": {
      "serverUrl": "http://localhost:8088/mcp/sse"
    }
  }
}
```

### 4.2 Claude Code / Claude Desktop

**Claude Code CLI 一键注册**：
```bash
claude mcp add --transport sse parenting-kb http://localhost:8088/mcp/sse
```

**Claude Desktop**（编辑 `claude_desktop_config.json`，Stdio 模式）：
```json
{
  "mcpServers": {
    "parenting-kb": {
      "command": "docker",
      "args": ["exec", "-i", "parenting_kb_server", "python", "-m", "kb_server.mcp_stdio"]
    }
  }
}
```

### 4.3 Codex CLI

编辑 `~/.codex/config.toml`（Windows 为 `%USERPROFILE%\.codex\config.toml`）：

```toml
[mcp_servers.parenting-kb]
url = "http://localhost:8088/mcp/sse"
```

### 4.4 OpenCode

在项目或全局 `opencode.json` 中添加：

```json
{
  "mcp": {
    "parenting-kb": {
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
  docker exec -i parenting_kb_server python -m kb_server.mcp_stdio
  ```
- **连通性自检**：
  ```bash
  curl -sf http://localhost:8088/health
  ```
  返回 `"status":"ok"` 且 `"qdrant":true, "infinity":true` 即表示 MCP 知识库已就绪。
