@echo off
setlocal
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_ssh_tunnel.ps1" %*
set "tunnel_exit_code=%errorlevel%"
if not "%tunnel_exit_code%"=="0" pause
exit /b %tunnel_exit_code%
