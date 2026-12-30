@echo off
setlocal
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\pythonw.exe" set "PYTHONW=%~dp0.venv\Scripts\pythonw.exe"
if not defined PYTHONW for /f "delims=" %%P in ('python -c "import os,sys; print(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'))" 2^>nul') do set "PYTHONW=%%P"
if not exist "%PYTHONW%" (
    where pythonw.exe >nul 2>nul
    if errorlevel 1 (
        echo Could not find pythonw.exe. Install Python and add it to PATH.
        pause
        exit /b 1
    )
    set "PYTHONW=pythonw.exe"
)

start "" "%PYTHONW%" "%~dp0desktop_app.py"
