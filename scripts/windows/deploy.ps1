<#
.SYNOPSIS
    General-KB Windows 一键部署脚本（Local 模式）
.DESCRIPTION
    提供完整的宿主机环境检查（缺失依赖经用户确认后自动安装）、分步带时间戳日志记录、
    Local 模式与外部 LLM 引导配置、Embedding/Reranker 离线模型下载、4 核心容器启动及健康检查。
    自动兼容 Docker Desktop（Windows）与 WSL2 Linux Docker Engine 两种运行方式。
.PARAMETER CheckOnly
    仅执行环境依赖检查与诊断输出，不安装依赖、不修改 .env、不启动容器。
.PARAMETER SkipModels
    跳过本地 ModelScope 离线模型下载（容器启动时由 infinity-models 从 HF_ENDPOINT 在线拉取）。
.PARAMETER WslDistro
    指定 WSL2 发行版名称（留空则自动探测已安装 Docker 的发行版）。
.PARAMETER AutoApprove
    非交互模式：自动确认所有依赖安装提示（默认关闭，安装前均需用户手动确认）。
.PARAMETER CpuOnly
    强制以纯 CPU 模式启动（启用 docker-compose.cpu.yml，不请求 NVIDIA GPU）。
#>
param(
    [switch]$CheckOnly,
    [switch]$SkipModels,
    [string]$WslDistro = "",
    [switch]$AutoApprove,
    [switch]$CpuOnly
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$LogDir = Join-Path $RepoRoot "logs"
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}
$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$LogFile = Join-Path $LogDir "deploy-$Timestamp.log"

function Write-Log {
    param(
        [string]$Message,
        [ValidateSet("INFO", "OK", "WARN", "ERROR", "STEP")]
        [string]$Level = "INFO"
    )
    $now = Get-Date -Format "HH:mm:ss"
    $line = "[$now] [$Level] $Message"
    Add-Content -Path $LogFile -Value $line -Encoding UTF8

    $color = switch ($Level) {
        "OK"    { "Green" }
        "WARN"  { "Yellow" }
        "ERROR" { "Red" }
        "STEP"  { "Cyan" }
        default { "White" }
    }
    Write-Host $line -ForegroundColor $color
}

function Confirm-Action {
    param(
        [string]$PromptText,
        [bool]$DefaultYes = $true
    )
    if ($AutoApprove) {
        Write-Log "AutoApprove 已开启，自动确认：$PromptText" "INFO"
        return $true
    }
    $hint = if ($DefaultYes) { "[Y/n]" } else { "[y/N]" }
    $ans = Read-Host "$PromptText $hint"
    if ([string]::IsNullOrWhiteSpace($ans)) {
        return $DefaultYes
    }
    return ($ans.Trim().ToLower() -in @("y", "yes"))
}

function Convert-ToWslPath {
    param([string]$WinPath)
    $drive = $WinPath.Substring(0, 1).ToLower()
    $rest = $WinPath.Substring(2).Replace("\", "/")
    return "/mnt/$drive$rest"
}

function Get-WslDistros {
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
        return @()
    }
    try {
        $raw = wsl.exe -l -q 2>$null
        $list = @()
        foreach ($item in $raw) {
            $clean = ($item -replace "`0", "").Trim()
            if ($clean -and $clean -notmatch "^docker-desktop") {
                $list += $clean
            }
        }
        return $list
    } catch {
        return @()
    }
}

function Test-WslDocker {
    param([string]$DistroName)
    if ([string]::IsNullOrWhiteSpace($DistroName)) { return $false }
    try {
        wsl.exe -d $DistroName -u root -- bash -c "command -v docker >/dev/null 2>&1" 2>$null
        if ($LASTEXITCODE -ne 0) { return $false }
        wsl.exe -d $DistroName -u root -- bash -c "docker info >/dev/null 2>&1 || (service docker start >/dev/null 2>&1 && sleep 2 && docker info >/dev/null 2>&1)" 2>$null
        return ($LASTEXITCODE -eq 0)
    } catch {
        return $false
    }
}

function Invoke-DockerCommand {
    param(
        [string]$DockerMode,
        [string]$DistroName,
        [string]$Command
    )
    if ($DockerMode -eq "desktop") {
        Write-Log "执行宿主机命令: $Command" "INFO"
        Push-Location $RepoRoot
        try {
            Invoke-Expression $Command 2>&1 | ForEach-Object {
                $text = $_.ToString()
                Write-Host $text
                Add-Content -Path $LogFile -Value $text -Encoding UTF8
            }
            if ($LASTEXITCODE -ne 0) {
                throw "Docker 命令执行失败 (ExitCode=$LASTEXITCODE): $Command"
            }
        } finally {
            Pop-Location
        }
    } else {
        $wslRepo = Convert-ToWslPath $RepoRoot
        $bashCmd = "cd '$wslRepo' && $Command"
        Write-Log "执行 WSL2 ($DistroName) 命令: $Command" "INFO"
        & wsl.exe -d $DistroName -u root -- bash -c $bashCmd 2>&1 | ForEach-Object {
            $text = $_.ToString()
            Write-Host $text
            Add-Content -Path $LogFile -Value $text -Encoding UTF8
        }
        if ($LASTEXITCODE -ne 0) {
            throw "WSL2 Docker 命令执行失败 (ExitCode=$LASTEXITCODE): $Command"
        }
    }
}

function Find-WorkingPython {
    foreach ($candidate in @("python", "python3")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        # 跳过 Microsoft Store 占位桩
        if ($cmd.Source -like "*WindowsApps*") { continue }
        try {
            $verOut = & $cmd.Source --version 2>&1
            if ($LASTEXITCODE -eq 0 -and $verOut -match "Python\s+(\d+)\.(\d+)") {
                $major = [int]$Matches[1]
                $minor = [int]$Matches[2]
                if ($major -ge 3 -and $minor -ge 10) {
                    return @{ Exe = $cmd.Source; Version = $verOut.ToString().Trim() }
                }
            }
        } catch {}
    }
    return $null
}

function Set-EnvValue {
    param(
        [string]$EnvPath,
        [string]$Key,
        [string]$Value
    )
    $lines = Get-Content -Path $EnvPath -Encoding UTF8
    $pattern = "^\s*#?\s*$([regex]::Escape($Key))\s*="
    $replaced = $false
    $newLines = foreach ($line in $lines) {
        if (-not $replaced -and $line -match $pattern) {
            $replaced = $true
            "$Key=$Value"
        } else {
            $line
        }
    }
    if (-not $replaced) {
        $newLines += "$Key=$Value"
    }
    [System.IO.File]::WriteAllLines($EnvPath, $newLines, [System.Text.UTF8Encoding]::new($false))
}

# ==============================================================================
# 主流程开始
# ==============================================================================
Write-Host ""
Write-Log "============================================================" "STEP"
Write-Log "  General-KB Windows 一键部署工具 (Local 模式)" "STEP"
Write-Log "  项目目录: $RepoRoot" "INFO"
Write-Log "  日志文件: $LogFile" "INFO"
if ($CheckOnly) {
    Write-Log "  运行模式: CheckOnly（仅环境检查，不修改配置与容器）" "WARN"
}
Write-Log "============================================================" "STEP"

$MissingItems = @()

# ------------------------------------------------------------------------------
# [1/9] 基础系统与磁盘空间检查
# ------------------------------------------------------------------------------
Write-Log "[1/9] 检查 Windows 系统版本、可用磁盘空间与 winget..." "STEP"
$os = Get-CimInstance Win32_OperatingSystem
Write-Log "操作系统: $($os.Caption) ($($os.Version))" "OK"

$driveLetter = $RepoRoot.Substring(0, 1)
$psDrive = Get-PSDrive -Name $driveLetter -ErrorAction SilentlyContinue
if ($psDrive) {
    $freeGB = [math]::Round($psDrive.Free / 1GB, 1)
    if ($freeGB -lt 15) {
        Write-Log "盘符 ${driveLetter}: 剩余空间仅 ${freeGB} GB（建议预留 >= 15 GB 用于镜像与模型缓存）" "WARN"
    } else {
        Write-Log "盘符 ${driveLetter}: 剩余空间 ${freeGB} GB" "OK"
    }
}

$HasWinget = [bool](Get-Command winget.exe -ErrorAction SilentlyContinue)
if ($HasWinget) {
    Write-Log "winget 包管理器可用" "OK"
} else {
    Write-Log "未检测到 winget（如缺依赖需手动下载安装包）" "WARN"
}

# ------------------------------------------------------------------------------
# [2/9] Docker 运行环境检查（Docker Desktop / WSL2 Linux Docker 双兼容）
# ------------------------------------------------------------------------------
Write-Log "[2/9] 检查 Docker 运行环境（自动兼容 Docker Desktop 与 WSL2 Linux Docker）..." "STEP"
$DockerMode = ""
$ResolvedWslDistro = $WslDistro

# 2.1 优先检测宿主机 Docker Desktop / Windows Docker CLI
if (Get-Command docker.exe -ErrorAction SilentlyContinue) {
    $null = docker info 2>$null
    if ($LASTEXITCODE -eq 0) {
        $DockerMode = "desktop"
        $dockerVer = (docker --version 2>$null)
        Write-Log "检测到宿主机 Docker 可用（Docker Desktop）: $dockerVer" "OK"
    } else {
        Write-Log "检测到 docker.exe 但守护进程未启动（请确认 Docker Desktop 已打开）" "WARN"
    }
}

# 2.2 若宿主机无可用 Docker，检测 WSL2 内的 Linux Docker Engine
if (-not $DockerMode) {
    $distros = Get-WslDistros
    if ($distros.Count -gt 0) {
        Write-Log "检测到 WSL2 发行版: $($distros -join ', ')" "INFO"
        $candidates = if ($ResolvedWslDistro) { @($ResolvedWslDistro) } else { $distros }
        foreach ($d in $candidates) {
            if (Test-WslDocker -DistroName $d) {
                $DockerMode = "wsl"
                $ResolvedWslDistro = $d
                $wslDockerVer = (wsl.exe -d $d -u root -- docker --version 2>$null)
                Write-Log "检测到 WSL2 ($d) 内 Linux Docker Engine 可用: $wslDockerVer" "OK"
                break
            }
        }
    } else {
        Write-Log "未检测到已安装的 WSL2 Linux 发行版" "WARN"
    }
}

# 2.3 若两者均未就绪，交互式询问用户安装哪种 Docker
if (-not $DockerMode) {
    $MissingItems += "Docker (Docker Desktop 或 WSL2 Linux Docker Engine)"
    if ($CheckOnly) {
        Write-Log "未检测到可用的 Docker 环境（Docker Desktop 与 WSL2 Docker 均未就绪）" "ERROR"
    } else {
        Write-Log "未检测到可用的 Docker 运行环境，请选择安装方式：" "WARN"
        Write-Host "  [1] 安装 Docker Desktop for Windows（图形化桌面版，最适合多数 Windows 用户）" -ForegroundColor Cyan
        Write-Host "  [2] 安装 WSL2 (Ubuntu-24.04) + Linux Docker Engine（轻量级、无桌面版授权限制）" -ForegroundColor Cyan
        Write-Host "  [N] 暂不安装并退出脚本" -ForegroundColor DarkGray
        $choice = Read-Host "请选择 [1/2/N]（默认 1）"
        if ([string]::IsNullOrWhiteSpace($choice)) { $choice = "1" }

        if ($choice -eq "1") {
            if (-not $HasWinget) {
                Write-Log "当前系统无 winget，请手动访问 https://www.docker.com/products/docker-desktop/ 下载安装后重试。" "ERROR"
                exit 1
            }
            if (-not (Confirm-Action "确认通过 winget 安装 Docker Desktop (Docker.DockerDesktop)？")) {
                Write-Log "用户取消安装 Docker Desktop，退出部署。" "WARN"
                exit 1
            }
            Write-Log "正在安装 Docker Desktop..." "INFO"
            winget install -e --id Docker.DockerDesktop --accept-package-agreements --accept-source-agreements
            Write-Log "Docker Desktop 安装完成。请先手动启动 Docker Desktop 等待引擎就绪，再重新双击 scripts\windows\deploy.bat。" "WARN"
            exit 0
        } elseif ($choice -eq "2") {
            $distros = Get-WslDistros
            $targetDistro = if ($distros.Count -gt 0) { $distros[0] } else { "Ubuntu-24.04" }
            if ($distros.Count -eq 0) {
                if (-not (Confirm-Action "未检测到 WSL2 发行版，确认执行 'wsl --install -d Ubuntu-24.04' 安装？")) {
                    Write-Log "用户取消安装 WSL2，退出部署。" "WARN"
                    exit 1
                }
                Write-Log "正在安装 WSL2 (Ubuntu-24.04)..." "INFO"
                wsl.exe --install -d Ubuntu-24.04
                Write-Log "WSL2 安装已触发。如系统提示重启电脑，请重启并完成 Ubuntu 初始化后，重新运行 scripts\windows\deploy.bat。" "WARN"
                exit 0
            }
            if (-not (Confirm-Action "确认在 WSL2 ($targetDistro) 内安装 Linux Docker Engine 与 Compose 插件？")) {
                Write-Log "用户取消安装 WSL2 Docker，退出部署。" "WARN"
                exit 1
            }
            Write-Log "正在 WSL2 ($targetDistro) 内安装 Docker Engine..." "INFO"
            wsl.exe -d $targetDistro -u root -- bash -c "curl -fsSL https://get.docker.com | sh && service docker start"
            if (Test-WslDocker -DistroName $targetDistro) {
                $DockerMode = "wsl"
                $ResolvedWslDistro = $targetDistro
                Write-Log "WSL2 ($targetDistro) Docker Engine 安装并启动成功！" "OK"
            } else {
                Write-Log "WSL2 Docker 安装后未能启动，请检查日志并参考 scripts\windows\deploy_windows.md。" "ERROR"
                exit 1
            }
        } else {
            Write-Log "用户跳过 Docker 安装，无法继续部署。" "WARN"
            exit 1
        }
    }
}

# 2.4 验证 docker compose v2 可用
if ($DockerMode) {
    $composeVer = if ($DockerMode -eq "desktop") {
        docker compose version 2>$null
    } else {
        wsl.exe -d $ResolvedWslDistro -u root -- docker compose version 2>$null
    }
    if ($LASTEXITCODE -eq 0) {
        Write-Log "Docker Compose 可用: $composeVer" "OK"
    } else {
        Write-Log "未检测到 'docker compose' v2 插件，请升级 Docker 后重试。" "ERROR"
        $MissingItems += "docker compose v2"
        if (-not $CheckOnly) { exit 1 }
    }
}

# ------------------------------------------------------------------------------
# [3/9] NVIDIA GPU 与容器直通检查
# ------------------------------------------------------------------------------
Write-Log "[3/9] 检查 NVIDIA GPU 与容器 GPU 直通能力..." "STEP"
$HasGpu = $false
$UseCpuMode = [bool]$CpuOnly
if ($CpuOnly) {
    Write-Log "已指定 -CpuOnly，将强制使用纯 CPU 模式 (docker-compose.cpu.yml)" "INFO"
} elseif (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue) {
    $gpuInfo = nvidia-smi.exe --query-gpu=name,memory.total --format=csv,noheader 2>$null
    if ($LASTEXITCODE -eq 0 -and $gpuInfo) {
        $HasGpu = $true
        Write-Log "检测到 NVIDIA 显卡: $($gpuInfo.Trim())" "OK"
    }
}
if (-not $HasGpu -and -not $CpuOnly) {
    $UseCpuMode = $true
    Write-Log "未检测到 NVIDIA 显卡（或未安装驱动）：将自动启用 CPU 兼容模式 (docker-compose.cpu.yml)" "WARN"
} elseif ($HasGpu -and $DockerMode -eq "wsl") {
    $wslGpu = wsl.exe -d $ResolvedWslDistro -u root -- bash -c "command -v nvidia-ctk >/dev/null 2>&1 && echo OK || echo MISSING" 2>$null
    if ($wslGpu -match "OK") {
        Write-Log "WSL2 ($ResolvedWslDistro) 已安装 NVIDIA Container Toolkit（GPU 直通就绪）" "OK"
    } else {
        $UseCpuMode = $true
        Write-Log "WSL2 ($ResolvedWslDistro) 尚未安装 nvidia-ctk，本次将自动回退 CPU 模式 (docker-compose.cpu.yml) 确保顺利启动（后续如需 GPU 加速请参考 deploy_windows.md 第 3 节）" "WARN"
    }
}

# ------------------------------------------------------------------------------
# [4/9] Python 3.10+ 检查（用于本地离线模型下载）
# ------------------------------------------------------------------------------
Write-Log "[4/9] 检查 Python 3.10+ 运行环境..." "STEP"
$PyInfo = Find-WorkingPython
if ($PyInfo) {
    Write-Log "检测到 Python: $($PyInfo.Version) ($($PyInfo.Exe))" "OK"
} else {
    $MissingItems += "Python 3.10+"
    if ($CheckOnly) {
        Write-Log "未检测到 Python 3.10+（仅离线模型下载需要；传入 -SkipModels 可免 Python 运行）" "WARN"
    } elseif ($SkipModels) {
        Write-Log "未检测到 Python，但已指定 -SkipModels，跳过安装。" "INFO"
    } else {
        Write-Log "未检测到 Python 3.10+（用于通过 ModelScope 离线下载 Embedding/Reranker 权重）。" "WARN"
        if ($HasWinget -and (Confirm-Action "确认通过 winget 安装 Python 3.11 (Python.Python.3.11)？选 N 将自动跳过离线下载改用在线拉取")) {
            Write-Log "正在安装 Python 3.11..." "INFO"
            winget install -e --id Python.Python.3.11 --accept-package-agreements --accept-source-agreements
            $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
            $PyInfo = Find-WorkingPython
            if ($PyInfo) {
                Write-Log "Python 安装成功: $($PyInfo.Version)" "OK"
            } else {
                Write-Log "Python 已安装但当前终端 PATH 尚未刷新，本次将改为容器启动时在线拉取模型。" "WARN"
                $SkipModels = $true
            }
        } else {
            Write-Log "跳过 Python 安装，将由 infinity-models 容器启动时通过 HF_ENDPOINT 在线下载模型。" "INFO"
            $SkipModels = $true
        }
    }
}

# ------------------------------------------------------------------------------
# [5/9] 宿主机核心端口占用检查 (6333 / 7997 / 8088 / 8090)
# ------------------------------------------------------------------------------
Write-Log "[5/9] 检查核心服务端口 (6333, 7997, 8088, 8090)..." "STEP"
$PortsToCheck = @(
    @{ Port = 6333; Service = "Qdrant 向量库" },
    @{ Port = 7997; Service = "Infinity 模型推理" },
    @{ Port = 8088; Service = "KB-Server 管理后台与 MCP" },
    @{ Port = 8090; Service = "KB-Agent 智能问答台" }
)
foreach ($item in $PortsToCheck) {
    $inUse = [bool](Get-NetTCPConnection -LocalPort $item.Port -State Listen -ErrorAction SilentlyContinue)
    if (-not $inUse) {
        try {
            $tcp = New-Object System.Net.Sockets.TcpClient
            $ar = $tcp.BeginConnect("127.0.0.1", $item.Port, $null, $null)
            if ($ar.AsyncWaitHandle.WaitOne(150, $false) -and $tcp.Connected) {
                $inUse = $true
            }
            $tcp.Close()
        } catch {}
    }
    if ($inUse) {
        Write-Log "端口 $($item.Port) ($($item.Service)) 当前已被监听（若为本系统已有容器可忽略，否则请先释放端口）" "WARN"
    } else {
        Write-Log "端口 $($item.Port) ($($item.Service)) 空闲" "OK"
    }
}

# CheckOnly 模式在此安全退出
if ($CheckOnly) {
    Write-Host ""
    Write-Log "============================================================" "STEP"
    if ($MissingItems.Count -eq 0) {
        Write-Log "环境检查全部通过！随时可运行 scripts\windows\deploy.bat 开始一键部署。" "OK"
    } else {
        Write-Log "环境检查完成，缺失项: $($MissingItems -join ', ')" "WARN"
        Write-Log "直接运行 scripts\windows\deploy.bat 将在每步安装前向您确认。" "INFO"
    }
    Write-Log "日志已保存: $LogFile" "INFO"
    Write-Log "============================================================" "STEP"
    exit 0
}

# ------------------------------------------------------------------------------
# [6/9] 生成与配置 .env（Local 模式 + 外部 LLM 接入配置）
# ------------------------------------------------------------------------------
Write-Log "[6/9] 检查并生成 .env 配置文件（Local 模式）..." "STEP"
$EnvFile = Join-Path $RepoRoot ".env"
$EnvExample = Join-Path $RepoRoot ".env.example"

if (Test-Path $EnvFile) {
    Write-Log "已存在 .env 文件，保持现有配置不变（如需重新引导请先备份或删除 .env）" "OK"
} else {
    if (-not (Test-Path $EnvExample)) {
        Write-Log "缺少 .env.example 模板文件，无法生成 .env" "ERROR"
        exit 1
    }
    Copy-Item -Path $EnvExample -Destination $EnvFile -Force
    Set-EnvValue -EnvPath $EnvFile -Key "AUTH_MODE" -Value "local"

    Write-Host ""
    Write-Log "开始交互式配置（直接回车将采用括号内默认值，后续均可在 /admin 管理后台随时修改）：" "INFO"

    Write-Host "  可选业务预设: [1] general (通用知识库，默认)  [2] parenting (科学育儿)  [3] tech_docs (技术文档)" -ForegroundColor Cyan
    $presetChoice = Read-Host "  请选择初始知识库预设 [1/2/3]（默认 1）"
    $presetVal = switch ($presetChoice.Trim()) {
        "2" { "parenting" }
        "3" { "tech_docs" }
        default { "general" }
    }
    Set-EnvValue -EnvPath $EnvFile -Key "INIT_PRESET" -Value $presetVal

    $llmUrl = Read-Host "  请输入外部 OpenAI 兼容 LLM API 地址（默认 http://host.docker.internal:8081/v1）"
    if ([string]::IsNullOrWhiteSpace($llmUrl)) {
        $llmUrl = "http://host.docker.internal:8081/v1"
    }
    Set-EnvValue -EnvPath $EnvFile -Key "LLM_BASE_URL" -Value $llmUrl.Trim()

    $llmModel = Read-Host "  请输入 LLM 模型名称（默认 Qwen3-8B-Q4_K_M）"
    if ([string]::IsNullOrWhiteSpace($llmModel)) {
        $llmModel = "Qwen3-8B-Q4_K_M"
    }
    Set-EnvValue -EnvPath $EnvFile -Key "LLM_MODEL_NAME" -Value $llmModel.Trim()

    Write-Log "已生成 .env（AUTH_MODE=local, INIT_PRESET=$presetVal, LLM_BASE_URL=$llmUrl, LLM_MODEL_NAME=$llmModel）" "OK"
}

# 确保基础数据目录存在
foreach ($sub in @("data\qdrant", "data\models", "data\server", "data\agent", "data\raw_docs")) {
    $dir = Join-Path $RepoRoot $sub
    if (-not (Test-Path $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
}

# ------------------------------------------------------------------------------
# [7/9] 离线下载 Embedding + Reranker 模型（--skip-llm，不下载 5GB 本地 LLM）
# ------------------------------------------------------------------------------
Write-Log "[7/9] 检查 Embedding & Reranker 本地模型权重..." "STEP"
$EmbDir = Join-Path $RepoRoot "data\models\embedding\Qwen\Qwen3-Embedding-0.6B"
$RerankDir = Join-Path $RepoRoot "data\models\reranking\BAAI\bge-reranker-v2-m3"

if ((Test-Path $EmbDir) -and (Test-Path $RerankDir)) {
    Write-Log "本地 Embedding 与 Reranker 模型目录均已就绪，跳过下载" "OK"
} elseif ($SkipModels -or (-not $PyInfo)) {
    Write-Log "跳过本地 ModelScope 离线下载（将由 infinity-models 启动时自动从 HF_ENDPOINT 拉取）" "INFO"
} else {
    # 检测 modelscope 是否已安装
    & $PyInfo.Exe -c "import modelscope" 2>$null
    $hasModelScope = ($LASTEXITCODE -eq 0)
    if (-not $hasModelScope) {
        if (Confirm-Action "检测到 Python 尚未安装 modelscope 包（用于国内高速下载 Embedding/Reranker 模型），确认安装？") {
            Write-Log "正在安装 modelscope..." "INFO"
            & $PyInfo.Exe -m pip install -U modelscope 2>&1 | ForEach-Object {
                Add-Content -Path $LogFile -Value $_.ToString() -Encoding UTF8
            }
            $hasModelScope = ($LASTEXITCODE -eq 0)
        }
    }

    if ($hasModelScope) {
        Write-Log "开始下载 Embedding + Reranker 权重（已启用 --skip-llm，跳过大体积 LLM GGUF）..." "INFO"
        $dlScript = Join-Path $RepoRoot "scripts\common\download_models.py"
        & $PyInfo.Exe $dlScript --skip-llm 2>&1 | ForEach-Object {
            $t = $_.ToString()
            Write-Host $t
            Add-Content -Path $LogFile -Value $t -Encoding UTF8
        }
        if ($LASTEXITCODE -eq 0) {
            Write-Log "Embedding & Reranker 模型下载完成" "OK"
        } else {
            Write-Log "离线模型下载未完全成功，容器启动时将自动回退在线拉取" "WARN"
        }
    } else {
        Write-Log "跳过离线下载，容器启动时将自动在线拉取模型" "INFO"
    }
}

# 若离线权重已就绪，自动开启 .env 中的离线模型路径
if ((Test-Path $EmbDir) -and (Test-Path $RerankDir)) {
    Set-EnvValue -EnvPath $EnvFile -Key "INFINITY_EMBEDDING_PATH" -Value "/data/models/embedding/Qwen/Qwen3-Embedding-0.6B"
    Set-EnvValue -EnvPath $EnvFile -Key "INFINITY_RERANKER_PATH" -Value "/data/models/reranking/BAAI/bge-reranker-v2-m3"
    Write-Log "已在 .env 启用本地离线模型挂载路径" "OK"
}

# ------------------------------------------------------------------------------
# [8/9] 构建并启动 4 核心服务容器
# ------------------------------------------------------------------------------
Write-Log "[8/9] 正在通过 Docker Compose 构建并启动 4 个核心服务容器..." "STEP"
$composeCmd = if ($UseCpuMode) {
    Write-Log "运行配置: CPU 兼容模式 (docker-compose.yml + docker-compose.cpu.yml)" "INFO"
    "docker compose -f docker-compose.yml -f docker-compose.cpu.yml up -d --build"
} else {
    Write-Log "运行配置: NVIDIA GPU 加速模式 (docker-compose.yml)" "INFO"
    "docker compose up -d --build"
}
Invoke-DockerCommand -DockerMode $DockerMode -DistroName $ResolvedWslDistro -Command $composeCmd
Write-Log "容器启动命令执行完成" "OK"

# ------------------------------------------------------------------------------
# [9/9] 健康检查与最终访问地址输出
# ------------------------------------------------------------------------------
Write-Log "[9/9] 等待服务健康检查就绪（首次加载 Embedding/Reranker 模型约需 30~90 秒）..." "STEP"
$maxWaitSec = 180
$elapsed = 0
$kbReady = $false
$agentReady = $false

while ($elapsed -lt $maxWaitSec) {
    if (-not $kbReady) {
        try {
            $r1 = Invoke-RestMethod -Uri "http://127.0.0.1:8088/health" -TimeoutSec 3
            if ($r1.status -eq "ok") {
                $kbReady = $true
                Write-Log "KB-Server (:8088) 健康检查通过" "OK"
            }
        } catch {}
    }
    if (-not $agentReady) {
        try {
            $r2 = Invoke-RestMethod -Uri "http://127.0.0.1:8090/health" -TimeoutSec 3
            if ($r2.status -eq "ok") {
                $agentReady = $true
                Write-Log "KB-Agent (:8090) 健康检查通过" "OK"
            }
        } catch {}
    }
    if ($kbReady -and $agentReady) { break }
    Start-Sleep -Seconds 5
    $elapsed += 5
    if (($elapsed % 15) -eq 0) {
        Write-Log "已等待 ${elapsed}s / ${maxWaitSec}s（kb-server=$kbReady, kb-agent=$agentReady）..." "INFO"
    }
}

Write-Host ""
Write-Log "============================================================" "STEP"
if ($kbReady -and $agentReady) {
    Write-Log "  General-KB 部署成功！（Local 模式）" "OK"
} else {
    Write-Log "  容器已启动，但部分服务仍在初始化模型中（可稍后刷新浏览器或查看 docker compose logs）" "WARN"
}
Write-Log "------------------------------------------------------------" "STEP"
Write-Log "  智能问答台 (/chat) : http://localhost:8090/" "OK"
Write-Log "  管理控制台 (/admin): http://localhost:8088/admin" "OK"
Write-Log "  MCP SSE 接入点     : http://localhost:8088/mcp/sse" "OK"
Write-Log "  默认管理员账号     : willis / 123456（请及时在管理后台修改）" "INFO"
Write-Log "  LLM 配置提示       : 如尚未启动外部 LLM 服务，可在 /admin -> 模型与推理配置 中随时切换" "INFO"
Write-Log "  日常启停脚本       : scripts\windows\start.bat / stop.bat" "INFO"
Write-Log "  局域网访问放行     : scripts\windows\enable_lan_access.bat" "INFO"
Write-Log "  完整部署日志       : $LogFile" "INFO"
Write-Log "============================================================" "STEP"
