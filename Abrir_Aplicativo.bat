@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" "src\main.py"
) else (
    echo Ambiente virtual nao encontrado. Execute a configuracao primeiro.
    pause
)
