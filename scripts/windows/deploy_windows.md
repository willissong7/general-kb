# Windows 平台统一部署与运维指南

General-KB 在 Windows 下的全部操作统一收敛为单一入口：**`scripts\windows\manage.bat`**（底层逻辑：`scripts\windows\manage.ps1`）。

- **自动双引擎兼容**：同时支持 **Docker Desktop** 与 **WSL2 Linux Docker Engine**，缺失时经用户确认后二选一安装。
- **自动 GPU / CPU 兼容**：有 NVIDIA 显卡自动启用 GPU 加速；无独显或未配置 `nvidia-ctk` 时自动叠加 `docker-compose.cpu.yml` 以 CPU 模式无报错启动。
- **全程留痕**：每次执行自动记录带时间戳日志至 `logs/manage-<时间戳>.log`。

---

## 1. 使用方式

### 方式 A：双击打开导航菜单（推荐）
直接双击 `scripts\windows\manage.bat`，按数字键选择操作：
```text
  [1] 首次一键部署（环境检查 / 配置引导 / 模型下载 / 启动）
  [2] 启动服务（自动适配 GPU / CPU 模式）
  [3] 停止服务（安全停止，保留全部数据）
  [4] 重启服务
  [5] 查看服务状态与访问地址
  [6] 仅环境预检（只读检查，不动配置与容器）
  [7] 开启局域网访问（自动提权放行 8088 / 8090 防火墙）
  [0] 退出
```

### 方式 B：命令行直达
```powershell
scripts\windows\manage.bat deploy    # 首次一键部署
scripts\windows\manage.bat start     # 启动服务
scripts\windows\manage.bat stop      # 停止服务（data/ 完整保留）
scripts\windows\manage.bat restart   # 重启服务
scripts\windows\manage.bat status    # 查看容器与健康状态
scripts\windows\manage.bat check     # 仅环境预检
scripts\windows\manage.bat lan       # 放行局域网防火墙（自动弹 UAC）
```

高级参数（PowerShell 调用）：
```powershell
# 跳过本地离线模型下载（由容器在线拉取）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\manage.ps1 -Action deploy -SkipModels

# 强制纯 CPU 模式
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\windows\manage.ps1 -Action deploy -CpuOnly
```

---

## 2. 访问地址与初始账号

部署或启动完成后，在浏览器访问：
- 智能问答台 (`/chat`)：`http://localhost:8090/`
- 管理控制台 (`/admin`)：`http://localhost:8088/admin`
- MCP SSE 接入点：`http://localhost:8088/mcp/sse`
- 默认管理员账号：`willis` / `123456`（首次登录后建议在管理后台修改密码与 LLM 配置）

---

## 3. WSL2 手动配置 GPU 加速参考（仅选用 WSL2 Linux Docker 时）

若选择在 WSL2 (`Ubuntu-24.04`) 内运行 Linux Docker Engine 且希望启用 NVIDIA GPU 加速：

```bash
# 严禁在 WSL2 内手动安装 Linux NVIDIA 驱动（自动复用 Windows 宿主机驱动）
nvidia-smi

# 配置 NVIDIA Container Toolkit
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
