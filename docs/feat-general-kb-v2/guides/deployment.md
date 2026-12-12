# 跨平台一键部署与运维排障指南

本指南覆盖 **Windows（Docker Desktop）**、**WSL2** 与 **Linux** 三类环境的完整部署流程、离线模型拉取、发布打包及常见排障方案。

---

## 1. 硬件与软件基线

| 维度 | 推荐配置 | 实测资源占用 |
| :--- | :--- | :--- |
| **系统内存** | 32 GB RAM（最低 16 GB） | 4 核心容器 + 2 公用服务常态约 6~8 GB |
| **显卡（GPU）** | NVIDIA 16 GB VRAM（如 RTX 4060 Ti 16G） | 满载约 **12.6~13.2 / 16.0 GB**（预留 ~3 GB 裕量） |
| **磁盘空间** | 25 GB+ 可用空间 | 3 个模型合计 ~8.5 GB + 容器镜像 ~10 GB |
| **容器运行时** | Docker Engine / Docker Desktop + Docker Compose v2 + NVIDIA Container Toolkit | 支持 CUDA GPU 直通 |

### 容器与显存占用明细（核心 4 容器 + 2 项独立公用服务）

| 容器 | 归属目录 | 端口 | 承载组件 / 模型 | 资源占用 |
| :--- | :--- | :--- | :--- | :--- |
| `general_kb_qdrant` | `general-kb` | `:6333`, `:6334` | Qdrant 混合向量库 | 0 GB VRAM（CPU） |
| `general_kb_infinity` | `general-kb` | `:7997` | `Qwen3-Embedding-0.6B` + `bge-reranker-v2-m3` | ~3.5~4.2 GB VRAM |
| `general_kb_server` | `general-kb` | `:8088` | FastAPI + FastMCP + `/admin` 热配置控制台 | 0 GB VRAM（CPU） |
| `general_kb_agent` | `general-kb` | `:8090` | 7 节点 LangGraph + 双源检索 + `/chat` | 0 GB VRAM（CPU） |
| `local_llm_server` *(独立公用)* | `../local-llm-service` | `:8081` | `llama.cpp` + `Qwen3-8B-Q4_K_M.gguf`（8192 上下文） | ~7.0~8.4 GB VRAM |
| `local_searxng_server` *(独立公用)* | `../local-searxng-service` | `:8082` | SearXNG 元搜索引擎（免 Key，JSON 模式） | CPU 0.1~1c / 内存 100M~256M |

> `general_kb_server` 与 `general_kb_agent` 已在 `docker-compose.yml` 中声明 `extra_hosts: ["host.docker.internal:host-gateway"]`，容器内默认通过 `http://host.docker.internal:8081/v1` 与 `http://host.docker.internal:8082` 访问宿主机上的公用 LLM 与 SearXNG 服务；也可随时在 `/admin` 替换为任意局域网 IP 或云端接口。

---

## 2. 一键部署与配置初始化

### 2.1 Windows 平台（唯一入口 `start.bat`，自动兼容 Docker Desktop / WSL2 与 GPU / CPU）

直接双击项目根目录 **`start.bat`** 打开彩色交互式中文运维菜单，或通过命令行直达：

```powershell
start.bat deploy     # 首次一键部署（环境预检 -> 缺失依赖确认安装 -> .env 向导 -> SQL 初始化 -> 并行下载模型 -> 构建启动 -> 三服务健康与 LLM 探测）
start.bat start      # 启动服务（无 NVIDIA 独显时自动叠加 docker-compose.cpu.yml）
start.bat stop       # 安全停止（data/ 数据完整保留）
start.bat restart    # 重启服务
start.bat rebuild    # 拉取新代码后重新构建镜像并重启
start.bat status     # 查看容器状态、Infinity/Server/Agent 健康接口与外部 LLM 连通性
start.bat check      # 仅只读环境预检
start.bat auth-mode  # 一键切换认证模式（local 独立登录 / gateway 统一网关）
start.bat lan        # 一键放行局域网防火墙（自动弹 UAC）
```

> 4 核心容器均已配置低占用资源限制（CPU 预留统一 `0.1c`，内存总预留 `896M` / 总上限 `6G`：`qdrant 1G`、`infinity-models 3.5G`、`kb-server 1G`、`kb-agent 512M`），确保日常办公电脑流畅运行。

### 2.2 Linux / macOS 手动部署

```bash
cp .env.example .env                      # 按需调整 AUTH_MODE / LLM_BASE_URL / INIT_PRESET
python3 scripts/init_db.py --preset general
python3 scripts/download_models.py --skip-llm
docker compose up -d --build              # 无独显时追加: -f docker-compose.yml -f docker-compose.cpu.yml
```

### 2.3 配置管理：Web 热配置（`app_config.db`）与独立 SQL 初始化

- **动态业务配置（免改文件、免重启）**：全部业务参数持久化在 **`data/server/app_config.db`**，在 **`http://localhost:8088/admin` → 系统热配置** 中可视化修改，**实时热生效、支持 20 版一键回滚**。
- **独立 DDL / DML 初始化**：建表脚本位于 `sql/ddl/`，初始账号与 3 套预设种子数据位于 `sql/dml/`，执行以下命令即可零依赖幂等初始化全部 SQLite 库（不手动执行时，容器首次启动也会自动读取 `sql/` 初始化）：
  ```bash
  python scripts/init_db.py --preset general   # 可选: general | parenting | tech_docs
  ```
- **静态基础设施配置（`.env`）**：仅 Qdrant/Infinity 地址、Embedding/Reranker 模型路径与维度、认证模式（`AUTH_MODE`）、`INIT_PRESET` 等底层参数保留在 `.env` 中（修改后需重启对应容器）。

---

## 3. 离线模型并行下载与目录结构

一键脚本会自动调用零依赖下载器 `scripts/download_models.py --skip-llm`，通过阿里魔搭（ModelScope）HTTP API **4 线程并行拉取** Embedding 与 Reranker 权重（每模型独立实时进度条，断线重跑自动跳过已下完文件；无需安装 `modelscope` pip 包）：

```bash
python scripts/download_models.py --skip-llm
```

下载完成后 `data/models/` 目录结构如下：

```text
data/models/
├── embedding/
│   └── Qwen/
│       └── Qwen3-Embedding-0.6B/    # 向量化模型 (~1.15 GB)
└── reranking/
    └── BAAI/
        └── bge-reranker-v2-m3/      # 重排模型 (~2.19 GB)
```

---

## 4. 跨机迁移与源码分发

直接通过 `git clone` 克隆仓库，或打包项目源码（排除 `.env`、`data/`、`logs/`、`.venv/`）至新机器后，双击根目录 **`start.bat`** 选择 `[1] 首次一键部署` 即可完整拉起。

---

## 5. 数据备份与迁移

所有持久化数据集中存放在 `data/` 下：

| 路径 | 数据内容 | 备份建议 |
| :--- | :--- | :--- |
| `data/server/app_config.db` | 系统动态热配置、自定义 Base64 Icon、`jieba` 词典与最近 20 版历史快照（`kb-server` 独占） | 定期备份，或通过 `/admin` 导出 JSON 配置包 |
| `data/server/auth.db` | 用户账号、角色权限与登录 Token（`kb-server/auth` 独占） | 定期拷贝备份（先执行 `stop` 再拷贝最佳） |
| `data/agent/agent_chat.db` | 独立会话历史、消息记录、反馈与通用用户档案 `user_profiles`（`kb-agent` 独占） | 定期拷贝备份（先执行 `stop` 再拷贝最佳） |
| `data/qdrant/` | Qdrant 向量索引与 Collection 别名 | 可直接拷贝，也可随时由 `data/raw_docs/` 重新入库 |
| `data/raw_docs/` | 原始 PDF / EPUB / DOCX / MD 领域文档 | 建议保留原始文档副本 |

---

## 6. 常见排障手册

### Q1：WSL2 拉取 Docker 镜像或 HTTPS 请求报 `TLS handshake timeout`
**原因**：部分 Windows 网络环境下 WSL2 `eth0` 默认 `MTU=9000`（巨帧），导致外网 TLS 握手丢包。  
**解决**：
```bash
sudo ip link set dev eth0 mtu 1350
# 并在 /etc/docker/daemon.json 中添加 "mtu": 1350 后重启 Docker
```

### Q2：`ghcr.io/ggml-org/llama.cpp:server-cuda` 拉取极慢或超时
**解决**：部署脚本已内置南京大学 GHCR 镜像源自动加速，也可手动执行：
```bash
docker pull ghcr.nju.edu.cn/ggml-org/llama.cpp:server-cuda
docker tag ghcr.nju.edu.cn/ggml-org/llama.cpp:server-cuda ghcr.io/ggml-org/llama.cpp:server-cuda
```

### Q3：端口冲突（`8088` / `8090` / `8081` / `7997` / `6333` 被占用）
**解决**：在 `docker-compose.yml` 中修改宿主机映射端口（左侧端口，如将 `"8088:8000"` 改为 `"18088:8000"`），容器内部通信端口保持不变。

### Q4：查看服务运行状态与日志
```bash
docker compose ps
docker compose logs -f kb-agent
docker compose logs -f kb-server
docker compose logs -f llm-server
```

### Q5：局域网内手机或其他电脑无法访问 `/chat` (`:8090`) 或 `/admin` (`:8088`)
**原因**：应用容器默认已监听 `0.0.0.0:8088` 与 `0.0.0.0:8090`，但在 Windows 下受两层网络拦截：
- **WSL2 Mirrored（镜像网络）模式**：Windows 的 **Hyper-V 防火墙**默认丢弃所有发往 WSL2 的非回环入站流量（`DefaultInboundAction=Block`）；
- **WSL2 NAT 模式 / Docker Desktop**：Windows 防火墙默认拦截外部入站，且 NAT 模式需配置 `netsh portproxy`。

**解决**：按本机实际网络模式手动放行对应防火墙入站规则（仅限定局域网网段 `LocalSubnet` 更安全）：
- **WSL2 Mirrored（镜像网络）模式**：在管理员 PowerShell 中放行 Hyper-V 防火墙入站与 Windows 防火墙 `LocalSubnet` 入站；
- **Docker Desktop / WSL2 NAT 模式**：在 Windows 防火墙放行 `8088` / `8090` 入站（NAT 模式另需将端口转发至当前 WSL2 内网 IP）。
放行后，同局域网设备访问 `http://<本机局域网IP>:8090/` 与 `http://<本机局域网IP>:8088/admin` 即可使用。

### Q6：Windows 任务管理器里看不到高显存，但 `/admin` 监控页显示 12~13 GB？
**原因**：`local_llm_server` 与 `general_kb_infinity` 运行在 WSL2 Docker 中，显存通过 `vmmemWSL` 分配，Windows 任务管理器的「进程」页不会将其归属到单个 `.exe`。  
**验证**：切到任务管理器 **「性能 → GPU → 专用 GPU 内存」**，或在终端执行 `nvidia-smi`，即可看到与 `/admin` 完全一致的总显存占用（LLM ~7-8 GB + Infinity ~3-4 GB + Windows 桌面 ~1.5-2 GB）。

### Q7：`/chat` 启用了 SearXNG 却没有出现网络出处？
**排查顺序**：
1. 在 `/admin` → **系统热配置 → 网络数据源** 确认右上角总开关已勾选 **「已启用联网检索」**，且保存后刷新过 `/chat` 页面（输入框左下角可见 `🌐 双源联网: 开`）；
2. 若中文提问频繁 0 命中，检查「白名单模式」是否设为了 `strict`（严格白名单会过滤掉不在名单内的全部网页），建议改为 **`白名单优先 (prefer)`**；
3. 确认 `local_searxng_server` 正在运行（`curl -sf "http://127.0.0.1:8082/search?q=test&format=json"` 有返回），且容器内 Endpoint 填为 `http://host.docker.internal:8082`。

---

## 附录：不同显存规格下的模型选型与量化版推荐

不同部署环境的 NVIDIA 显卡显存容量差异较大，可按自身显存总量参考以下三张选型表，通过修改 `.env` 中的模型路径与参数灵活适配（均基于 `infinity-models` + `llama.cpp` 推理引擎）。

### A.1 按显卡显存分档的整套组合推荐

| 显卡显存档位 | 典型显卡 | Embedding 推荐 | Reranker 推荐 | 本地 LLM (`llama.cpp` GGUF) 推荐 | 预计总显存占用 | 备注说明 |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- |
| **8 GB VRAM** | RTX 3060 Ti / 4060 8G | `Qwen3-Embedding-0.6B` | `bge-reranker-base`（或关闭重排） | `Qwen3-4B-Q4_K_M.gguf`（上下文 `-c 4096`） | ~6.5~7.5 GB | 紧凑入门档，建议降低 `llm-server` 上下文至 `4096` 防 OOM |
| **12 GB VRAM** | RTX 3060 12G / 4070 12G | `Qwen3-Embedding-0.6B` | `bge-reranker-v2-m3` | `Qwen3-4B-Q5_K_M.gguf` 或 `Qwen3-8B-Q3_K_M.gguf` | ~9.0~10.5 GB | 优先选 `Qwen3-4B-Q5_K_M`（精度稳、速度快），或 `8B-Q3_K_M` 换取更强知识面 |
| **16 GB VRAM（默认基线）** | RTX 4060 Ti 16G / 4080 16G | `Qwen3-Embedding-0.6B` | `bge-reranker-v2-m3` | **`Qwen3-8B-Q4_K_M.gguf`**（上下文 `-c 8192`） | **~12.6 GB（实测）** | **综合性价比首选**，中文育儿理解与工具调用均衡，预留 ~3.4 GB 显存裕量 |
| **24 GB+ VRAM** | RTX 3090 / 4090 / 5090 | `Qwen3-Embedding-4B` | `bge-reranker-v2-m3` | `Qwen3-14B-Q4_K_M.gguf` 或 `Qwen3-8B-Q8_0.gguf` | ~18~21 GB | 高精度独占档，可开启 `4B` 向量模型（2560 维）+ 14B 大模型 |
| **无独立显卡 / 仅 CPU** | 轻薄本 / NAS / 仅核显 | `Qwen3-Embedding-0.6B` (CPU) | 关闭重排（`use_rerank=false`） | 接入外部 OpenAI 兼容 API（如 DeepSeek / Qwen 云端 API） | 0 GB VRAM | 修改 `.env` 中 `LLM_BASE_URL` 指向外部兼容接口即可免本地 GPU 运行 |

---

### A.2 本地量化大模型 (`llama.cpp` GGUF) 备选清单

| 模型与量化版 | 磁盘体积 | 显存占用（含 8192 KV Cache） | 推理特点与适用场景 |
| :--- | :---: | :---: | :--- |
| **`Qwen3-8B-Q4_K_M.gguf`** *(默认)* | ~5.0 GB | ~8.4 GB | **16 GB 显卡首选**：4-bit 混合量化精度损失极小，中文与工具调用综合最强，支持 `/no_think` 极速与深度思考双模式 |
| `Qwen3-8B-Q5_K_M.gguf` | ~5.8 GB | ~9.3 GB | 较 `Q4_K_M` 精度略高，16 GB 显卡余量较紧（约留 2 GB），适合关闭桌面高显存应用时使用 |
| `Qwen3-8B-Q3_K_M.gguf` | ~4.1 GB | ~7.2 GB | 12 GB 显卡尝鲜 8B 模型的折中方案，长文本复杂指令稳定性略逊于 `Q4_K_M` |
| `Qwen3-4B-Q4_K_M.gguf` | ~2.5 GB | ~4.2 GB | **8 GB / 12 GB 显卡主力**：响应极快、显存极省，日常育儿知识库问答完全可用 |
| `Qwen3-4B-Q5_K_M.gguf` | ~2.9 GB | ~4.8 GB | 12 GB 显卡高裕量优选，在极快推理与较高质量间取得最佳平衡 |
| `Qwen3-14B-Q4_K_M.gguf` | ~9.0 GB | ~12.5 GB | **24 GB 显卡进阶首选**：多轮复杂症状梳理与深度思考能力显著提升 |
| `GLM-4-9B-0414-Q4_K_M.gguf` | ~5.7 GB | ~9.0 GB | 中文表达自然，备选方案（需注意其工具调用模板与 Qwen3 略有差异） |

> **GGUF 量化后缀速查**：
> - `Q4_K_M`：生产环境最均衡的 4-bit K-Quant 方案（速度、显存与精度黄金平衡点）；
> - `Q5_K_M` / `Q6_K` / `Q8_0`：显存充裕时可提升精度，但显存占用与生成耗时线性上升；
> - `Q3_K_M` / `Q2_K`：仅建议显存极度受限时临时使用，过低量化易导致引用编造或格式错乱。

---

### A.3 Embedding 与 Reranker 模型备选清单

| 类别 | 模型 | 向量维度 | 显存占用 | 备注与切换注意事项 |
| :--- | :--- | :---: | :---: | :--- |
| **Embedding** | **`Qwen/Qwen3-Embedding-0.6B`** *(默认)* | `1024` | ~1.8 GB | 同量级中文语义检索 SOTA，支持 32K 上下文，强烈推荐 |
| **Embedding** | `Qwen/Qwen3-Embedding-4B` | `2560` | ~8.5 GB | 24 GB 显卡可选升级；**切换后必须同步修改 `.env` 中的 `EMBEDDING_DIM=2560` 并在 `/admin` 执行全量重刷** |
| **Embedding** | `BAAI/bge-m3` | `1024` | ~2.2 GB | 老牌多语言均衡备选，与 `Qwen3-Embedding-0.6B` 同维，切换后同样需全量重刷 |
| **Reranker** | **`BAAI/bge-reranker-v2-m3`** *(默认)* | — | ~2.4 GB | 中文及中英混合医学术语精排效果极佳，强烈推荐 |
| **Reranker** | `BAAI/bge-reranker-base` | — | ~1.1 GB | 8 GB 显卡轻量化替代方案，显存减半 |

### A.4 切换模型的操作步骤

1. 将新模型放入标准目录（`data/models/{embedding|reranking|llm}/{厂商}/{模型名}`）。
2. 修改 `.env` 中对应的 `INFINITY_EMBEDDING_PATH`、`INFINITY_RERANKER_PATH`、`LLM_MODEL_PATH`（若换了 Embedding 维度需同步更新 `EMBEDDING_DIM`）。
3. 执行 `docker compose up -d` 重建相关容器。
4. **仅更换 LLM 或 Reranker 无需重刷向量库**；若更换了 **Embedding 模型**，需登录 `/admin` 控制台执行一次「全量重刷」并原子切换别名。
