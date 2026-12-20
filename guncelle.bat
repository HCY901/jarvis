@echo off
rem Programa girmeden guncelleme: JARVIS kapaliyken cift tiklayin.
chcp 65001 >nul
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
    echo Once setup.bat calistirilmali.
    pause
    exit /b 1
)
"venv\Scripts\python.exe" -c "import updater; s,i=updater.check_status(); print('Durum:', s, i); ok,m=(updater.apply_update() if s=='update' else (True,'Zaten guncel.')); print(m)"
echo.
pause
