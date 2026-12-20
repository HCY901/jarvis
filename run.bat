@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title JARVIS

if not exist "venv\Scripts\python.exe" (
    echo Ilk calistirma: kurulum yapiliyor...
    call "%~dp0setup.bat"
    exit /b
)

set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
"venv\Scripts\python.exe" main.py
if errorlevel 1 (
    echo.
    echo [HATA] JARVIS beklenmedik sekilde kapandi. Yukaridaki mesaji kontrol edin.
    pause
)
endlocal
