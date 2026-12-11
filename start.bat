@echo off
chcp 65001 >nul
REM General-KB Windows Unified Entrypoint (Double-click for interactive menu)
REM CLI shortcuts: start.bat [deploy|start|stop|restart|rebuild|status|check|auth-mode|lan]
if "%~1"=="" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\manage.ps1"
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\manage.ps1" -Action %*
)
