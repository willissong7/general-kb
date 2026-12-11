@echo off
chcp 65001 >nul
REM General-KB Windows Unified Entrypoint (Double-click for interactive menu)
REM CLI shortcuts: manage.bat [deploy|start|stop|restart|status|check|lan]
if "%~1"=="" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0manage.ps1"
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0manage.ps1" -Action %*
)
