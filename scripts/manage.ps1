<#
.SYNOPSIS
    General-KB Windows 统一运维入口脚本（导航菜单 + 命令行直达）
.DESCRIPTION
    将首次一键部署、服务启动、停止、重启、重建、状态查看、环境预检与认证模式切换
    统一收敛至单一入口。双击 start.bat 进入交互式导航菜单，也支持传入 -Action 直达。
    自动兼容 Docker Desktop 与 WSL2 Linux Docker Engine，以及 NVIDIA GPU / 纯 CPU 模式。
.PARAMETER Action
    可选操作：menu（默认导航菜单）| deploy | start | stop | restart | rebuild | status | check | auth-mode | llm-config
.PARAMETER SkipModels
    仅 deploy 生效：跳过 ModelScope 离线下载（改为容器启动时在线拉取）。
.PARAMETER CpuOnly
    强制纯 CPU 模式（启用 docker-compose.cpu.yml，不请求 NVIDIA GPU）。
.PARAMETER WslDistro
    指定 WSL2 发行版名称（留空则自动探测）。
.PARAMETER AutoApprove
    非交互模式：自动确认依赖安装提示。
#>
param(
    [ValidateSet("menu", "deploy", "start", "stop", "restart", "rebuild", "status", "check", "auth-mode", "llm-config")]
    [string]$Action = "menu",
    [switch]$SkipModels,
    [switch]$CpuOnly,
    [string]$WslDistro = "",
    [switch]$AutoApprove
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:WSL_UTF8 = "1"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$LogDir = Join-Path $RepoRoot "logs"
if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}
$Timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
$LogFile = Join-Path $LogDir "manage-$Timestamp.log"

# ==============================================================================
# 通用工具函数
# ==============================================================================
function Write-Log {
    param(
        [string]$Message,
        [ValidateSet("INFO", "OK", "WARN", "ERROR", "STEP")]
        [string]$Level = "INFO"
    )
    $now = Get-Date -Format "HH:mm:ss"
    $padLevel = $Level.PadRight(5)
    $line = "[$now] [$padLevel] $Message"
    Add-Content -Path $LogFile -Value $line -Encoding UTF8

    $levelColor = switch ($Level) {
        "OK"    { "Green" }
        "WARN"  { "Yellow" }
        "ERROR" { "Red" }
        "STEP"  { "Cyan" }
        default { "DarkCyan" }
    }
    $msgColor = switch ($Level) {
        "WARN"  { "Yellow" }
        "ERROR" { "Red" }
        "STEP"  { "Cyan" }
        "OK"    { "White" }
        default { "Gray" }
    }
    Write-Host "[$now] " -NoNewline -ForegroundColor DarkGray
    Write-Host "[$padLevel] " -NoNewline -ForegroundColor $levelColor
    Write-Host $Message -ForegroundColor $msgColor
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
    if ([string]::IsNullOrWhiteSpace($ans)) { return $DefaultYes }
    return ($ans.Trim().ToLower() -in @("y", "yes"))
}

function Convert-ToWslPath {
    param([string]$WinPath)
    $drive = $WinPath.Substring(0, 1).ToLower()
    $rest = $WinPath.Substring(2).Replace("\", "/")
    return "/mnt/$drive$rest"
}

function Get-WslDistros {
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { return @() }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        # 先检测 wsl 是否真正安装了发行版（未安装 WSL 时 wsl.exe 占位桩会打印帮助文档）
        $raw = & wsl.exe -l -q 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $raw) { return @() }
        $list = @()
        foreach ($item in $raw) {
            $clean = ($item -replace "`0", "").Trim()
            # 合法发行版名仅含字母/数字/点/下划线/横线，彻底过滤掉 wsl.exe 帮助或报错文本
            if ($clean -match "^[A-Za-z0-9][A-Za-z0-9._-]{0,40}$" -and $clean -notmatch "^docker-desktop") {
                $list += $clean
            }
        }
        return $list
    } catch {
        return @()
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

function Test-WslDocker {
    param([string]$DistroName)
    if ([string]::IsNullOrWhiteSpace($DistroName)) { return $false }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        # 使用显式哨兵输出校验，防止未初始化的 wsl.exe 占位桩打印帮助并返回 ExitCode=0 误判
        $probe = (& wsl.exe -d $DistroName -u root -- bash -c "command -v docker >/dev/null 2>&1 && (docker info >/dev/null 2>&1 || ((systemctl start docker >/dev/null 2>&1 || service docker start >/dev/null 2>&1) && sleep 2 && docker info >/dev/null 2>&1)) && echo __WSL_DOCKER_OK__" 2>$null) -join "`n"
        return ($LASTEXITCODE -eq 0 -and $probe -match "__WSL_DOCKER_OK__")
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

function Test-WindowsRebootPending {
    try {
        return (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending')
    } catch {
        return $false
    }
}

function Get-WslVirtualizationStatus {
    $info = @{
        HasWslExe           = [bool](Get-Command wsl.exe -ErrorAction SilentlyContinue)
        StatusText          = ""
        VirtualizationError = $false
        CbsRebootPending    = (Test-WindowsRebootPending)
        BiosVirtEnabled     = $null
    }
    try {
        $cpu = Get-CimInstance -ClassName Win32_Processor -ErrorAction Stop | Select-Object -First 1
        if ($null -ne $cpu -and $null -ne $cpu.VirtualizationFirmwareEnabled) {
            $info.BiosVirtEnabled = [bool]$cpu.VirtualizationFirmwareEnabled
        }
    } catch {}

    if (-not $info.HasWslExe) { return $info }

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $env:WSL_UTF8 = "1"
        $raw = & wsl.exe --status 2>&1
        $text = (($raw | ForEach-Object { ($_.ToString() -replace "`0", "") }) -join "`n").Trim()
        $info.StatusText = $text
        if ($text -match "未启用虚拟化|WSL2\s*无法启动|enablevirtualization|virtualization\s+is\s+not\s+enabled|WSL2\s+is\s+not\s+supported|Please enable the Virtual Machine Platform") {
            $info.VirtualizationError = $true
        }
    } catch {
        $info.StatusText = $_.Exception.Message
    } finally {
        $ErrorActionPreference = $prevEap
    }
    return $info
}

function Test-WslDistroReady {
    param([string]$DistroName)
    $res = @{
        Ready  = $false
        Output = ""
    }
    if ([string]::IsNullOrWhiteSpace($DistroName)) { return $res }
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { return $res }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $env:WSL_UTF8 = "1"
        $raw = & wsl.exe -d $DistroName -u root -- sh -c "echo __WSL_DISTRO_READY__" 2>&1
        $text = (($raw | ForEach-Object { ($_.ToString() -replace "`0", "") }) -join "`n").Trim()
        $res.Output = $text
        $res.Ready = ($LASTEXITCODE -eq 0 -and $text -match "__WSL_DISTRO_READY__")
    } catch {
        $res.Output = $_.Exception.Message
    } finally {
        $ErrorActionPreference = $prevEap
    }
    return $res
}

function Test-WslSupportsNoLaunch {
    if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) { return $false }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $env:WSL_UTF8 = "1"
        $helpText = ((& wsl.exe --help 2>&1 | ForEach-Object { ($_.ToString() -replace "`0", "") }) -join "`n")
        return ($helpText -match "--no-launch")
    } catch {
        return $false
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

function Find-DockerDesktopExe {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\Docker Desktop.exe"),
        (Join-Path $env:LOCALAPPDATA "Programs\Docker\Docker\Docker Desktop.exe"),
        "C:\Program Files\Docker\Docker\Docker Desktop.exe",
        (Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe")
    )
    foreach ($p in $candidates) {
        if (-not [string]::IsNullOrWhiteSpace($p) -and (Test-Path $p)) {
            return $p
        }
    }
    return $null
}

function Add-DockerBinToSessionPath {
    $ddExe = Find-DockerDesktopExe
    $extraBins = @()
    if ($ddExe) {
        $ddDir = Split-Path -Parent $ddExe
        $binDir = Join-Path $ddDir "resources\bin"
        if (Test-Path $binDir) { $extraBins += $binDir }
    }
    $extraBins += @(
        (Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\resources\bin"),
        "C:\Program Files\Docker\Docker\resources\bin"
    )
    foreach ($b in $extraBins) {
        if ((Test-Path $b) -and ($env:Path -notlike "*$b*")) {
            $env:Path = "$b;$env:Path"
        }
    }
}

function Resolve-DockerContext {
    Add-DockerBinToSessionPath
    $ctx = @{
        Mode       = ""
        WslDistro  = $WslDistro
        HasGpu     = $false
        UseCpuMode = [bool]$CpuOnly
        Version    = ""
    }

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        # 1. 优先宿主机 Docker Desktop
        if (Get-Command docker.exe -ErrorAction SilentlyContinue) {
            & docker.exe info *> $null
            if ($LASTEXITCODE -eq 0) {
                $ctx.Mode = "desktop"
                $ctx.Version = ((& docker.exe --version 2>$null) -join " ").Trim()
            }
        }

        # 2. 回退 WSL2 Linux Docker Engine
        if (-not $ctx.Mode) {
            $distros = Get-WslDistros
            $candidates = if ($ctx.WslDistro) { @($ctx.WslDistro) } else { $distros }
            foreach ($d in $candidates) {
                if (Test-WslDocker -DistroName $d) {
                    $ctx.Mode = "wsl"
                    $ctx.WslDistro = $d
                    $ctx.Version = ((& wsl.exe -d $d -u root -- docker --version 2>$null) -join " ").Trim()
                    break
                }
            }
        }

        # 3. GPU / CPU 模式自动判定
        if (-not $CpuOnly -and (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue)) {
            $gpuInfo = (& nvidia-smi.exe --query-gpu=name,memory.total --format=csv,noheader 2>$null) -join " "
            if ($LASTEXITCODE -eq 0 -and $gpuInfo) {
                $ctx.HasGpu = $true
            }
        }
        if (-not $ctx.HasGpu) {
            $ctx.UseCpuMode = $true
        } elseif ($ctx.Mode -eq "wsl") {
            $wslCtk = (& wsl.exe -d $ctx.WslDistro -u root -- bash -c "command -v nvidia-ctk >/dev/null 2>&1 && echo OK || echo MISSING" 2>$null) -join " "
            if ($wslCtk -notmatch "OK") {
                $ctx.UseCpuMode = $true
            }
        }
    } finally {
        $ErrorActionPreference = $prevEap
    }

    return $ctx
}

function Get-ComposePrefix {
    param([hashtable]$Ctx)
    if ($Ctx.UseCpuMode) {
        return "docker compose -f docker-compose.yml -f docker-compose.cpu.yml"
    }
    return "docker compose"
}

function Invoke-DockerCommand {
    param(
        [hashtable]$Ctx,
        [string]$Command
    )
    if (-not $Ctx.Mode) {
        throw "未检测到可用的 Docker 运行环境，请先执行「首次一键部署」安装并配置 Docker。"
    }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    $env:COMPOSE_ANSI = "never"
    $env:BUILDKIT_PROGRESS = "plain"

    # 对非 TTY 模式下 Docker Compose 的高频层进度心跳做去重与节流，避免同一层 ID 疯狂刷屏
    $layerLastText = @{}
    $layerLastTick = @{}
    $writeFilteredLine = {
        param([string]$RawItem)
        foreach ($subLine in ($RawItem -split "`r?`n")) {
            $clean = ($subLine -replace "\x1b\[[0-9;]*[a-zA-Z]", "").TrimEnd("`r")
            $trimmed = $clean.Trim()
            if ($trimmed.Length -eq 0) { continue }

            if ($trimmed -match "^([0-9a-f]{12})\s+(Waiting|Pulling fs layer|Downloading|Extracting|Verifying Checksum)\b") {
                $layerId = $Matches[1]
                $stage = $Matches[2]
                # 文本完全一致的重复心跳直接丢弃
                if ($layerLastText.ContainsKey($layerId) -and $layerLastText[$layerId] -eq $trimmed) {
                    continue
                }
                $nowTick = [Environment]::TickCount
                # Downloading / Extracting 进度变化时，同一层最多每 2 秒输出一条
                if (($stage -eq "Downloading" -or $stage -eq "Extracting") -and $layerLastTick.ContainsKey($layerId)) {
                    $elapsedMs = $nowTick - $layerLastTick[$layerId]
                    if ($elapsedMs -ge 0 -and $elapsedMs -lt 2000) {
                        continue
                    }
                }
                $layerLastText[$layerId] = $trimmed
                $layerLastTick[$layerId] = $nowTick
            }

            [Console]::Write("`r$clean`r`n")
            Add-Content -Path $LogFile -Value $clean -Encoding UTF8
        }
    }

    try {
        if ($Ctx.Mode -eq "desktop") {
            Write-Log "执行宿主机命令: $Command" "INFO"
            Push-Location $RepoRoot
            try {
                Invoke-Expression $Command 2>&1 | ForEach-Object { & $writeFilteredLine $_.ToString() }
                if ($LASTEXITCODE -ne 0) {
                    throw "Docker 命令执行失败 (ExitCode=$LASTEXITCODE): $Command"
                }
            } finally {
                Pop-Location
            }
        } else {
            $wslRepo = Convert-ToWslPath $RepoRoot
            $bashCmd = "cd '$wslRepo' && COMPOSE_ANSI=never BUILDKIT_PROGRESS=plain $Command"
            Write-Log "执行 WSL2 ($($Ctx.WslDistro)) 命令: $Command" "INFO"
            & wsl.exe -d $Ctx.WslDistro -u root -- bash -c $bashCmd 2>&1 | ForEach-Object { & $writeFilteredLine $_.ToString() }
            if ($LASTEXITCODE -ne 0) {
                throw "WSL2 Docker 命令执行失败 (ExitCode=$LASTEXITCODE): $Command"
            }
        }
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

function Find-WorkingPython {
    foreach ($candidate in @("python", "python3")) {
        $cmd = Get-Command $candidate -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        if ($cmd.Source -like "*WindowsApps*") { continue }
        try {
            $verOut = & $cmd.Source --version 2>&1
            if ($LASTEXITCODE -eq 0 -and $verOut -match "Python\s+(\d+)\.(\d+)") {
                if ([int]$Matches[1] -ge 3 -and [int]$Matches[2] -ge 10) {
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
    if (-not $replaced) { $newLines += "$Key=$Value" }
    [System.IO.File]::WriteAllLines($EnvPath, $newLines, [System.Text.UTF8Encoding]::new($false))
}

function Get-EnvValue {
    param(
        [string]$EnvPath,
        [string]$Key,
        [string]$Default = ""
    )
    if (-not (Test-Path $EnvPath)) { return $Default }
    $line = Get-Content -Path $EnvPath -Encoding UTF8 |
        Where-Object { $_ -match "^\s*$([regex]::Escape($Key))\s*=" } |
        Select-Object -First 1
    if ($line -and $line -match "=\s*(.*)$") {
        $val = ($Matches[1] -replace "\s+#.*$", "").Trim()
        if ($val) { return $val }
    }
    return $Default
}

function New-RandomSecret {
    $bytes = New-Object byte[] 24
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $rng.Dispose()
    return ([System.BitConverter]::ToString($bytes) -replace "-", "").ToLower()
}

function Test-ExternalLlm {
    param(
        [string]$BaseUrl = "",
        [string]$ApiKey = ""
    )
    $llmBase = "$BaseUrl".Trim()
    $llmKey = "$ApiKey".Trim()

    # 1. 若调用方未显式传入，优先查运行中的 kb-server，其次直接读本地 app_config.db（不依赖 8088 启动）
    if ([string]::IsNullOrWhiteSpace($llmBase)) {
        try {
            $rt = Invoke-RestMethod -Uri "http://127.0.0.1:8088/api/config/runtime" -TimeoutSec 3
            if ($rt.config -and $rt.config.llm) {
                if ($rt.config.llm.base_url) { $llmBase = [string]$rt.config.llm.base_url }
                if ($rt.config.llm.api_key)  { $llmKey = [string]$rt.config.llm.api_key }
            }
        } catch {}
    }

    if ([string]::IsNullOrWhiteSpace($llmBase)) {
        $cfgDb = Join-Path $RepoRoot "data\server\app_config.db"
        $py = Find-WorkingPython
        if ((Test-Path $cfgDb) -and $py) {
            try {
                $prevEap = $ErrorActionPreference
                $ErrorActionPreference = "Continue"
                $jsonOut = (& $py.Exe -c "import json,sqlite3,sys; c=sqlite3.connect(sys.argv[1]); r=c.execute('SELECT config_json FROM app_config_state WHERE id=1').fetchone(); c.close(); d=json.loads(r[0]).get('llm',{}) if r else {}; print(json.dumps({'u':d.get('base_url',''),'k':d.get('api_key','')}))" $cfgDb 2>$null | Out-String).Trim()
                $ErrorActionPreference = $prevEap
                if (-not [string]::IsNullOrWhiteSpace($jsonOut)) {
                    $parsed = $jsonOut | ConvertFrom-Json
                    if ($parsed.u) { $llmBase = [string]$parsed.u }
                    if ($parsed.k) { $llmKey = [string]$parsed.k }
                }
            } catch {}
        }
    }

    if ([string]::IsNullOrWhiteSpace($llmBase)) {
        $llmBase = "http://host.docker.internal:8081/v1"
    }

    $probeBase = ($llmBase -replace "host\.docker\.internal", "127.0.0.1").TrimEnd("/")
    $headers = @{}
    if (-not [string]::IsNullOrWhiteSpace($llmKey)) {
        $headers["Authorization"] = "Bearer $llmKey"
    }
    try {
        $null = Invoke-WebRequest -Uri "$probeBase/models" -Headers $headers -TimeoutSec 5 -UseBasicParsing
        Write-Log "外部 LLM 接口连通正常: $llmBase" "OK"
    } catch {
        Write-Log "外部 LLM 接口暂未连通 ($llmBase)：如使用本地 LLM 请先启动服务，或在 /admin -> 模型与检索设置 中检查地址与 API Key" "WARN"
    }
}

function Test-PortInUse {
    param([int]$Port)
    if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) {
        return $true
    }
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $ar = $tcp.BeginConnect("127.0.0.1", $Port, $null, $null)
        $connected = ($ar.AsyncWaitHandle.WaitOne(150, $false) -and $tcp.Connected)
        $tcp.Close()
        return $connected
    } catch {
        return $false
    }
}

function Show-AccessUrls {
    Write-Log "------------------------------------------------------------" "STEP"
    Write-Log "  智能问答台 (/chat) : http://localhost:8090/" "OK"
    Write-Log "  管理控制台 (/admin): http://localhost:8088/admin" "OK"
    Write-Log "  MCP SSE 接入点     : http://localhost:8088/mcp/sse" "OK"
    Write-Log "  默认管理员账号     : willis / 123456（请及时在管理后台修改）" "INFO"
    Write-Log "  完整日志文件       : $LogFile" "INFO"
    Write-Log "------------------------------------------------------------" "STEP"
}

function Wait-ServicesHealthy {
    param([int]$MaxWaitSec = 180)
    Write-Log "等待服务健康检查就绪（首次加载模型约需 30~90 秒）..." "STEP"
    $elapsed = 0
    $infReady = $false
    $kbReady = $false
    $agentReady = $false

    while ($elapsed -lt $MaxWaitSec) {
        if (-not $infReady) {
            try {
                $r0 = Invoke-WebRequest -Uri "http://127.0.0.1:7997/health" -TimeoutSec 3 -UseBasicParsing
                if ($r0.StatusCode -eq 200) {
                    $infReady = $true
                    Write-Log "Infinity 模型服务 (:7997) 健康检查通过" "OK"
                }
            } catch {}
        }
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
        if ($infReady -and $kbReady -and $agentReady) { return $true }
        Start-Sleep -Seconds 5
        $elapsed += 5
        if (($elapsed % 15) -eq 0) {
            Write-Log "已等待 ${elapsed}s / ${MaxWaitSec}s（infinity=$infReady, kb-server=$kbReady, kb-agent=$agentReady）..." "INFO"
        }
    }
    return $false
}

function Invoke-ResumableDownload {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$DestPath,
        [long]$MinBytes = 1048576,
        [string]$Label = "安装包",
        [int]$MaxAutoRetries = 10
    )
    $parent = Split-Path -Parent $DestPath
    if (-not (Test-Path $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }

    if ((Test-Path $DestPath) -and ((Get-Item $DestPath).Length -ge $MinBytes)) {
        $mb = [math]::Round((Get-Item $DestPath).Length / 1MB, 1)
        Write-Log "检测到本地已缓存 ${Label} (${mb} MB): $DestPath，跳过下载" "OK"
        return $true
    }

    $partPath = "$DestPath.part"
    $hasCurl = [bool](Get-Command curl.exe -ErrorAction SilentlyContinue)
    if (-not $hasCurl) {
        Write-Log "未找到系统 curl.exe，回退使用 Invoke-WebRequest 下载 ${Label}..." "WARN"
        for ($attempt = 1; $attempt -le $MaxAutoRetries; $attempt++) {
            try {
                Invoke-WebRequest -Uri $Url -OutFile $partPath -UseBasicParsing
                if ((Test-Path $partPath) -and ((Get-Item $partPath).Length -ge $MinBytes)) {
                    Move-Item -Path $partPath -Destination $DestPath -Force
                    return $true
                }
            } catch {
                Write-Log "下载 ${Label} 失败 (第 $attempt/$MaxAutoRetries 次): $($_.Exception.Message)" "WARN"
            }
            if ($attempt -lt $MaxAutoRetries) { Start-Sleep -Seconds 3 }
        }
        Write-Log "${Label} 连续尝试 $MaxAutoRetries 次仍失败。" "ERROR"
        return $false
    }

    if (Test-Path $partPath) {
        $partMb = [math]::Round((Get-Item $partPath).Length / 1MB, 1)
        Write-Log "检测到未完成缓存 (${partMb} MB)，将自动断点续传 ${Label}（中断自动重试最多 $MaxAutoRetries 次）..." "INFO"
    } else {
        Write-Log "正在直连下载 ${Label}（支持断点续传，中断自动重试最多 $MaxAutoRetries 次）..." "INFO"
    }

    $cExit = 1
    for ($attempt = 1; $attempt -le $MaxAutoRetries; $attempt++) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & curl.exe -fL -C - --connect-timeout 20 --speed-time 30 --speed-limit 1024 --progress-bar -o $partPath $Url
        $cExit = $LASTEXITCODE
        if ($cExit -eq 33) {
            # HTTP 416 / Range 异常：清理损坏 .part
            Remove-Item -Path $partPath -Force -ErrorAction SilentlyContinue
        }
        $ErrorActionPreference = $prevEap

        if ($cExit -eq 0 -and (Test-Path $partPath) -and ((Get-Item $partPath).Length -ge $MinBytes)) {
            Move-Item -Path $partPath -Destination $DestPath -Force
            $mb = [math]::Round((Get-Item $DestPath).Length / 1MB, 1)
            Write-Log "${Label} 下载完成 (${mb} MB) -> $DestPath" "OK"
            return $true
        }

        $curMb = if (Test-Path $partPath) { [math]::Round((Get-Item $partPath).Length / 1MB, 1) } else { 0 }
        if ($attempt -lt $MaxAutoRetries) {
            Write-Log "${Label} 下载中断 (ExitCode=$cExit，已缓存 ${curMb} MB)，3 秒后自动断点续传 (第 $attempt/$MaxAutoRetries 次)..." "WARN"
            Start-Sleep -Seconds 3
        } else {
            Write-Log "${Label} 已连续自动重试 $MaxAutoRetries 次仍未完成 (ExitCode=$cExit，已保留 ${curMb} MB 断点缓存)。" "ERROR"
        }
    }
    return $false
}

function Ensure-WslVirtualMachineFeatures {
    param([switch]$CheckOnly)
    # Windows 10/11 运行 Docker Desktop (WSL2 后端) 与新版 WSL2 真正强依赖的是 VirtualMachinePlatform；
    # Microsoft-Windows-Subsystem-Linux 仅 WSL1 需要，不应作为硬拦截导致已开 VirtualMachinePlatform 的 Win11 重复重启。
    $required = @("VirtualMachinePlatform")
    $missing = @()
    try {
        $features = Get-CimInstance -ClassName Win32_OptionalFeature -Filter "Name='VirtualMachinePlatform'" -ErrorAction Stop
        $stateMap = @{}
        foreach ($f in $features) { $stateMap[$f.Name] = $f.InstallState }
        foreach ($name in $required) {
            if (-not $stateMap.ContainsKey($name) -or $stateMap[$name] -ne 1) {
                $missing += $name
            }
        }
    } catch {
        # 无法读取 WMI 可选功能状态时不阻断主流程
        return $true
    }

    if ($missing.Count -eq 0) {
        $wslVirt = Get-WslVirtualizationStatus
        if ($wslVirt.VirtualizationError) {
            if ($wslVirt.CbsRebootPending) {
                Write-Log "检测到 Windows 虚拟化组件 (VirtualMachinePlatform) 已开启，但尚未重启生效（系统存在待重启的系统组件变更）！" "WARN"
                Write-Log "必须先重启 Windows 电脑，WSL2 / Ubuntu / Docker 才能正常运行。请保存当前工作，重启后再运行 start.bat！" "WARN"
                if (-not $CheckOnly -and -not $AutoApprove) {
                    if (Confirm-Action "是否现在立即重启电脑？（选 N 稍后手动重启）" -DefaultYes $false) {
                        Restart-Computer
                    }
                }
                return $false
            }
            if ($wslVirt.BiosVirtEnabled -eq $false) {
                Write-Log "检测到 VirtualMachinePlatform 已启用，但主板 BIOS 硬件虚拟化 (Intel VT-x / AMD SVM) 未开启，WSL2 无法启动！" "ERROR"
                Write-Log "请重启进入主板 BIOS 开启虚拟化 (SVM / VT-x / Virtualization Technology) 后再运行 start.bat。" "WARN"
                return $false
            }
            $summaryLine = (($wslVirt.StatusText -split "`r?`n" | Where-Object { $_.Trim().Length -gt 0 }) | Select-Object -First 2) -join " | "
            Write-Log "检测到 VirtualMachinePlatform 已标记启用，但 WSL2 仍报告虚拟化未就绪：$summaryLine" "WARN"
            Write-Log "请先重启电脑使虚拟化生效；若重启后仍报错，请检查 BIOS 虚拟化设置或以管理员执行 wsl --install --no-distribution。" "WARN"
            if (-not $CheckOnly -and -not $AutoApprove) {
                if (Confirm-Action "是否现在立即重启电脑？（选 N 稍后手动重启）" -DefaultYes $false) {
                    Restart-Computer
                }
            }
            return $false
        }
        Write-Log "Windows 虚拟化组件与 WSL2 运行环境已就绪 (VirtualMachinePlatform)" "OK"
        return $true
    }

    Write-Log "检测到 Windows 尚未启用必备虚拟化组件: $($missing -join ', ')（Docker Desktop 与 WSL2 均强依赖此组件）" "WARN"
    if ($CheckOnly) {
        return $false
    }

    if (-not (Confirm-Action "确认自动以管理员权限开启 $($missing -join ' + ')？（开启后需重启一次 Windows 生效）")) {
        Write-Log "用户取消开启虚拟化组件。未启用 VirtualMachinePlatform 时 Docker Desktop / WSL2 将无法启动。" "WARN"
        return $false
    }

    Write-Log "正在开启 Windows 虚拟化组件（请留意 UAC 管理员提权弹窗，约需 10~30 秒）..." "INFO"
    $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    $dismParts = foreach ($m in $missing) { "dism.exe /online /enable-feature /featurename:$m /all /norestart" }
    $enableCmd = ($dismParts -join " ; ")

    $exitCode = 1
    try {
        if ($isAdmin) {
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            foreach ($m in $missing) {
                & dism.exe /online /enable-feature "/featurename:$m" /all /norestart
                $exitCode = $LASTEXITCODE
                if ($exitCode -ne 0 -and $exitCode -ne 3010) { break }
            }
            $ErrorActionPreference = $prevEap
        } else {
            $psCmd = "`$ec=0; " + (($missing | ForEach-Object { "dism.exe /online /enable-feature /featurename:$_ /all /norestart; if (`$LASTEXITCODE -ne 0 -and `$LASTEXITCODE -ne 3010) { `$ec=`$LASTEXITCODE }" }) -join "; ") + "; exit `$ec"
            $proc = Start-Process -FilePath "powershell.exe" -Verb RunAs -Wait -PassThru -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $psCmd
            $exitCode = $proc.ExitCode
        }
    } catch {
        Write-Log "提权开启 Windows 虚拟化组件失败（可能取消了 UAC 弹窗）: $($_.Exception.Message)" "ERROR"
        Write-Log "也可手动以管理员身份打开 PowerShell 执行: Enable-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform" "INFO"
        return $false
    }

    if ($exitCode -eq 0 -or $exitCode -eq 3010) {
        Write-Log "Windows 虚拟化组件 ($($missing -join ', ')) 已开启！" "OK"
        Write-Log "必须重启 Windows 电脑才能生效（仅重启 Docker Desktop 无效）。请保存当前工作，重启后再运行 start.bat！" "WARN"
        if (-not $AutoApprove) {
            if (Confirm-Action "是否现在立即重启电脑？（选 N 稍后手动重启）" -DefaultYes $false) {
                Restart-Computer
            }
        }
        return $false
    }

    Write-Log "开启 Windows 虚拟化组件未成功 (ExitCode=$exitCode)。请确认主板 BIOS 已开启虚拟化 (VT-x/SVM)，或手动在管理员 PowerShell 中执行 Enable-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform。" "ERROR"
    return $false
}

function Ensure-DockerRegistryMirrors {
    param(
        [Parameter(Mandatory = $true)][ValidateSet("desktop", "wsl")][string]$Mode,
        [string]$WslDistro = "",
        [switch]$PreStart,
        [switch]$CheckOnly
    )
    $defaultMirrors = @(
        "https://docker.m.daocloud.io",
        "https://docker.1ms.run"
    )
    $defaultInsecure = @("docker.1ms.run")

    if ($Mode -eq "desktop") {
        $dockerDir = Join-Path $env:USERPROFILE ".docker"
        $djPath = Join-Path $dockerDir "daemon.json"
        $cfg = [ordered]@{}
        if (Test-Path $djPath) {
            try {
                $raw = Get-Content -Path $djPath -Raw -Encoding UTF8
                if (-not [string]::IsNullOrWhiteSpace($raw)) {
                    $parsed = $raw | ConvertFrom-Json
                    foreach ($prop in $parsed.PSObject.Properties) {
                        $cfg[$prop.Name] = $prop.Value
                    }
                }
            } catch {
                Write-Log "解析现有 $djPath 失败，将跳过自动修改以免覆盖原配置: $($_.Exception.Message)" "WARN"
                return
            }
        }

        if ($cfg.Contains("registry-mirrors") -and $cfg["registry-mirrors"] -and (@($cfg["registry-mirrors"]).Count -gt 0)) {
            Write-Log "Docker Desktop 国内镜像源已配置 ($(@($cfg['registry-mirrors']).Count) 个)" "OK"
            return
        }
        if ($CheckOnly) {
            Write-Log "Docker Desktop 尚未配置国内镜像源（执行一键部署时将自动写入）" "WARN"
            return
        }

        if (-not (Test-Path $dockerDir)) { New-Item -ItemType Directory -Path $dockerDir -Force | Out-Null }
        $cfg["registry-mirrors"] = $defaultMirrors
        $existingInsecure = if ($cfg.Contains("insecure-registries") -and $cfg["insecure-registries"]) { @($cfg["insecure-registries"]) } else { @() }
        foreach ($ir in $defaultInsecure) {
            if ($existingInsecure -notcontains $ir) { $existingInsecure += $ir }
        }
        $cfg["insecure-registries"] = @($existingInsecure)

        $jsonText = ($cfg | ConvertTo-Json -Depth 10) + "`n"
        # Docker daemon.json 必须使用无 BOM UTF-8，否则 Go JSON 解析器会报错
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($djPath, $jsonText, $utf8NoBom)

        if ($PreStart) {
            Write-Log "已预先写入 Docker Desktop 国内镜像源 ($($defaultMirrors.Count) 个) -> $djPath" "OK"
        } else {
            Write-Log "已写入 Docker Desktop 国内镜像源 ($($defaultMirrors.Count) 个) -> $djPath" "OK"
            Write-Log "必须重启 Docker Desktop 后新镜像源才会生效（否则后续拉取镜像仍会超时）！" "WARN"
            if (-not $AutoApprove) {
                Write-Host "  操作步骤：右键右下角任务栏 Docker 鲸鱼图标 -> 点击 [Restart Docker Desktop]" -ForegroundColor Yellow
                while ($true) {
                    [void](Read-Host "  请重启 Docker Desktop，待其恢复就绪后按回车继续")
                    $prevEap = $ErrorActionPreference
                    $ErrorActionPreference = "Continue"
                    & docker info *> $null
                    $ready = ($LASTEXITCODE -eq 0)
                    $ErrorActionPreference = $prevEap
                    if ($ready) {
                        Write-Log "Docker Desktop 引擎已就绪，继续部署。" "OK"
                        break
                    }
                    Write-Log "Docker Desktop 引擎仍在重启中，请稍等几秒待图标稳定后再按回车..." "WARN"
                }
            }
        }
        return
    }

    if ($Mode -eq "wsl" -and -not [string]::IsNullOrWhiteSpace($WslDistro)) {
        $checkFlag = if ($CheckOnly) { "1" } else { "0" }
        $pyCode = @'
import json, os, sys
p = "/etc/docker/daemon.json"
check_only = sys.argv[1] == "1"
mirrors = ["https://docker.m.daocloud.io", "https://docker.1ms.run"]
insecure = ["docker.1ms.run"]
data = {}
if os.path.exists(p):
    try:
        with open(p, "r", encoding="utf-8") as f:
            txt = f.read().strip()
            if txt:
                data = json.loads(txt)
    except Exception as e:
        print(f"PARSE_ERR:{e}")
        sys.exit(0)
existing = data.get("registry-mirrors")
if isinstance(existing, list) and len(existing) > 0:
    print(f"ALREADY_SET:{len(existing)}")
    sys.exit(0)
if check_only:
    print("NOT_SET")
    sys.exit(0)
data["registry-mirrors"] = mirrors
cur_insec = data.get("insecure-registries") if isinstance(data.get("insecure-registries"), list) else []
for x in insecure:
    if x not in cur_insec:
        cur_insec.append(x)
data["insecure-registries"] = cur_insec
os.makedirs("/etc/docker", exist_ok=True)
with open(p, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2, ensure_ascii=False)
    f.write("\n")
print("UPDATED")
'@
        $pyB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($pyCode))
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $env:WSL_UTF8 = "1"
        $out = (& wsl.exe -d $WslDistro -u root -- bash -c "echo '$pyB64' | base64 -d | python3 - $checkFlag" 2>$null | Out-String).Trim()
        $wExit = $LASTEXITCODE
        $ErrorActionPreference = $prevEap

        if ($wExit -ne 0) {
            Write-Log "检查 WSL2 ($WslDistro) Docker 镜像源失败（已跳过，不影响继续部署）。" "WARN"
            return
        }
        if ($out -match "^ALREADY_SET:(\d+)") {
            Write-Log "WSL2 ($WslDistro) Docker 国内镜像源已配置 ($($Matches[1]) 个)" "OK"
        } elseif ($out -eq "NOT_SET") {
            Write-Log "WSL2 ($WslDistro) Docker 尚未配置国内镜像源（执行一键部署时将自动写入）" "WARN"
        } elseif ($out -eq "UPDATED") {
            Write-Log "已写入 WSL2 ($WslDistro) Docker 国内镜像源，正在重启 Docker 引擎使其生效..." "INFO"
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            & wsl.exe -d $WslDistro -u root -- bash -c "systemctl restart docker 2>/dev/null || service docker restart" *> $null
            $ErrorActionPreference = $prevEap
            Write-Log "WSL2 ($WslDistro) Docker 国内镜像源已生效" "OK"
        } elseif ($out -match "^PARSE_ERR:(.+)") {
            Write-Log "解析 WSL2 /etc/docker/daemon.json 失败，已跳过自动修改: $($Matches[1])" "WARN"
        }
    }
}

function Ensure-LanGatewayAccess {
    param(
        [Parameter(Mandatory = $true)][hashtable]$Ctx,
        [int[]]$Ports = @(8088, 8090)
    )
    $portListStr = ($Ports | ForEach-Object { "$_" }) -join ","
    $wslConfigChanged = $false

    # 1. WSL2 模式：通过 $env:USERPROFILE\.wslconfig 开启 networkingMode=mirrored（合并写入，不覆盖已有配置）
    if ($Ctx.Mode -eq "wsl") {
        $wslCfgPath = Join-Path $env:USERPROFILE ".wslconfig"
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        $hasMirrored = $false
        $rawContent = ""
        if (Test-Path $wslCfgPath) {
            $rawContent = Get-Content -Path $wslCfgPath -Raw -Encoding UTF8
            if ($rawContent -match "(?mi)^\s*networkingMode\s*=\s*mirrored\s*$") {
                $hasMirrored = $true
            }
        }

        if ($hasMirrored) {
            Write-Log "WSL2 镜像网络模式已配置 (${wslCfgPath}: networkingMode=mirrored)" "OK"
        } else {
            if (-not (Test-Path $wslCfgPath) -or [string]::IsNullOrWhiteSpace($rawContent)) {
                $newContent = "[wsl2]`r`nnetworkingMode=mirrored`r`n"
            } elseif ($rawContent -match "(?mi)^\s*networkingMode\s*=") {
                $newContent = [regex]::Replace($rawContent, "(?mi)^\s*networkingMode\s*=.*$", "networkingMode=mirrored")
            } elseif ($rawContent -match "(?mi)^\s*\[wsl2\]\s*$") {
                $newContent = [regex]::Replace($rawContent, "(?mi)^(\s*\[wsl2\]\s*\r?\n?)", "`$1networkingMode=mirrored`r`n", 1)
            } else {
                $newContent = $rawContent.TrimEnd() + "`r`n`r`n[wsl2]`r`nnetworkingMode=mirrored`r`n"
            }
            [System.IO.File]::WriteAllText($wslCfgPath, $newContent, $utf8NoBom)
            $wslConfigChanged = $true
            Write-Log "已写入 WSL2 镜像网络配置 (networkingMode=mirrored) -> $wslCfgPath" "OK"
        }
    }

    # 2. 检查并放行 Windows 防火墙 + Hyper-V WSL 防火墙入站端口
    $winRuleName = "General-KB LAN Access ($portListStr)"
    $hvRuleName = "General-KB WSL LAN Access ($portListStr)"
    $needWinRule = $true
    $needHvRule = ($Ctx.Mode -eq "wsl") -and [bool](Get-Command New-NetFirewallHyperVRule -ErrorAction SilentlyContinue)

    try {
        if (Get-NetFirewallRule -DisplayName $winRuleName -ErrorAction SilentlyContinue) {
            $needWinRule = $false
        }
    } catch {}
    if ($needHvRule) {
        try {
            if (Get-NetFirewallHyperVRule -DisplayName $hvRuleName -ErrorAction SilentlyContinue) {
                $needHvRule = $false
            }
        } catch {}
    }

    if (-not $needWinRule -and -not $needHvRule) {
        Write-Log "Windows / WSL 入站防火墙规则已放行 (TCP $portListStr)" "OK"
    } elseif (Confirm-Action "gateway 模式需局域网放行端口 TCP $portListStr，确认以管理员权限添加 Windows / WSL 防火墙入站规则？") {
        $fwCmds = @()
        if ($needWinRule) {
            $fwCmds += "New-NetFirewallRule -DisplayName '$winRuleName' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $portListStr -Profile Any -ErrorAction Stop | Out-Null"
        }
        if ($needHvRule) {
            $fwCmds += "New-NetFirewallHyperVRule -Name 'GeneralKB_WSL_LAN_TCP' -DisplayName '$hvRuleName' -VMCreatorId '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}' -Direction Inbound -Action Allow -Protocol TCP -LocalPorts $portListStr -ErrorAction SilentlyContinue | Out-Null"
        }
        $psCmd = ($fwCmds -join "; ")
        $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
        try {
            if ($isAdmin) {
                Invoke-Expression $psCmd
                $fwExit = 0
            } else {
                Write-Log "正在请求管理员权限添加防火墙入站规则（请留意 UAC 弹窗）..." "INFO"
                $proc = Start-Process -FilePath "powershell.exe" -Verb RunAs -Wait -PassThru -ArgumentList "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", $psCmd
                $fwExit = $proc.ExitCode
            }
            if ($fwExit -eq 0) {
                Write-Log "已放行 Windows / WSL 入站防火墙端口: TCP $portListStr" "OK"
            } else {
                Write-Log "添加防火墙规则未成功 (ExitCode=$fwExit)，请以管理员身份手动放行 TCP $portListStr。" "WARN"
            }
        } catch {
            Write-Log "添加防火墙规则失败（可能取消了 UAC 弹窗）: $($_.Exception.Message)" "WARN"
        }
    }

    # 3. 若刚写入 .wslconfig，提示立即重启 WSL2 使镜像网络生效
    if ($wslConfigChanged -and $Ctx.Mode -eq "wsl") {
        Write-Log ".wslconfig 已更新，必须重启一次 WSL2 (wsl --shutdown) 才能让局域网镜像网络生效。" "WARN"
        if (Confirm-Action "是否现在自动重启 WSL2 使镜像网络立即生效？（约需 10 秒，容器将自动拉起）") {
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            Write-Log "正在重启 WSL2 (wsl --shutdown)..." "INFO"
            & wsl.exe --shutdown 2>$null
            Start-Sleep -Seconds 3
            Write-Log "正在重新唤醒 WSL2 ($($Ctx.WslDistro)) 并启动 Docker 服务..." "INFO"
            & wsl.exe -d $Ctx.WslDistro -u root -- bash -c "systemctl start docker 2>/dev/null || service docker start" 2>$null
            Start-Sleep -Seconds 3
            $ErrorActionPreference = $prevEap
            Write-Log "WSL2 镜像网络已生效，局域网其他主机现可通过本机局域网 IP 访问 TCP $portListStr。" "OK"
        } else {
            Write-Log "已跳过立即重启 WSL2。请稍后手动执行 'wsl --shutdown' 后再从局域网网关访问。" "WARN"
        }
    }
}

# ==============================================================================
# 业务动作实现
# ==============================================================================

function Invoke-EnvCheckAndDeploy {
    param([switch]$CheckOnlyMode)

    Write-Log "============================================================" "STEP"
    if ($CheckOnlyMode) {
        Write-Log "  General-KB 环境预检（只读模式，不修改配置与容器）" "STEP"
    } else {
        Write-Log "  General-KB Windows 一键部署（Local 模式）" "STEP"
    }
    Write-Log "  项目目录: $RepoRoot" "INFO"
    Write-Log "  日志文件: $LogFile" "INFO"
    Write-Log "============================================================" "STEP"

    $MissingItems = @()

    # [1/9] 系统与磁盘
    Write-Log "[1/9] 检查 Windows 系统版本、磁盘空间与 winget..." "STEP"
    $os = Get-CimInstance Win32_OperatingSystem
    Write-Log "操作系统: $($os.Caption) ($($os.Version))" "OK"

    $driveLetter = $RepoRoot.Substring(0, 1)
    $psDrive = Get-PSDrive -Name $driveLetter -ErrorAction SilentlyContinue
    if ($psDrive) {
        $freeGB = [math]::Round($psDrive.Free / 1GB, 1)
        $lvl = if ($freeGB -lt 15) { "WARN" } else { "OK" }
        Write-Log "盘符 ${driveLetter}: 剩余空间 ${freeGB} GB（建议 >= 15 GB）" $lvl
    }
    $HasWinget = [bool](Get-Command winget.exe -ErrorAction SilentlyContinue)
    Write-Log ($(if ($HasWinget) { "winget 包管理器可用" } else { "未检测到 winget（缺失依赖需手动安装）" })) $(if ($HasWinget) { "OK" } else { "WARN" })

    # [2/9] Docker 双模式检查
    Write-Log "[2/9] 检查 Docker 运行环境（自动兼容 Docker Desktop 与 WSL2 Linux Docker）..." "STEP"
    $ctx = Resolve-DockerContext
    if (-not $ctx.Mode -or $CheckOnlyMode) {
        $vmOk = Ensure-WslVirtualMachineFeatures -CheckOnly:$CheckOnlyMode
        if (-not $vmOk) {
            $MissingItems += "Windows 虚拟化组件 (VirtualMachinePlatform / WSL)"
            if (-not $CheckOnlyMode) { return }
        }
    }
    if (-not $ctx.Mode) {
        $installedDd = Find-DockerDesktopExe
        if ($installedDd) {
            Write-Log "检测到本机已安装 Docker Desktop ($installedDd)，但引擎尚未启动。" "WARN"
            if (-not $CheckOnlyMode) {
                Ensure-DockerRegistryMirrors -Mode "desktop" -PreStart
                Write-Log "正在自动启动 Docker Desktop 并等待引擎就绪（首次启动若有界面弹窗请点击 Accept / Skip）..." "INFO"
                Start-Process -FilePath $installedDd -ErrorAction SilentlyContinue
                $waitSec = 0
                while ($waitSec -lt 90) {
                    Start-Sleep -Seconds 3
                    $waitSec += 3
                    $ctx = Resolve-DockerContext
                    if ($ctx.Mode -eq "desktop") { break }
                    if (($waitSec % 15) -eq 0) {
                        Write-Log "正在等待 Docker Desktop 引擎就绪 (${waitSec}s / 90s)..." "INFO"
                    }
                }
                if (-not $ctx.Mode) {
                    Write-Log "Docker Desktop 仍在初始化或等待界面确认（请确认已关闭首次引导弹窗且托盘图标变绿），就绪后请重新运行 start.bat。" "WARN"
                    return
                }
            }
        }
    }

    if ($ctx.Mode -eq "desktop") {
        Write-Log "检测到宿主机 Docker Desktop 可用: $($ctx.Version)" "OK"
    } elseif ($ctx.Mode -eq "wsl") {
        Write-Log "检测到 WSL2 ($($ctx.WslDistro)) 内 Linux Docker Engine 可用: $($ctx.Version)" "OK"
    } else {
        $MissingItems += "Docker (Docker Desktop 或 WSL2 Linux Docker)"
        if ($CheckOnlyMode) {
            $wslDistros = Get-WslDistros
            if ($wslDistros.Count -eq 0) {
                Write-Log "WSL2 发行版状态: 未安装任何 Linux 发行版（如 Ubuntu）" "WARN"
            } else {
                $firstDistro = if ($wslDistros -contains "Ubuntu") { "Ubuntu" } else { $wslDistros[0] }
                $dProbe = Test-WslDistroReady -DistroName $firstDistro
                if ($dProbe.Ready) {
                    Write-Log "WSL2 发行版状态: 已安装并可运行 ($($wslDistros -join ', '))，但内部尚未安装或启动 Docker Engine" "WARN"
                } else {
                    $errBrief = (($dProbe.Output -split "`r?`n" | Where-Object { $_.Trim().Length -gt 0 }) | Select-Object -First 1)
                    Write-Log "WSL2 发行版状态: 已注册 ($($wslDistros -join ', '))，但当前无法启动（$errBrief）" "WARN"
                }
            }
            Write-Log "未检测到可用的 Docker 环境（Docker Desktop 与 WSL2 Docker 均未就绪）" "ERROR"
        } else {
            Write-Log "未检测到可用的 Docker 运行环境，请选择安装方式：" "WARN"
            Write-Host "  [1] 安装 Docker Desktop for Windows（图形界面、自动内置 Linux 引擎与 GPU 支持，最省心）" -ForegroundColor Cyan
            Write-Host "  [2] 安装 WSL2 (Ubuntu) + Linux Docker Engine（轻量、无桌面版授权限制）" -ForegroundColor Cyan
            Write-Host "  [N] 暂不安装并返回" -ForegroundColor DarkGray
            $choice = Read-Host "请选择 [1/2/N]（默认 1）"
            if ([string]::IsNullOrWhiteSpace($choice)) { $choice = "1" }
            $choice = "$choice".Trim()
            $skipDesktopConfirm = $false
            $useWingetForDocker = $false

            while ($true) {
                if ($choice -eq "1") {
                    $ddInstaller = Join-Path $RepoRoot "data\cache\DockerDesktopInstaller.exe"
                    $ddUrl = "https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe"

                    if (-not $skipDesktopConfirm) {
                        if (-not (Confirm-Action "确认下载并安装 Docker Desktop（约 550 MB，支持断点续传；也可提前将安装包放入 data\cache\DockerDesktopInstaller.exe）？")) { return }
                    }

                    $installOk = $false
                    $foundDd = $null
                    if ($useWingetForDocker -and $HasWinget) {
                        Write-Log "正在通过 winget 安装 Docker Desktop (Docker.DockerDesktop)..." "INFO"
                        $prevEap = $ErrorActionPreference
                        $ErrorActionPreference = "Continue"
                        & winget.exe install -e --id Docker.DockerDesktop --accept-package-agreements --accept-source-agreements
                        $wExit = $LASTEXITCODE
                        $ErrorActionPreference = $prevEap
                        Add-DockerBinToSessionPath
                        $foundDd = Find-DockerDesktopExe
                        $installOk = [bool]$foundDd -or ($wExit -eq 0 -and [bool](Get-Command docker.exe -ErrorAction SilentlyContinue))
                        if (-not $installOk) {
                            Write-Log "winget 安装 Docker Desktop 未成功 (ExitCode=$wExit)。" "ERROR"
                        }
                    } else {
                        $dlOk = Invoke-ResumableDownload -Url $ddUrl -DestPath $ddInstaller -MinBytes (100MB) -Label "Docker Desktop 安装包"
                        if ($dlOk) {
                            Write-Log "正在启动 Docker Desktop 安装程序（请留意 UAC 提权弹窗，安装约需 1~3 分钟）..." "INFO"
                            try {
                                $proc = Start-Process -FilePath $ddInstaller -ArgumentList "install", "--accept-license" -Wait -PassThru
                                $iExit = $proc.ExitCode
                            } catch {
                                Write-Log "启动 Docker Desktop 安装程序失败: $($_.Exception.Message)" "ERROR"
                                $iExit = 1
                            }
                            Add-DockerBinToSessionPath
                            $foundDd = Find-DockerDesktopExe
                            $installOk = [bool]$foundDd -or ($iExit -eq 0 -and [bool](Get-Command docker.exe -ErrorAction SilentlyContinue))
                            if (-not $installOk) {
                                Write-Log "Docker Desktop 安装程序未成功完成 (ExitCode=$iExit)。" "ERROR"
                            }
                        }
                    }

                    if ($installOk) {
                        $shownPath = if ($foundDd) { $foundDd } else { "docker.exe" }
                        Write-Log "Docker Desktop 已安装就位: $shownPath" "OK"
                        Ensure-DockerRegistryMirrors -Mode "desktop" -PreStart
                        if ($foundDd) {
                            Write-Log "正在自动启动 Docker Desktop，请完成首次引导（如有弹窗点击 Accept / Skip），待托盘图标就绪后再重新运行 start.bat。" "INFO"
                            Start-Process -FilePath $foundDd -ErrorAction SilentlyContinue
                        }
                        return
                    }

                    if ($AutoApprove) { return }
                    Write-Host "  [R] 断点续传继续下载 / 重试安装（保留已下载进度，推荐）" -ForegroundColor Cyan
                    if ($HasWinget) {
                        Write-Host "  [W] 改用 winget 安装 Docker Desktop" -ForegroundColor DarkCyan
                    }
                    Write-Host "  [2] 改用 WSL2 (Ubuntu) + 阿里云国内源 Linux Docker Engine（国内最稳）" -ForegroundColor Yellow
                    Write-Host "  [Q] 退出并返回主菜单" -ForegroundColor DarkGray
                    $retryChoice = Read-Host "请选择 [R/W/2/Q]（默认 R）"
                    $retryKey = "$retryChoice".Trim().ToUpper()
                    if ([string]::IsNullOrWhiteSpace($retryKey) -or $retryKey -eq "R") {
                        $skipDesktopConfirm = $true
                        $useWingetForDocker = $false
                        continue
                    } elseif ($retryKey -eq "W" -and $HasWinget) {
                        $skipDesktopConfirm = $true
                        $useWingetForDocker = $true
                        continue
                    } elseif ($retryKey -eq "2") {
                        $choice = "2"
                        continue
                    } else {
                        return
                    }
                } elseif ($choice -eq "2") {
                    $distros = Get-WslDistros
                    $targetDistro = if ($distros -contains "Ubuntu") { "Ubuntu" } elseif ($distros.Count -gt 0) { $distros[0] } else { "Ubuntu" }
                    if ($distros.Count -eq 0) {
                        if (-not (Confirm-Action "未检测到已安装的 WSL2 发行版，确认执行 'wsl --install -d Ubuntu'？")) { return }
                        $useWebDownload = $false
                        $supportsNoLaunch = Test-WslSupportsNoLaunch
                        while ($true) {
                            $installArgs = @("--install", "-d", "Ubuntu")
                            if ($supportsNoLaunch) { $installArgs += "--no-launch" }
                            if ($useWebDownload) { $installArgs += "--web-download" }

                            $prevEap = $ErrorActionPreference
                            $ErrorActionPreference = "Continue"
                            $env:WSL_UTF8 = "1"
                            Write-Log "正在执行 wsl $($installArgs -join ' ')..." "INFO"
                            & wsl.exe @installArgs
                            $wslExit = $LASTEXITCODE
                            $ErrorActionPreference = $prevEap

                            # 无论 wsl --install 退出码是否为 0，都必须实测发行版是否真正安装并可运行
                            $distros = Get-WslDistros
                            if ($distros.Count -eq 0 -and $wslExit -eq 0) {
                                $ubuntuApp = Get-Command ubuntu.exe -ErrorAction SilentlyContinue
                                $postVirt = Get-WslVirtualizationStatus
                                if ($ubuntuApp -and -not $postVirt.CbsRebootPending -and -not $postVirt.VirtualizationError) {
                                    Write-Log "检测到 Ubuntu 应用已下载但尚未注册到 WSL，正在执行 ubuntu.exe install --root..." "INFO"
                                    $prevEap2 = $ErrorActionPreference
                                    $ErrorActionPreference = "Continue"
                                    & $ubuntuApp.Source install --root
                                    $ErrorActionPreference = $prevEap2
                                    $distros = Get-WslDistros
                                }
                            }

                            if ($distros.Count -gt 0) {
                                $targetDistro = if ($distros -contains "Ubuntu") { "Ubuntu" } else { $distros[0] }
                                Write-Log "已检测到 WSL 发行版 ($targetDistro) 注册成功，正在验证是否可正常启动..." "INFO"
                                $probe = Test-WslDistroReady -DistroName $targetDistro
                                if ($probe.Ready) {
                                    Write-Log "WSL2 发行版 ($targetDistro) 已安装并验证可正常运行！继续安装 Linux Docker Engine..." "OK"
                                    break
                                }
                                $postVirt = Get-WslVirtualizationStatus
                                $errBrief = (($probe.Output -split "`r?`n" | Where-Object { $_.Trim().Length -gt 0 }) | Select-Object -First 2) -join " | "
                                if ($postVirt.CbsRebootPending -or $postVirt.VirtualizationError) {
                                    Write-Log "WSL 发行版 ($targetDistro) 已注册，但系统虚拟化组件尚未生效（必须重启电脑后才能启动）。" "WARN"
                                    Write-Log "请先重启电脑，重启后再次运行 start.bat 选 [2] 即可直接安装 Docker Engine。" "WARN"
                                    if (-not $AutoApprove -and (Confirm-Action "是否现在立即重启电脑？（选 N 稍后手动重启）" -DefaultYes $false)) {
                                        Restart-Computer
                                    }
                                    return
                                }
                                Write-Log "WSL 发行版 ($targetDistro) 已注册，但当前无法启动（诊断信息: $errBrief）。" "WARN"
                                Write-Log "请在开始菜单打开 Ubuntu 完成首次初始化（设置用户名与密码），完成后重新运行 start.bat。" "INFO"
                                return
                            }

                            # distros 仍为空：精准区分「需要重启」vs「实际未安装/安装失败」
                            $postVirt = Get-WslVirtualizationStatus
                            if ($postVirt.CbsRebootPending -or $postVirt.VirtualizationError) {
                                Write-Log "实测结果：Ubuntu 发行版【尚未安装】！" "WARN"
                                Write-Log "原因：本次命令仅启用了 Windows 虚拟化/WSL 系统组件，系统存在待重启变更，未进入 Ubuntu 下载步骤。" "WARN"
                                Write-Log "下一步：请先重启电脑；重启后再运行 start.bat 选择 [2]，脚本才会真正下载安装 Ubuntu 与 Docker。" "WARN"
                                if (-not $AutoApprove -and (Confirm-Action "是否现在立即重启电脑？（选 N 稍后手动重启）" -DefaultYes $false)) {
                                    Restart-Computer
                                }
                                return
                            }

                            if ($wslExit -eq 0) {
                                Write-Log "实测结果：wsl --install 虽然返回 ExitCode=0，但系统仍未检测到任何已安装的 Ubuntu 发行版！" "ERROR"
                                Write-Log "可能原因：Microsoft Store 下载被阻断/静默失败，或仍在后台准备中。" "WARN"
                            } else {
                                Write-Log "WSL2 (Ubuntu) 安装失败 (ExitCode=$wslExit)，且系统未检测到已安装的 Ubuntu 发行版。" "ERROR"
                                Write-Log "常见原因：1) 需要管理员权限；2) Microsoft Store 或网络受限；3) 系统尚未开启虚拟化/WSL 组件。" "WARN"
                            }
                            if ($AutoApprove) { return }

                            $nextAction = ""
                            while ($true) {
                                Write-Host "  [W] 绕过应用商店直连下载 (wsl --install -d Ubuntu --web-download)" -ForegroundColor Cyan
                                Write-Host "  [R] 重新检测 Ubuntu 是否已安装完成" -ForegroundColor Green
                                Write-Host "  [1] 改选安装 Docker Desktop" -ForegroundColor Yellow
                                Write-Host "  [Q] 退出并返回主菜单" -ForegroundColor DarkGray
                                $wslChoice = Read-Host "请选择 [W/R/1/Q]（默认 W）"
                                $wslKey = "$wslChoice".Trim().ToUpper()
                                if ([string]::IsNullOrWhiteSpace($wslKey) -or $wslKey -eq "W") {
                                    $useWebDownload = $true
                                    $nextAction = "retry"
                                    break
                                } elseif ($wslKey -eq "R") {
                                    $recheck = Get-WslDistros
                                    if ($recheck.Count -gt 0) {
                                        $targetDistro = if ($recheck -contains "Ubuntu") { "Ubuntu" } else { $recheck[0] }
                                        $reProbe = Test-WslDistroReady -DistroName $targetDistro
                                        if ($reProbe.Ready) {
                                            Write-Log "重新检测通过：WSL2 发行版 ($targetDistro) 已安装并可正常运行！" "OK"
                                            $nextAction = "ready"
                                            break
                                        }
                                        $reErr = (($reProbe.Output -split "`r?`n" | Where-Object { $_.Trim().Length -gt 0 }) | Select-Object -First 2) -join " | "
                                        Write-Log "已检测到 $targetDistro 注册，但仍无法启动（$reErr）。请先重启电脑或完成 Ubuntu 初始化。" "WARN"
                                        return
                                    }
                                    Write-Log "重新检测结果：仍未发现任何已安装的 WSL 发行版。" "WARN"
                                } elseif ($wslKey -eq "1") {
                                    $choice = "1"
                                    $skipDesktopConfirm = $false
                                    $nextAction = "desktop"
                                    break
                                } else {
                                    return
                                }
                            }
                            if ($nextAction -eq "ready" -or $nextAction -eq "desktop") { break }
                        }
                        if ($choice -eq "1") { continue }
                    } else {
                        Write-Log "检测到已注册 WSL 发行版 ($targetDistro)，正在验证其运行状态..." "INFO"
                        $probe = Test-WslDistroReady -DistroName $targetDistro
                        if (-not $probe.Ready) {
                            $errBrief = (($probe.Output -split "`r?`n" | Where-Object { $_.Trim().Length -gt 0 }) | Select-Object -First 2) -join " | "
                            Write-Log "WSL 发行版 ($targetDistro) 已存在，但当前无法启动（诊断信息: $errBrief）。" "ERROR"
                            Write-Log "请先确认已重启电脑使虚拟化生效，或打开 $targetDistro 完成首次初始化后再运行 start.bat。" "WARN"
                            return
                        }
                        Write-Log "WSL2 发行版 ($targetDistro) 运行正常（尚未安装或启动 Linux Docker Engine）。" "OK"
                    }
                    if (-not (Confirm-Action "确认在 WSL2 ($targetDistro) 内通过阿里云国内源安装 Linux Docker Engine？")) { return }
                    Write-Log "正在 WSL2 ($targetDistro) 内通过阿里云镜像安装 Docker CE + Compose v2..." "INFO"
                    $wslDockerScript = @'
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y ca-certificates curl gnupg
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://mirrors.aliyun.com/docker-ce/linux/ubuntu/gpg | gpg --dearmor --yes -o /etc/apt/keyrings/docker.gpg
chmod a+r /etc/apt/keyrings/docker.gpg
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://mirrors.aliyun.com/docker-ce/linux/ubuntu ${VERSION_CODENAME} stable" > /etc/apt/sources.list.d/docker.list
apt-get update -y
apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
systemctl enable --now docker 2>/dev/null || service docker start
docker --version
'@
                    $wslDockerB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes(($wslDockerScript -replace "`r`n", "`n")))
                    $prevEap = $ErrorActionPreference
                    $ErrorActionPreference = "Continue"
                    & wsl.exe -d $targetDistro -u root -- bash -c "echo '$wslDockerB64' | base64 -d | bash"
                    $dkExit = $LASTEXITCODE
                    $ErrorActionPreference = $prevEap
                    if ($dkExit -ne 0) {
                        Write-Log "WSL2 ($targetDistro) 内安装 Linux Docker Engine 失败 (ExitCode=$dkExit)。" "ERROR"
                        return
                    }
                    $ctx = Resolve-DockerContext
                    if (-not $ctx.Mode) {
                        Write-Log "WSL2 Docker 安装后未能启动，请检查 Docker 服务状态（wsl -d $targetDistro -u root -- systemctl status docker）后重试。" "ERROR"
                        return
                    }
                    Write-Log "WSL2 ($($ctx.WslDistro)) Docker Engine 安装并启动成功！" "OK"
                    break
                } else {
                    Write-Log "已取消 Docker 安装。" "WARN"
                    return
                }
            }
        }
    }

    if ($ctx.Mode) {
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $composeVer = if ($ctx.Mode -eq "desktop") {
            (docker compose version 2>$null) -join " "
        } else {
            (wsl.exe -d $ctx.WslDistro -u root -- docker compose version 2>$null) -join " "
        }
        $composeOk = ($LASTEXITCODE -eq 0 -and $composeVer -match "Docker Compose")
        $ErrorActionPreference = $prevEap
        if ($composeOk) {
            Write-Log "Docker Compose 可用: $($composeVer.Trim())" "OK"
        } else {
            Write-Log "未检测到 'docker compose' v2 插件，请升级 Docker。" "ERROR"
            $MissingItems += "docker compose v2"
            if (-not $CheckOnlyMode) { return }
        }
        Ensure-DockerRegistryMirrors -Mode $ctx.Mode -WslDistro $ctx.WslDistro -CheckOnly:$CheckOnlyMode
    }

    # [3/9] GPU / CPU 模式
    Write-Log "[3/9] 检查 NVIDIA GPU 与容器加速模式..." "STEP"
    if ($CpuOnly) {
        Write-Log "已指定 -CpuOnly，将强制使用纯 CPU 模式 (docker-compose.cpu.yml)" "INFO"
    } elseif ($ctx.HasGpu) {
        $gpuInfo = (nvidia-smi.exe --query-gpu=name,memory.total --format=csv,noheader 2>$null).Trim()
        Write-Log "检测到 NVIDIA 显卡: $gpuInfo" "OK"
        if ($ctx.UseCpuMode -and $ctx.Mode -eq "wsl") {
            if ($CheckOnlyMode) {
                Write-Log "WSL2 ($($ctx.WslDistro)) 尚未安装 NVIDIA Container Toolkit (nvidia-ctk)，一键部署时可自动安装以开启 GPU 加速" "WARN"
            } elseif (Confirm-Action "检测到 NVIDIA 显卡，但 WSL2 ($($ctx.WslDistro)) 尚未安装 NVIDIA Container Toolkit (nvidia-ctk)，确认自动安装并开启 Docker GPU 直通？") {
                Write-Log "正在 WSL2 ($($ctx.WslDistro)) 内安装 NVIDIA Container Toolkit 并配置 Docker GPU 运行时..." "INFO"
                $ctkScript = @'
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y curl gnupg ca-certificates
install -m 0755 -d /usr/share/keyrings
curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
  | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
  > /etc/apt/sources.list.d/nvidia-container-toolkit.list
apt-get update -y
apt-get install -y nvidia-container-toolkit
nvidia-ctk runtime configure --runtime=docker
systemctl restart docker 2>/dev/null || service docker restart
sleep 2
nvidia-ctk --version
docker info --format "Runtimes={{.Runtimes}}"
'@
                $ctkB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes(($ctkScript -replace "`r`n", "`n")))
                $prevEap = $ErrorActionPreference
                $ErrorActionPreference = "Continue"
                & wsl.exe -d $ctx.WslDistro -u root -- bash -c "echo '$ctkB64' | base64 -d | bash"
                $ctkExit = $LASTEXITCODE
                $ErrorActionPreference = $prevEap
                if ($ctkExit -eq 0) {
                    $ctx = Resolve-DockerContext
                    if (-not $ctx.UseCpuMode) {
                        Write-Log "WSL2 ($($ctx.WslDistro)) NVIDIA GPU 直通配置成功！将使用 NVIDIA GPU 加速模式" "OK"
                    } else {
                        Write-Log "nvidia-ctk 已安装但 GPU 探测仍未生效，本次回退 CPU 模式 (docker-compose.cpu.yml)" "WARN"
                    }
                } else {
                    Write-Log "NVIDIA Container Toolkit 安装失败 (ExitCode=$ctkExit)，本次自动回退 CPU 模式 (docker-compose.cpu.yml)" "WARN"
                }
            } else {
                Write-Log "已跳过 nvidia-ctk 安装，本次自动回退 CPU 模式 (docker-compose.cpu.yml)" "WARN"
            }
        } else {
            Write-Log "GPU 直通就绪，将使用 NVIDIA GPU 加速模式" "OK"
        }
    } else {
        Write-Log "未检测到 NVIDIA 显卡：将自动启用 CPU 兼容模式 (docker-compose.cpu.yml)" "WARN"
    }

    # [4/9] Python 3.10+
    Write-Log "[4/9] 检查 Python 3.10+ 运行环境（用于离线下载模型）..." "STEP"
    $PyInfo = Find-WorkingPython
    $effectiveSkipModels = [bool]$SkipModels
    if ($PyInfo) {
        Write-Log "检测到 Python: $($PyInfo.Version) ($($PyInfo.Exe))" "OK"
    } else {
        $MissingItems += "Python 3.10+（可选）"
        if ($CheckOnlyMode) {
            Write-Log "未检测到 Python 3.10+（仅离线模型下载需要；无 Python 也可在线拉取模型）" "WARN"
        } elseif ($effectiveSkipModels) {
            Write-Log "未检测到 Python，已指定 -SkipModels，跳过安装。" "INFO"
        } else {
            if (Confirm-Action "未检测到 Python 3.10+，确认从华为云国内镜像下载并静默安装 Python 3.11.9（约 25 MB）？（选 N 将跳过离线下载改用在线拉取）") {
                $pyInstaller = Join-Path $RepoRoot "data\cache\python-3.11.9-amd64.exe"
                $pyUrl = "https://mirrors.huaweicloud.com/python/3.11.9/python-3.11.9-amd64.exe"
                while ($true) {
                    $pyExit = 1
                    if (Invoke-ResumableDownload -Url $pyUrl -DestPath $pyInstaller -MinBytes (20MB) -Label "Python 3.11.9 安装包") {
                        Write-Log "正在静默安装 Python 3.11.9（约需 20~40 秒）..." "INFO"
                        try {
                            $pyProc = Start-Process -FilePath $pyInstaller -ArgumentList "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_test=0" -Wait -PassThru
                            $pyExit = $pyProc.ExitCode
                        } catch {
                            Write-Log "启动 Python 安装程序失败: $($_.Exception.Message)" "ERROR"
                            $pyExit = 1
                        }
                    }

                    $userPyDir = Join-Path $env:LOCALAPPDATA "Programs\Python\Python311"
                    $env:Path = "$userPyDir;$userPyDir\Scripts;" + [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "User")
                    $PyInfo = Find-WorkingPython
                    if ($pyExit -eq 0 -and $PyInfo) {
                        Write-Log "Python 3.11.9 安装成功: $($PyInfo.Version) ($($PyInfo.Exe))" "OK"
                        break
                    }

                    Write-Log "Python 3.11.9 安装未成功 (ExitCode=$pyExit)。" "ERROR"
                    if ($AutoApprove) {
                        Write-Log "AutoApprove 模式跳过 Python 安装，将由容器启动时在线拉取模型。" "WARN"
                        $effectiveSkipModels = $true
                        break
                    }
                    Write-Host "  [R] 重试从华为云镜像下载并安装 Python 3.11.9" -ForegroundColor Cyan
                    Write-Host "  [S] 跳过 Python 安装（改由容器启动时在线拉取模型）" -ForegroundColor Yellow
                    Write-Host "  [Q] 中止部署并返回主菜单" -ForegroundColor DarkGray
                    $pyChoice = Read-Host "请选择 [R/S/Q]（默认 R）"
                    $pyKey = "$pyChoice".Trim().ToUpper()
                    if ([string]::IsNullOrWhiteSpace($pyKey) -or $pyKey -eq "R") {
                        continue
                    } elseif ($pyKey -eq "S") {
                        Write-Log "跳过 Python 安装，将由 infinity-models 容器在线拉取模型。" "INFO"
                        $effectiveSkipModels = $true
                        break
                    } else {
                        return
                    }
                }
            } else {
                Write-Log "跳过 Python 安装，将由 infinity-models 容器在线拉取模型。" "INFO"
                $effectiveSkipModels = $true
            }
        }
    }

    # [5/9] 端口检查
    Write-Log "[5/9] 检查核心服务端口 (6333, 7997, 8088, 8090)..." "STEP"
    foreach ($item in @(
        @{ Port = 6333; Service = "Qdrant 向量库" },
        @{ Port = 7997; Service = "Infinity 模型推理" },
        @{ Port = 8088; Service = "KB-Server 管理后台与 MCP" },
        @{ Port = 8090; Service = "KB-Agent 智能问答台" }
    )) {
        if (Test-PortInUse -Port $item.Port) {
            Write-Log "端口 $($item.Port) ($($item.Service)) 当前已被监听（若为本系统已有容器可忽略）" "WARN"
        } else {
            Write-Log "端口 $($item.Port) ($($item.Service)) 空闲" "OK"
        }
    }

    if ($CheckOnlyMode) {
        Write-Host ""
        if ($MissingItems.Count -eq 0) {
            Write-Log "环境预检全部通过！可随时选择 [1] 开始一键部署。" "OK"
        } else {
            Write-Log "环境预检完成，缺失项: $($MissingItems -join ', ')" "WARN"
        }
        Write-Log "日志文件: $LogFile" "INFO"
        return
    }

    # [6/9] .env 配置与数据库初始化（认证模式入 .env；预设与 LLM 配置直接写入 app_config.db）
    Write-Log "[6/9] 检查 .env 配置并初始化数据库..." "STEP"
    $EnvFile = Join-Path $RepoRoot ".env"
    $EnvExample = Join-Path $RepoRoot ".env.example"
    $initLlmUrl = ""
    $initLlmModel = ""
    $initLlmKey = ""
    if (Test-Path $EnvFile) {
        $curAuth = Get-EnvValue -EnvPath $EnvFile -Key "AUTH_MODE" -Default "local"
        Write-Log "已存在 .env 文件（当前 AUTH_MODE=$curAuth），保持现有配置不变（如需切换认证模式请在主菜单选 [8]）" "OK"
    } else {
        Copy-Item -Path $EnvExample -Destination $EnvFile -Force

        if ($AutoApprove) {
            $authMode = "local"
            $presetVal = "general"
            $initLlmUrl = "http://host.docker.internal:8081/v1"
            $initLlmModel = "Qwen3-8B-Q4_K_M"
            Write-Log "AutoApprove 已开启，使用默认配置（local / general / $initLlmUrl / $initLlmModel）" "INFO"
        } else {
            Write-Host ""
            Write-Log "开始交互式配置（直接回车采用默认值，后续均可在 /admin 管理后台随时热修改）：" "INFO"

            Write-Host "  认证模式: [1] local 独立登录（默认，直接浏览器访问）  [2] gateway 外部网关统一认证（Forward-Auth）" -ForegroundColor Cyan
            $authChoice = Read-Host "  请选择认证模式 [1/2]（默认 1）"
            $authMode = if ("$authChoice".Trim() -eq "2") { "gateway" } else { "local" }

            if ($authMode -eq "gateway") {
                $gwSecret = Read-Host "  请输入 GATEWAY_TRUST_SECRET 防伪共享密钥（直接回车将自动生成 48 位安全随机密钥）"
                if ([string]::IsNullOrWhiteSpace($gwSecret)) {
                    $gwSecret = New-RandomSecret
                    Write-Log "已自动生成 GATEWAY_TRUST_SECRET（请同步配置到外部网关）: $gwSecret" "OK"
                }
                Set-EnvValue -EnvPath $EnvFile -Key "GATEWAY_TRUST_SECRET" -Value "$gwSecret".Trim()

                $proxyIps = Read-Host "  请输入受信任网关 IP（TRUSTED_PROXY_IPS，多个用逗号分隔，直接回车不限制）"
                if (-not [string]::IsNullOrWhiteSpace($proxyIps)) {
                    Set-EnvValue -EnvPath $EnvFile -Key "TRUSTED_PROXY_IPS" -Value "$proxyIps".Trim()
                }
            }

            Write-Host "  可选业务预设: [1] general (通用知识库，默认)  [2] parenting (科学育儿)  [3] tech_docs (技术文档)" -ForegroundColor Cyan
            $presetChoice = Read-Host "  请选择初始知识库预设 [1/2/3]（默认 1）"
            $presetVal = switch ("$presetChoice".Trim()) { "2" { "parenting" } "3" { "tech_docs" } default { "general" } }

            Write-Host ""
            Write-Host "  LLM 推理服务配置（兼容 OpenAI 标准，将直接写入数据库 app_config.db，支持在 /admin 热修改）：" -ForegroundColor Cyan
            Write-Host "    常用地址参考：DeepSeek=https://api.deepseek.com/v1 | 阿里云百炼=https://dashscope.aliyuncs.com/compatible-mode/v1" -ForegroundColor DarkGray
            Write-Host "                  智谱=https://open.bigmodel.cn/api/paas/v4 | 硅基流动=https://api.siliconflow.cn/v1 | 本地直接回车" -ForegroundColor DarkGray
            $initLlmUrl = Read-Host "  请输入 LLM API 地址（默认 http://host.docker.internal:8081/v1）"
            if ([string]::IsNullOrWhiteSpace($initLlmUrl)) { $initLlmUrl = "http://host.docker.internal:8081/v1" }

            $initLlmModel = Read-Host "  请输入 LLM 模型名称（默认 Qwen3-8B-Q4_K_M）"
            if ([string]::IsNullOrWhiteSpace($initLlmModel)) { $initLlmModel = "Qwen3-8B-Q4_K_M" }

            $initLlmKey = Read-Host "  请输入 LLM API Key（本地免鉴权模型直接回车留空；云端 API 填写 sk-...）"
        }
        Set-EnvValue -EnvPath $EnvFile -Key "AUTH_MODE" -Value $authMode
        Set-EnvValue -EnvPath $EnvFile -Key "INIT_PRESET" -Value $presetVal

        $keyTag = if ([string]::IsNullOrWhiteSpace($initLlmKey)) { "未设置(本地免Key)" } else { "已填写" }
        Write-Log "已生成 .env（AUTH_MODE=$authMode, INIT_PRESET=$presetVal）；LLM 配置将写入数据库（url=$initLlmUrl, model=$initLlmModel, api_key=$keyTag）" "OK"
    }

    foreach ($sub in @("data\qdrant", "data\models", "data\server", "data\agent", "data\raw_docs")) {
        $dir = Join-Path $RepoRoot $sub
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    }

    # 执行独立 DDL / DML SQL 初始化全部 SQLite 库（幂等，已有数据不覆盖；首次建库直接写入用户填的 LLM 参数）
    if ($PyInfo) {
        Write-Log "执行 sql/ddl 与 sql/dml 初始化本地 SQLite 数据库（幂等）..." "INFO"
        $initPreset = "general"
        $presetLine = Get-Content -Path $EnvFile -Encoding UTF8 | Where-Object { $_ -match "^\s*INIT_PRESET\s*=" } | Select-Object -First 1
        if ($presetLine -match "=\s*([^\s#]+)") { $initPreset = $Matches[1].Trim() }
        $initArgs = @((Join-Path $RepoRoot "scripts\init_db.py"), "--preset", $initPreset)
        if (-not [string]::IsNullOrWhiteSpace($initLlmUrl))   { $initArgs += @("--llm-base-url", "$initLlmUrl".Trim()) }
        if (-not [string]::IsNullOrWhiteSpace($initLlmModel)) { $initArgs += @("--llm-model-name", "$initLlmModel".Trim()) }
        if (-not [string]::IsNullOrWhiteSpace($initLlmKey))   { $initArgs += @("--llm-api-key", "$initLlmKey".Trim()) }
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            & $PyInfo.Exe @initArgs 2>&1 | ForEach-Object {
                $t = $_.ToString()
                Write-Host $t
                Add-Content -Path $LogFile -Value $t -Encoding UTF8
            }
        } finally {
            $ErrorActionPreference = $prevEap
        }
    }

    # [7/9] Embedding + Reranker 模型下载（零依赖直连阿里魔搭，失败提供重试/中止门禁）
    Write-Log "[7/9] 检查 Embedding & Reranker 本地模型权重..." "STEP"
    $EmbDir = Join-Path $RepoRoot "data\models\embedding\Qwen\Qwen3-Embedding-0.6B"
    $RerankDir = Join-Path $RepoRoot "data\models\reranking\BAAI\bge-reranker-v2-m3"
    $EmbFile = Join-Path $EmbDir "model.safetensors"
    $RerankFile = Join-Path $RerankDir "model.safetensors"
    if ((Test-Path $EmbFile) -and (Test-Path $RerankFile)) {
        Write-Log "本地 Embedding 与 Reranker 模型权重均已就绪，跳过下载" "OK"
    } elseif ($effectiveSkipModels) {
        Write-Log "已显式指定 -SkipModels，跳过本地下载（将由 infinity-models 启动时在线拉取）" "WARN"
    } elseif (-not $PyInfo) {
        Write-Log "未检测到 Python 3.10+，无法执行本地 ModelScope 模型下载！" "ERROR"
        if (-not (Confirm-Action "没有本地模型时容器在线拉取 HuggingFace 在国内大概率失败，仍要强制继续启动容器吗？" -DefaultYes $false)) {
            Write-Log "已中止部署。请安装 Python 3.10+ 后重试，或将模型放入 data\models\ 目录。" "WARN"
            return
        }
    } else {
        while (-not ((Test-Path $EmbFile) -and (Test-Path $RerankFile))) {
            Write-Log "开始从阿里魔搭 (ModelScope) 直连下载 Embedding + Reranker 权重（零额外依赖，约 3.3 GB）..." "INFO"
            $prevEap = $ErrorActionPreference
            $ErrorActionPreference = "Continue"
            $dlExit = 1
            try {
                # 直接连接控制台以支持单行横向进度条动态刷新，同时把汇总写入日志
                & $PyInfo.Exe (Join-Path $RepoRoot "scripts\download_models.py") --skip-llm --log-file $LogFile
                $dlExit = $LASTEXITCODE
            } finally {
                $ErrorActionPreference = $prevEap
            }

            if ($dlExit -eq 0 -and (Test-Path $EmbFile) -and (Test-Path $RerankFile)) {
                Write-Log "Embedding 与 Reranker 模型权重全部下载并校验通过！" "OK"
                break
            }

            Write-Log "模型下载未完成（ExitCode=$dlExit，Embedding=$(Test-Path $EmbFile), Reranker=$(Test-Path $RerankFile)）。缺少本地权重将导致 infinity-models 启动失败！" "ERROR"
            if ($AutoApprove) {
                Write-Log "AutoApprove 模式下中止部署，避免启动缺少模型的容器。" "ERROR"
                return
            }
            Write-Host "  [R] 重新下载（自动跳过已下完文件，推荐）" -ForegroundColor Cyan
            Write-Host "  [Q] 中止部署并返回主菜单（推荐先排查网络）" -ForegroundColor Yellow
            Write-Host "  [C] 忽略缺失，强制继续启动容器（由容器尝试在线拉取）" -ForegroundColor DarkGray
            $dlChoice = Read-Host "请选择 [R/Q/C]（默认 R）"
            $dlKey = "$dlChoice".Trim().ToUpper()
            if ($dlKey -eq "Q") {
                Write-Log "用户中止部署（未启动容器）。" "WARN"
                return
            } elseif ($dlKey -eq "C") {
                Write-Log "用户选择忽略本地模型缺失，继续启动容器..." "WARN"
                break
            }
        }
    }
    if ((Test-Path $EmbFile) -and (Test-Path $RerankFile)) {
        Set-EnvValue -EnvPath $EnvFile -Key "INFINITY_EMBEDDING_PATH" -Value "/data/models/embedding/Qwen/Qwen3-Embedding-0.6B"
        Set-EnvValue -EnvPath $EnvFile -Key "INFINITY_RERANKER_PATH" -Value "/data/models/reranking/BAAI/bge-reranker-v2-m3"
        Write-Log "已在 .env 启用本地离线模型挂载路径" "OK"
    }

    # [8/9] 构建并启动容器
    $finalAuthMode = Get-EnvValue -EnvPath $EnvFile -Key "AUTH_MODE" -Default "local"
    if ($finalAuthMode -eq "gateway") {
        Ensure-LanGatewayAccess -Ctx $ctx
    }
    Write-Log "[8/9] 构建并启动 4 核心服务容器..." "STEP"
    $prefix = Get-ComposePrefix -Ctx $ctx
    Write-Log "运行模式: $(if ($ctx.UseCpuMode) { 'CPU 兼容模式 (docker-compose.cpu.yml)' } else { 'NVIDIA GPU 加速模式' })" "INFO"
    try {
        Invoke-DockerCommand -Ctx $ctx -Command "$prefix up -d --build"
    } catch {
        Write-Log "镜像拉取或容器构建失败：若为网络超时，请检查代理或配置 Docker 镜像加速源后重试（详见日志 $LogFile）。" "WARN"
        throw
    }

    # [9/9] 健康检查与汇总
    Write-Log "[9/9] 执行服务健康检查与外部 LLM 连通性探测..." "STEP"
    $ok = Wait-ServicesHealthy -MaxWaitSec 180
    Test-ExternalLlm -BaseUrl $initLlmUrl -ApiKey $initLlmKey
    if ($ok) {
        Write-Log "General-KB 部署成功！" "OK"
    } else {
        Write-Log "容器已启动，但部分服务仍在加载模型，可稍后在菜单选择 [6] 查看状态。" "WARN"
    }
    Show-AccessUrls
}

function Invoke-StartServices {
    Write-Log "正在启动 General-KB 全部核心容器..." "STEP"
    $ctx = Resolve-DockerContext
    $prefix = Get-ComposePrefix -Ctx $ctx
    Write-Log "Docker 环境: $($ctx.Mode) | 模式: $(if ($ctx.UseCpuMode) { 'CPU' } else { 'GPU' })" "INFO"
    Invoke-DockerCommand -Ctx $ctx -Command "$prefix up -d"
    Invoke-DockerCommand -Ctx $ctx -Command "docker compose ps"
    Show-AccessUrls
}

function Invoke-StopServices {
    Write-Log "正在安全停止 General-KB 全部容器（data/ 数据完整保留）..." "STEP"
    $ctx = Resolve-DockerContext
    Invoke-DockerCommand -Ctx $ctx -Command "docker compose down"
    Write-Log "服务已安全停止。" "OK"
}

function Invoke-RestartServices {
    Write-Log "正在重启 General-KB 全部核心容器..." "STEP"
    $ctx = Resolve-DockerContext
    $prefix = Get-ComposePrefix -Ctx $ctx
    Invoke-DockerCommand -Ctx $ctx -Command "docker compose down"
    Invoke-DockerCommand -Ctx $ctx -Command "$prefix up -d"
    $ok = Wait-ServicesHealthy -MaxWaitSec 120
    if ($ok) { Write-Log "服务重启完成并全部健康。" "OK" }
    Show-AccessUrls
}

function Invoke-RebuildServices {
    Write-Log "正在重新构建镜像并启动 General-KB 全部核心容器..." "STEP"
    $ctx = Resolve-DockerContext
    $prefix = Get-ComposePrefix -Ctx $ctx
    Write-Log "Docker 环境: $($ctx.Mode) | 模式: $(if ($ctx.UseCpuMode) { 'CPU' } else { 'GPU' })" "INFO"
    Invoke-DockerCommand -Ctx $ctx -Command "$prefix up -d --build"
    $ok = Wait-ServicesHealthy -MaxWaitSec 180
    Test-ExternalLlm
    if ($ok) { Write-Log "镜像重建与服务启动完成，全部健康。" "OK" }
    Show-AccessUrls
}

function Invoke-SwitchAuthMode {
    $envPath = Join-Path $RepoRoot ".env"
    if (-not (Test-Path $envPath)) {
        Write-Log "尚未找到 .env 文件，请先在主菜单选择 [1] 执行首次一键部署。" "WARN"
        return
    }
    $curMode = Get-EnvValue -EnvPath $envPath -Key "AUTH_MODE" -Default "local"
    Write-Log "当前认证模式: AUTH_MODE=$curMode" "STEP"
    Write-Host "  [1] local   - 独立登录模式（直接通过 localhost:8090 / 8088/admin 登录）" -ForegroundColor White
    Write-Host "  [2] gateway - 外部网关统一认证模式（信任 Forward-Auth 身份头与防伪密钥）" -ForegroundColor White
    Write-Host "  [0] 取消返回" -ForegroundColor DarkGray
    $sel = Read-Host "请选择目标认证模式 [1/2/0]"
    $targetMode = switch ("$sel".Trim()) {
        "1" { "local" }
        "2" { "gateway" }
        default { Write-Log "已取消切换。" "INFO"; return }
    }

    if ($targetMode -eq "gateway") {
        $existingSecret = Get-EnvValue -EnvPath $envPath -Key "GATEWAY_TRUST_SECRET"
        if ($existingSecret) {
            Write-Log "检测到已配置 GATEWAY_TRUST_SECRET（保留原密钥；如需更换请手动编辑 .env）" "OK"
        } else {
            $inputSecret = Read-Host "请输入 GATEWAY_TRUST_SECRET（直接回车将自动生成 48 位安全随机密钥）"
            if ([string]::IsNullOrWhiteSpace($inputSecret)) {
                $inputSecret = New-RandomSecret
                Write-Log "已自动生成 GATEWAY_TRUST_SECRET（请同步配置到外部网关）: $inputSecret" "OK"
            }
            Set-EnvValue -EnvPath $envPath -Key "GATEWAY_TRUST_SECRET" -Value "$inputSecret".Trim()
        }
        $existingIps = Get-EnvValue -EnvPath $envPath -Key "TRUSTED_PROXY_IPS"
        if (-not $existingIps) {
            $inputIps = Read-Host "可选：请输入受信任网关 IP（TRUSTED_PROXY_IPS，直接回车不限制）"
            if (-not [string]::IsNullOrWhiteSpace($inputIps)) {
                Set-EnvValue -EnvPath $envPath -Key "TRUSTED_PROXY_IPS" -Value "$inputIps".Trim()
            }
        }
    }

    Set-EnvValue -EnvPath $envPath -Key "AUTH_MODE" -Value $targetMode
    Write-Log "已更新 .env: AUTH_MODE=$targetMode" "OK"

    $ctx = Resolve-DockerContext
    if ($targetMode -eq "gateway" -and $ctx.Mode) {
        Ensure-LanGatewayAccess -Ctx $ctx
    }

    if (Confirm-Action "是否立即重建并重启 kb-server 与 kb-agent 使新认证模式生效？") {
        if (-not $ctx.Mode) { $ctx = Resolve-DockerContext }
        $prefix = Get-ComposePrefix -Ctx $ctx
        Invoke-DockerCommand -Ctx $ctx -Command "$prefix up -d --force-recreate kb-server kb-agent"
        $ok = Wait-ServicesHealthy -MaxWaitSec 120
        if ($ok) { Write-Log "已切换至 AUTH_MODE=$targetMode 并健康就绪。" "OK" }
    }
}

function Invoke-UpdateLlmConfig {
    Write-Log "更新 General-KB 外部 LLM 推理服务配置（热更新，写入 app_config.db）..." "STEP"
    $cfgDb = Join-Path $RepoRoot "data\server\app_config.db"
    if (-not (Test-Path $cfgDb)) {
        Write-Log "尚未找到配置数据库 ($cfgDb)，请先在主菜单选择 [1] 执行首次一键部署。" "WARN"
        return
    }

    $pyInfo = Find-WorkingPython
    $useWslPy = $false
    $wslDistroForPy = ""
    if (-not $pyInfo) {
        $distros = Get-WslDistros
        if ($distros.Count -gt 0) {
            $wslDistroForPy = if ($distros -contains "Ubuntu") { "Ubuntu" } else { $distros[0] }
            $useWslPy = $true
        } else {
            Write-Log "未检测到可用的 Python 3（宿主机与 WSL2 均未就绪），无法读写 app_config.db。也可直接登录 /admin 管理后台修改 LLM 配置。" "ERROR"
            return
        }
    }

    $invokePyHelper = {
        param([string]$PySource, [string[]]$ExtraArgs)
        $b64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes(($PySource -replace "`r`n", "`n")))
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            if ($useWslPy) {
                $argParts = ($ExtraArgs | ForEach-Object { "'" + ($_ -replace "'", "'\''") + "'" }) -join " "
                $out = (& wsl.exe -d $wslDistroForPy -u root -- bash -c "echo '$b64' | base64 -d | python3 - $argParts" 2>&1 | ForEach-Object { $_.ToString() }) -join "`n"
                return @{ ExitCode = $LASTEXITCODE; Output = $out.Trim() }
            } else {
                $runner = "import base64, sys; code = base64.b64decode(sys.argv[1]).decode('utf-8'); sys.argv = ['manage_llm.py'] + sys.argv[2:]; exec(compile(code, 'manage_llm.py', 'exec'), {'__name__': '__main__'})"
                $allArgs = @("-c", $runner, $b64) + $ExtraArgs
                $out = (& $pyInfo.Exe @allArgs 2>&1 | ForEach-Object { $_.ToString() }) -join "`n"
                return @{ ExitCode = $LASTEXITCODE; Output = $out.Trim() }
            }
        } finally {
            $ErrorActionPreference = $prevEap
        }
    }

    $dbArgPath = if ($useWslPy) { Convert-ToWslPath $cfgDb } else { $cfgDb }

    $readPy = @'
import json, sqlite3, sys
db_path = sys.argv[1]
conn = sqlite3.connect(db_path, timeout=5.0)
try:
    row = conn.execute("SELECT version, config_json FROM app_config_state WHERE id = 1").fetchone()
    if not row:
        print("EMPTY_STATE")
        sys.exit(2)
    ver, raw = row[0], row[1]
    cfg = json.loads(raw)
    llm = cfg.get("llm") or {}
    out = {
        "version": int(ver),
        "base_url": str(llm.get("base_url") or ""),
        "model_name": str(llm.get("model_name") or ""),
        "api_key": str(llm.get("api_key") or ""),
        "request_timeout": float(llm.get("request_timeout") or 120.0),
    }
    print(json.dumps(out, ensure_ascii=False))
finally:
    conn.close()
'@
    $readRes = & $invokePyHelper $readPy @($dbArgPath)
    if ($readRes.ExitCode -ne 0) {
        Write-Log "读取当前 LLM 配置失败: $($readRes.Output)" "ERROR"
        return
    }
    try {
        $cur = $readRes.Output | ConvertFrom-Json
    } catch {
        Write-Log "解析当前 LLM 配置失败: $($readRes.Output)" "ERROR"
        return
    }

    $maskKey = {
        param([string]$k)
        if ([string]::IsNullOrWhiteSpace($k)) { return "未设置(本地免Key)" }
        if ($k.Length -le 8) { return ("*" * $k.Length) }
        return ($k.Substring(0, 4) + "****" + $k.Substring($k.Length - 4))
    }

    Write-Host ""
    Write-Log "当前 LLM 配置（版本 v$($cur.version)）：" "INFO"
    Write-Host "    API 地址     : $($cur.base_url)" -ForegroundColor White
    Write-Host "    模型名称     : $($cur.model_name)" -ForegroundColor White
    Write-Host "    API Key      : $(& $maskKey $cur.api_key)" -ForegroundColor White
    Write-Host "    超时秒数     : $($cur.request_timeout)s" -ForegroundColor White
    Write-Host ""
    Write-Host "  常用地址参考：DeepSeek=https://api.deepseek.com/v1 | 阿里云百炼=https://dashscope.aliyuncs.com/compatible-mode/v1" -ForegroundColor DarkGray
    Write-Host "                智谱=https://open.bigmodel.cn/api/paas/v4 | 硅基流动=https://api.siliconflow.cn/v1 | 本地=http://host.docker.internal:8081/v1" -ForegroundColor DarkGray
    Write-Host "  （直接回车保持当前值不变；API Key 输入 CLEAR 可清空为本地免鉴权）" -ForegroundColor DarkCyan
    Write-Host ""

    $inUrl = Read-Host "  请输入新的 LLM API 地址 [当前: $($cur.base_url)]"
    $newUrl = if ([string]::IsNullOrWhiteSpace($inUrl)) { [string]$cur.base_url } else { $inUrl.Trim() }

    $inModel = Read-Host "  请输入新的 LLM 模型名称 [当前: $($cur.model_name)]"
    $newModel = if ([string]::IsNullOrWhiteSpace($inModel)) { [string]$cur.model_name } else { $inModel.Trim() }

    $inKey = Read-Host "  请输入新的 LLM API Key [当前: $(& $maskKey $cur.api_key)]"
    if ([string]::IsNullOrWhiteSpace($inKey)) {
        $newKey = [string]$cur.api_key
    } elseif ($inKey.Trim().ToUpper() -eq "CLEAR") {
        $newKey = ""
    } else {
        $newKey = $inKey.Trim()
    }

    $inTimeout = Read-Host "  请输入请求超时秒数 (10~600) [当前: $($cur.request_timeout)]"
    $newTimeout = [double]$cur.request_timeout
    if (-not [string]::IsNullOrWhiteSpace($inTimeout)) {
        $parsedT = 0.0
        if ([double]::TryParse($inTimeout.Trim(), [ref]$parsedT) -and $parsedT -ge 10.0 -and $parsedT -le 600.0) {
            $newTimeout = $parsedT
        } else {
            Write-Log "超时秒数无效（需在 10~600 之间），保持原值 $($cur.request_timeout)s。" "WARN"
        }
    }

    if ($newUrl -eq [string]$cur.base_url -and $newModel -eq [string]$cur.model_name -and $newKey -eq [string]$cur.api_key -and $newTimeout -eq [double]$cur.request_timeout) {
        Write-Log "LLM 配置未发生变更，已取消更新。" "INFO"
        return
    }

    Write-Host ""
    Write-Log "即将写入的新 LLM 配置：" "INFO"
    Write-Host "    API 地址     : $newUrl" -ForegroundColor Cyan
    Write-Host "    模型名称     : $newModel" -ForegroundColor Cyan
    Write-Host "    API Key      : $(& $maskKey $newKey)" -ForegroundColor Cyan
    Write-Host "    超时秒数     : ${newTimeout}s" -ForegroundColor Cyan
    if (-not (Confirm-Action "确认保存并热更新至 app_config.db？")) {
        Write-Log "已取消更新 LLM 配置。" "INFO"
        return
    }

    $payloadJson = (@{
        base_url        = $newUrl
        model_name      = $newModel
        api_key         = $newKey
        request_timeout = $newTimeout
    } | ConvertTo-Json -Compress)
    $payloadB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($payloadJson))

    $writePy = @'
import base64, json, sqlite3, sys
from datetime import datetime, timezone

db_path = sys.argv[1]
patch = json.loads(base64.b64decode(sys.argv[2]).decode("utf-8"))
now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

conn = sqlite3.connect(db_path, timeout=5.0)
try:
    conn.execute("PRAGMA busy_timeout = 5000")
    row = conn.execute("SELECT version, config_json, jieba_dict_text FROM app_config_state WHERE id = 1").fetchone()
    if not row:
        print("EMPTY_STATE")
        sys.exit(2)
    old_ver, raw_cfg, jieba_txt = int(row[0]), row[1], row[2] or ""
    cfg = json.loads(raw_cfg)
    llm = cfg.setdefault("llm", {})
    llm["base_url"] = patch["base_url"]
    llm["model_name"] = patch["model_name"]
    llm["api_key"] = patch["api_key"]
    llm["request_timeout"] = float(patch["request_timeout"])
    new_ver = old_ver + 1
    new_json = json.dumps(cfg, ensure_ascii=False)
    summary = f"运维脚本更新 LLM 配置: {llm['base_url']} ({llm['model_name']})"
    conn.execute(
        "UPDATE app_config_state SET version = ?, config_json = ?, updated_by = ?, updated_at = ? WHERE id = 1",
        (new_ver, new_json, "manage_cli", now),
    )
    conn.execute(
        "INSERT OR REPLACE INTO app_config_history (version, config_json, jieba_dict_text, change_summary, updated_by, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (new_ver, new_json, jieba_txt, summary, "manage_cli", now),
    )
    conn.execute(
        "DELETE FROM app_config_history WHERE version NOT IN (SELECT version FROM app_config_history ORDER BY version DESC LIMIT 20)"
    )
    conn.commit()
    print(f"OK:{new_ver}")
finally:
    conn.close()
'@
    $writeRes = & $invokePyHelper $writePy @($dbArgPath, $payloadB64)
    if ($writeRes.ExitCode -ne 0 -or $writeRes.Output -notmatch "^OK:(\d+)") {
        Write-Log "写入 app_config.db 失败: $($writeRes.Output)" "ERROR"
        return
    }
    $newVer = $Matches[1]
    Write-Log "LLM 配置已写入 app_config.db（版本 v$newVer）！" "OK"

    # 零重启热刷新：通知运行中的 kb-server 失效内存缓存并推送给 kb-agent（不重启任何容器）
    try {
        $reloadResp = Invoke-RestMethod -Uri "http://127.0.0.1:8088/internal/reload-config" -Method Post -TimeoutSec 5
        if ([int]$reloadResp.version -ge [int]$newVer) {
            Write-Log "已热刷新 kb-server 缓存并同步至 kb-agent（当前生效版本 v$($reloadResp.version)，零重启即时生效）！" "OK"
        } else {
            Write-Log "已触发缓存刷新（当前版本 v$($reloadResp.version)），请稍后核对配置状态。" "WARN"
        }
    } catch {
        $statusCode = 0
        if ($_.Exception.Response -and $_.Exception.Response.StatusCode) {
            $statusCode = [int]$_.Exception.Response.StatusCode
        }
        if ($statusCode -eq 404) {
            Write-Log "当前运行中的 kb-server 镜像尚未包含热刷新接口 (/internal/reload-config)，请执行一次「重新构建并重启」后即可支持永久零重启热更新。" "WARN"
        } else {
            Write-Log "kb-server 当前未运行，配置已保存，下次启动容器时自动生效。" "INFO"
        }
    }
    Test-ExternalLlm -BaseUrl $newUrl -ApiKey $newKey
}

function Invoke-ShowStatus {
    Write-Log "查询 General-KB 运行状态与健康接口..." "STEP"
    $envPath = Join-Path $RepoRoot ".env"
    $curAuth = Get-EnvValue -EnvPath $envPath -Key "AUTH_MODE" -Default "local"
    $ctx = Resolve-DockerContext
    if ($ctx.Mode) {
        Write-Log "Docker 环境: $($ctx.Mode) $(if ($ctx.WslDistro) { "($($ctx.WslDistro))" }) | 加速模式: $(if ($ctx.UseCpuMode) { 'CPU' } else { 'GPU' }) | 认证模式: $curAuth" "INFO"
        Invoke-DockerCommand -Ctx $ctx -Command "docker compose ps"
    } else {
        Write-Log "未检测到运行中的 Docker 环境。" "WARN"
    }
    foreach ($ep in @(
        @{ Name = "Infinity  (:7997)"; Url = "http://127.0.0.1:7997/health"; Raw = $true },
        @{ Name = "KB-Server (:8088)"; Url = "http://127.0.0.1:8088/health"; Raw = $false },
        @{ Name = "KB-Agent  (:8090)"; Url = "http://127.0.0.1:8090/health"; Raw = $false }
    )) {
        try {
            if ($ep.Raw) {
                $r = Invoke-WebRequest -Uri $ep.Url -TimeoutSec 3 -UseBasicParsing
                Write-Log "$($ep.Name) -> HTTP $($r.StatusCode)" "OK"
            } else {
                $res = Invoke-RestMethod -Uri $ep.Url -TimeoutSec 3
                Write-Log "$($ep.Name) -> status=$($res.status)" "OK"
            }
        } catch {
            Write-Log "$($ep.Name) -> 未就绪或启动失败（请查看 docker compose logs）" "WARN"
        }
    }
    Test-ExternalLlm
    Show-AccessUrls
}

function Invoke-Dispatch {
    param([string]$Act)
    try {
        switch ($Act) {
            "deploy"    { Invoke-EnvCheckAndDeploy }
            "check"     { Invoke-EnvCheckAndDeploy -CheckOnlyMode }
            "start"     { Invoke-StartServices }
            "stop"      { Invoke-StopServices }
            "restart"   { Invoke-RestartServices }
            "rebuild"   { Invoke-RebuildServices }
            "status"     { Invoke-ShowStatus }
            "auth-mode"  { Invoke-SwitchAuthMode }
            "llm-config" { Invoke-UpdateLlmConfig }
        }
    } catch {
        Write-Log "执行失败: $($_.Exception.Message)" "ERROR"
    }
}

# ==============================================================================
# 主入口：命令行直达 或 交互式导航菜单
# ==============================================================================
if ($Action -ne "menu") {
    Invoke-Dispatch -Act $Action
    exit 0
}

while ($true) {
    $envPath = Join-Path $RepoRoot ".env"
    $curAuth = Get-EnvValue -EnvPath $envPath -Key "AUTH_MODE" -Default "未初始化"
    Write-Host ""
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "  General-KB Windows 统一运维控制台" -NoNewline -ForegroundColor Cyan
    Write-Host "  [认证: $curAuth]" -ForegroundColor Yellow
    Write-Host "============================================================" -ForegroundColor Cyan
    Write-Host "  [1] " -NoNewline -ForegroundColor Green
    Write-Host "首次一键部署" -NoNewline -ForegroundColor Green
    Write-Host "（环境检查 / 配置向导 / 数据库初始化 / 模型 / 启动）" -ForegroundColor Gray

    Write-Host "  [2] " -NoNewline -ForegroundColor Green
    Write-Host "启动服务" -NoNewline -ForegroundColor White
    Write-Host "（自动适配 GPU / CPU 模式）" -ForegroundColor DarkGray

    Write-Host "  [3] " -NoNewline -ForegroundColor Red
    Write-Host "停止服务" -NoNewline -ForegroundColor Red
    Write-Host "（安全停止，保留全部数据）" -ForegroundColor DarkGray

    Write-Host "  [4] " -NoNewline -ForegroundColor Yellow
    Write-Host "重启服务" -NoNewline -ForegroundColor Yellow
    Write-Host "（不重新构建镜像）" -ForegroundColor DarkGray

    Write-Host "  [5] " -NoNewline -ForegroundColor Blue
    Write-Host "重新构建并重启" -NoNewline -ForegroundColor Cyan
    Write-Host "（拉取新代码后使用）" -ForegroundColor DarkGray

    Write-Host "  ----------------------------------------------------------" -ForegroundColor DarkGray

    Write-Host "  [6] " -NoNewline -ForegroundColor Cyan
    Write-Host "查看服务状态、健康检查与外部 LLM 连通性" -ForegroundColor White

    Write-Host "  [7] " -NoNewline -ForegroundColor Cyan
    Write-Host "仅环境预检" -NoNewline -ForegroundColor White
    Write-Host "（只读检查，不动配置与容器）" -ForegroundColor DarkGray

    Write-Host "  [8] " -NoNewline -ForegroundColor Magenta
    Write-Host "切换认证模式" -NoNewline -ForegroundColor Magenta
    Write-Host "（local 独立登录 / gateway 统一网关）" -ForegroundColor DarkGray

    Write-Host "  [9] " -NoNewline -ForegroundColor Cyan
    Write-Host "更新 LLM 配置" -NoNewline -ForegroundColor Cyan
    Write-Host "（修改 API 地址 / 模型名 / API Key，热更新生效）" -ForegroundColor DarkGray

    Write-Host "  [0] 退出" -ForegroundColor DarkGray
    Write-Host "============================================================" -ForegroundColor Cyan

    $sel = Read-Host "请选择操作 [0-9]"
    Write-Host ""
    switch ("$sel".Trim()) {
        "1" { Invoke-Dispatch -Act "deploy" }
        "2" { Invoke-Dispatch -Act "start" }
        "3" { Invoke-Dispatch -Act "stop" }
        "4" { Invoke-Dispatch -Act "restart" }
        "5" { Invoke-Dispatch -Act "rebuild" }
        "6" { Invoke-Dispatch -Act "status" }
        "7" { Invoke-Dispatch -Act "check" }
        "8" { Invoke-Dispatch -Act "auth-mode" }
        "9" { Invoke-Dispatch -Act "llm-config" }
        "0" { Write-Host "已退出 General-KB 运维工具。" -ForegroundColor DarkGray; exit 0 }
        default { Write-Host "[WARN] 无效选项，请输入 0~9 之间的数字。" -ForegroundColor Yellow }
    }
    Write-Host ""
    Read-Host "按回车键返回主菜单" | Out-Null
}
