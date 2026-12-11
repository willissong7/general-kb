# Windows 平台一键部署指南

`scripts\windows\deploy.bat`（核心实现：`scripts\windows\deploy.ps1`）为 General-KB 的 Windows 一键安装与启动工具，**同时兼容 Docker Desktop（Windows 桌面版）与 WSL2 Linux Docker Engine**，默认以 `AUTH_MODE=local` 模式部署 4 个核心容器（`qdrant`、`infinity-models`、`kb-server`、`kb-agent`），并支持接入外部 OpenAI 兼容 LLM 服务（本机 `local-llm-service`、Ollama、vLLM、DeepSeek 或任意云端 API）。

---

## 1. 快速开始（推荐）

双击运行：
```powershell
scripts\windows\deploy.bat
```
或在 PowerShell 中运行：
```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\deploy.ps1
```

### 常用可选参数
- **仅做环境检查（不动 `.env`、不装软件、不启容器）**：
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\deploy.ps1 -CheckOnly
  ```
- **跳过本地离线模型下载（由容器启动时从 `HF_ENDPOINT` 在线拉取）**：
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\deploy.ps1 -SkipModels
  ```
- **强制纯 CPU 模式（无 NVIDIA 独显会自动启用，也可手动指定）**：
  ```powershell
  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\deploy.ps1 -CpuOnly
  ```

---

## 2. 脚本自动检查与安装流程

脚本会在 `logs/deploy-<时间戳>.log` 中同步保存完整执行日志，并按序执行以下 9 步：

1. **系统与磁盘检查**：输出 Windows 版本、可用磁盘空间（建议 >= 15 GB）及 `winget` 状态。
2. **Docker 环境检测（双兼容）**：
   - 优先检测宿主机 **Docker Desktop**；若未运行，自动检测 **WSL2 内的 Linux Docker Engine**。
   - 若两者均未安装，脚本不会静默安装，而是提示用户确认选择：
     - `[1]` 安装 **Docker Desktop for Windows**（图形化桌面版，最适合多数 Windows 用户）
     - `[2]` 安装 **WSL2 (Ubuntu-24.04) + Linux Docker Engine**（轻量级、无桌面版授权限制、内存更可控）
     - `[N]` 暂不安装并退出
3. **NVIDIA GPU 检查**：检测 `nvidia-smi` 与 WSL2 `nvidia-ctk`；若无独显也能以 CPU 模式正常运行。
4. **Python 3.10+ 检查**：仅用于 ModelScope 离线下载 Embedding/Reranker 模型；若未安装，经用户确认后可通过 `winget` 安装 Python 3.11，或直接跳过改用容器在线拉取。
5. **端口冲突检查**：检查 `6333 / 7997 / 8088 / 8090` 监听状态。
6. **`.env` 交互式配置（Local 模式）**：若不存在 `.env`，引导选择初始业务预设（`general` / `parenting` / `tech_docs`）并配置外部 LLM API 地址与模型名（默认 `http://host.docker.internal:8081/v1`，也可留默认稍后在 `/admin` 修改）。
7. **Embedding + Reranker 模型下载**：执行 `scripts/common/download_models.py --skip-llm`（不下载 5GB 本地 LLM）。
8. **构建并启动 4 核心容器**：执行 `docker compose up -d --build`。
9. **健康检查与汇总**：轮询 `:8088/health` 与 `:8090/health`，就绪后打印本地访问地址与初始账号。

---

## 3. WSL2 手动配置参考（如选用方案 2）

如果选择在 WSL2 (`Ubuntu-24.04`) 内运行 Linux Docker Engine 并启用 GPU 加速：

```bash
# 严禁在 WSL2 内手动安装 Linux NVIDIA 驱动（自动复用 Windows 驱动）
nvidia-smi

# 安装 Docker Engine（如脚本尚未安装）
curl -fsSL https://get.docker.com | sudo sh

# 配置 NVIDIA Container Toolkit（使容器支持 --gpus）
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl restart docker
```

宿主机 `.wslconfig` 推荐配置（`C:\Users\<用户名>\.wslconfig`）：
```ini
[experimental]
autoMemoryReclaim=gradual
networkingMode=mirrored
firewall=true
hostAddressLoopback=true
```

---

## 4. 日常运维与局域网放行

- **日常启动**：双击 `scripts\windows\start.bat`
- **日常停止**：双击 `scripts\windows\stop.bat`（`data/` 下向量库、配置库与聊天记录完整保留）
- **开启局域网访问**：双击 `scripts\windows\enable_lan_access.bat`（自动请求管理员权限，放行 Windows 防火墙与 WSL2 Hyper-V 防火墙 TCP `8088, 8090` 端口）

部署完成后，在浏览器访问：
- 智能问答台：`http://localhost:8090/`
- 管理控制台：`http://localhost:8088/admin`
- MCP SSE 接入点：`http://localhost:8088/mcp/sse`
