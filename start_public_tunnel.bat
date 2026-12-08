@echo off
cd /d "%~dp0server"
if not exist ".venv\Scripts\python.exe" (
    echo [Setup] Creating Python virtual environment...
    python -m venv .venv
    .venv\Scripts\pip.exe install -r requirements.txt
)
.venv\Scripts\python.exe launch_public.py %*
echo.
echo Server stopped. Press any key to close.
pause >nul
