@echo off
chcp 65001 >nul
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\configure_a02_ai.ps1"
set "moduleaExitCode=%errorlevel%"
pause
exit /b %moduleaExitCode%
