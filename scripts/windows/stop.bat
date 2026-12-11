@echo off
REM ============================================================
REM General-KB Windows 一键停止脚本（自动兼容 Docker Desktop / WSL2）
REM ============================================================
chcp 65001 >nul
cd /d "%~dp0..\.."

where docker >nul 2>&1
if %ERRORLEVEL%==0 (
    docker info >nul 2>&1
    if %ERRORLEVEL%==0 (
        echo [INFO] 检测到宿主机 Docker Desktop，正在安全停止全部容器...
        docker compose down
        goto :done
    )
)

echo [INFO] 通过 WSL2 Linux Docker Engine 安全停止全部容器...
powershell -NoProfile -Command "$p=(Get-Location).Path; $d=$p.Substring(0,1).ToLower(); $r=$p.Substring(2).Replace('\','/'); $distros=(wsl -l -q 2>$null | ForEach-Object { ($_ -replace [char]0,'').Trim() } | Where-Object { $_ -and $_ -notmatch '^docker-desktop' }); $t=$distros | Select-Object -First 1; if(-not $t){ Write-Host '[ERROR] 未检测到可用的 WSL2 发行版' -ForegroundColor Red; exit 1 }; Write-Host ('[INFO] 使用 WSL2 发行版: ' + $t); wsl -d $t -u root -- bash -c \"cd '/mnt/$d$r' && docker compose down\""

:done
echo [ OK ] 已安全停止（本地向量数据、模型与会话记录均保留在 data/ 目录）。
pause
