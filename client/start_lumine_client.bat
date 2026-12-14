@echo off
setlocal EnableExtensions DisableDelayedExpansion

rem Use the project's environment; the client loads .env and config.json itself.
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo ERROR: The client Python environment is missing.
    echo Run: powershell -ExecutionPolicy Bypass -File "%~dp0install.ps1"
    pause
    exit /b 1
)

rem Keep relative log paths under client/, even when launched from another folder.
pushd "%~dp0" || exit /b 1
"%~dp0.venv\Scripts\python.exe" -u "%~dp0run.py" --game soc_pbs3_cn %*
set "client_exit_code=%errorlevel%"
popd

if not "%client_exit_code%"=="0" (
    echo.
    echo Lumine client exited with code %client_exit_code%. See the error above.
    pause
)
exit /b %client_exit_code%
