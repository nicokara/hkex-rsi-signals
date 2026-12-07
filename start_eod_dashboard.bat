@echo off
cd /d "%~dp0"
echo Starting Standalone Free HK EOD RSI Dashboard Server (port 8767)...
if exist ".\.venv\Scripts\python.exe" (
    ".\.venv\Scripts\python.exe" -m src.app.server --port 8767
) else if exist "..\.venv\Scripts\python.exe" (
    "..\.venv\Scripts\python.exe" -m src.app.server --port 8767
) else (
    python -m src.app.server --port 8767
)
pause
