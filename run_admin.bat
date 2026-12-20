@echo off
rem JARVIS'i yonetici olarak baslatir (UAC onayi ister) - tum islemler yonetici yetkisiyle calisir.
net session >nul 2>&1
if %errorlevel% neq 0 (
    powershell -NoProfile -Command "Start-Process -FilePath '%~dp0run.bat' -Verb RunAs"
    exit /b
)
call "%~dp0run.bat"
