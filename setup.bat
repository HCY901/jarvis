@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title JARVIS Kurulum

echo.
echo ========================================
echo    J.A.R.V.I.S  Windows Kurulum
echo ========================================
echo.

rem --- Python bul (py launcher veya PATH) ---
set "PY="
py -3.13 -c "import sys" >nul 2>&1 && set "PY=py -3.13"
if not defined PY ( py -3.12 -c "import sys" >nul 2>&1 && set "PY=py -3.12" )
if not defined PY ( py -3.11 -c "import sys" >nul 2>&1 && set "PY=py -3.11" )
if not defined PY (
    python -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>&1 && set "PY=python"
)
if not defined PY (
    echo [HATA] Python 3.11 veya daha yeni bir surum bulunamadi.
    echo        https://www.python.org/downloads/windows/ adresinden kurun
    echo        ve kurulumda "Add python.exe to PATH" kutusunu isaretleyin.
    pause
    exit /b 1
)
echo [OK] Python: %PY%

rem --- Sanal ortam ---
if not exist "venv\Scripts\python.exe" (
    echo Sanal ortam olusturuluyor...
    %PY% -m venv venv
    if errorlevel 1 (
        echo [HATA] Sanal ortam olusturulamadi.
        pause
        exit /b 1
    )
)

echo Paketler yukleniyor (birkac dakika surebilir)...
"venv\Scripts\python.exe" -m pip install --upgrade pip -q
"venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [HATA] Paket kurulumu basarisiz oldu. Internet baglantinizi kontrol edin.
    pause
    exit /b 1
)

rem --- API anahtar dosyasi ---
if not exist "config\api_keys.json" (
    copy /y "config\api_keys.example.json" "config\api_keys.json" >nul
    echo [OK] config\api_keys.json olusturuldu - Gemini API anahtarini uygulamada girebilirsiniz.
)

echo.
echo ========================================
echo    Kurulum tamamlandi!
echo    Baslatmak icin run.bat dosyasina cift tiklayin.
echo ========================================
echo.
set /p CHOICE="Simdi baslatilsin mi? (e/h): "
if /i "%CHOICE%"=="e" call "%~dp0run.bat"
endlocal
