# 配置文件说明手册 (`config/`)

> 本目录存放当前实例的纯静态配置文件（仅 YAML 与可选分词词典，严禁放置可执行代码）。Docker 容器启动时以只读卷方式挂载：`./config:/app/config:ro`（不打包进镜像）。

## 1. 文件清单与消费组件

| 文件名 | 是否入库 | 消费组件 | 职责说明 |
| :--- | :--- | :--- | :--- |
| `system.example.yaml` → `system.yaml` | 仅模板入库 | `kb-server`、`kb-agent` | 全局公共名片（4 个品牌字段：`id`、`name`、`subtitle`、`disclaimer`） |
| `kb_server.example.yaml` → `kb_server.yaml` | 仅模板入库 | `kb-server`、`kb_ingest` | 存储路径、Qdrant 连接与别名、Infinity 地址、FastMCP 命名、入库分类与 `custom_taggers`、`/admin` 文案 |
| `kb_agent.example.yaml` → `kb_agent.yaml` | 仅模板入库 | `kb-agent` | 对话 SQLite 路径、LLM/MCP 上游地址、用户档案表单模板、提示词、意图分流、安全护栏、`/chat` 文案 |
| `jieba_dict.txt`（可选） | 不入库 | `kb-server`、`kb_ingest` | 领域专业分词补充词典（不存在或为空时自动降级为 jieba 默认词典，零报错） |

## 2. 配置优先级与安全边界

优先级严格遵循：**宿主机环境变量 / `.env` > `config/*.yaml` > 代码内置通用默认值**。

- 任意 `config/*.yaml` 缺失时，系统均会优雅回退为内置通用默认值，支持零配置开箱启动。
- 敏感凭证（如可选的 `QDRANT_API_KEY`）建议通过 `.env` 注入，不要明文写入提交到仓库的文件中。
- 修改 `kb_server.yaml` 只需重启 `kb-server`；修改 `kb_agent.yaml` 只需重启 `kb-agent`，组件间配置互不耦合。

## 3. `jieba_dict.txt` 补充词典工作原理

本系统的 BM25 稀疏向量构建（`kb_common/sparse.py`）基于 `jieba.cut_for_search()`。

- `jieba_dict.txt` **不是替换** jieba 默认词典，而是通过 `jieba.load_userdict()` 作为**补充词表**与 jieba 内置默认词典共同参与分词。
- 仅需在词典中写入本领域容易被默认词典切碎的专有名词（每行一个词，可选词频与词性，格式：`词条 词频 词性`，例如 `对乙酰氨基酚 500 n`）。
- 常见通用词汇无需写入；如果当前领域无特殊专词，可不创建 `jieba_dict.txt`，系统会自动使用 jieba 默认词典运行。

## 4. 快速启用方式

```bash
cp config/system.example.yaml config/system.yaml
cp config/kb_server.example.yaml config/kb_server.yaml
cp config/kb_agent.example.yaml config/kb_agent.yaml
```

按实际业务领域修改上述三个 YAML 文件后，重启对应服务即可生效。
