@echo off
REM ============================================================
REM General-KB Windows 一键启动脚本（自动兼容 Docker Desktop / WSL2 及 GPU / CPU 模式）
REM ============================================================
chcp 65001 >nul
cd /d "%~dp0..\.."

set "COMPOSE_ARGS="
nvidia-smi >nul 2>&1
if not %ERRORLEVEL%==0 (
    echo [INFO] 未检测到 NVIDIA 显卡，自动启用 CPU 兼容模式 ^(docker-compose.cpu.yml^)...
    set "COMPOSE_ARGS=-f docker-compose.yml -f docker-compose.cpu.yml"
)

where docker >nul 2>&1
if %ERRORLEVEL%==0 (
    docker info >nul 2>&1
    if %ERRORLEVEL%==0 (
        echo [INFO] 检测到宿主机 Docker Desktop，正在启动全部容器...
        docker compose %COMPOSE_ARGS% up -d
        docker compose ps
        goto :done
    )
)

echo [INFO] 通过 WSL2 Linux Docker Engine 启动全部容器...
powershell -NoProfile -Command "$p=(Get-Location).Path; $d=$p.Substring(0,1).ToLower(); $r=$p.Substring(2).Replace('\','/'); $distros=(wsl -l -q 2>$null | ForEach-Object { ($_ -replace [char]0,'').Trim() } | Where-Object { $_ -and $_ -notmatch '^docker-desktop' }); $t=$distros | Select-Object -First 1; if(-not $t){ Write-Host '[ERROR] 未检测到可用的 WSL2 发行版' -ForegroundColor Red; exit 1 }; Write-Host ('[INFO] 使用 WSL2 发行版: ' + $t); $hasCtk=(wsl -d $t -u root -- bash -c 'command -v nvidia-ctk >/dev/null 2>&1 && echo OK' 2>$null); $argsStr=if($env:COMPOSE_ARGS -or ($hasCtk -notmatch 'OK')){ '-f docker-compose.yml -f docker-compose.cpu.yml' } else { '' }; wsl -d $t -u root -- bash -c \"cd '/mnt/$d$r' && (docker info >/dev/null 2>&1 || service docker start) && docker compose $argsStr up -d && docker compose ps\""

:done
echo.
echo   智能问答台 (/chat) : http://localhost:8090/
echo   管理控制台 (/admin): http://localhost:8088/admin
echo   MCP SSE 接入点     : http://localhost:8088/mcp/sse
pause
