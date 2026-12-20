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

set "PYVER=3.13.7"
set "PYURL=https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-amd64.exe"
set "PRIVDIR=%~dp0python313"
set "PY="

rem --- 1) Uygulamanin kendi Python'u varsa onu kullan ---
if exist "%PRIVDIR%\python.exe" set "PY="%PRIVDIR%\python.exe""

rem --- 2) Sistemde uygun surum (3.11 - 3.13) ara (JARVIS_FORCE_PRIVATE=1 ile atlanir) ---
if not defined PY if not "%JARVIS_FORCE_PRIVATE%"=="1" (
    py -3.13 -c "import tkinter" >nul 2>&1 && set "PY=py -3.13"
)
if not defined PY if not "%JARVIS_FORCE_PRIVATE%"=="1" (
    py -3.12 -c "import tkinter" >nul 2>&1 && set "PY=py -3.12"
)
if not defined PY if not "%JARVIS_FORCE_PRIVATE%"=="1" (
    py -3.11 -c "import tkinter" >nul 2>&1 && set "PY=py -3.11"
)
if not defined PY if not "%JARVIS_FORCE_PRIVATE%"=="1" (
    python -c "import sys,tkinter; sys.exit(0 if (3,11)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>&1 && set "PY=python"
)

rem --- 3) Uygun Python yok: kendi klasorumuze Python kur (yonetici izni gerekmez, diger Python'lara dokunmaz) ---
if not defined PY (
    echo Uygun bir Python bulunamadi. Python %PYVER% JARVIS klasorune kuruluyor...
    echo ^(Diger Python surumlerinize dokunulmaz, yonetici izni gerekmez.^)
    set "PYINST=%TEMP%\jarvis-python-installer.exe"
    powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $ProgressPreference='SilentlyContinue'; Invoke-WebRequest -UseBasicParsing -Uri '%PYURL%' -OutFile '%TEMP%\jarvis-python-installer.exe'"
    if not exist "%TEMP%\jarvis-python-installer.exe" (
        echo.
        echo [HATA] Python indirilemedi. Internet baglantinizi kontrol edip setup.bat'i tekrar calistirin.
        pause
        exit /b 1
    )
    "%TEMP%\jarvis-python-installer.exe" /quiet InstallAllUsers=0 TargetDir="%PRIVDIR%" PrependPath=0 Include_launcher=0 Include_test=0 Include_doc=0 Include_pip=1 Include_tcltk=1 Shortcuts=0 AssociateFiles=0
    del /q "%TEMP%\jarvis-python-installer.exe" >nul 2>&1
    if not exist "%PRIVDIR%\python.exe" (
        echo.
        echo [HATA] Python kurulumu tamamlanamadi. setup.bat'i tekrar calistirin.
        pause
        exit /b 1
    )
    set "PY="%PRIVDIR%\python.exe""
)
echo [OK] Python: %PY%

rem --- Mevcut sanal ortam uyumsuz bir Python ile olusturulduysa yeniden olustur ---
if exist "venv\Scripts\python.exe" (
    "venv\Scripts\python.exe" -c "import sys; sys.exit(0 if (3,11)<=sys.version_info[:2]<=(3,13) else 1)" >nul 2>&1
    if errorlevel 1 (
        echo Eski sanal ortam uyumsuz, yeniden olusturuluyor...
        rmdir /s /q venv
    )
)

if not exist "venv\Scripts\python.exe" (
    echo Sanal ortam olusturuluyor...
    %PY% -m venv venv
    if errorlevel 1 (
        echo [HATA] Sanal ortam olusturulamadi.
        pause
        exit /b 1
    )
)

echo Paketler yukleniyor ^(birkac dakika surebilir^)...
"venv\Scripts\python.exe" -m pip install --upgrade pip -q
"venv\Scripts\python.exe" -m pip install -r requirements.txt -q
if errorlevel 1 (
    echo.
    echo [HATA] Paket kurulumu basarisiz oldu. Internet baglantinizi kontrol edip setup.bat'i tekrar calistirin.
    pause
    exit /b 1
)

rem --- API anahtar dosyasi ---
if not exist "config\api_keys.json" (
    copy /y "config\api_keys.example.json" "config\api_keys.json" >nul
)

echo.
echo ========================================
echo    Kurulum tamamlandi!
echo    Baslatmak icin run.bat dosyasina cift tiklayin.
echo ========================================
echo.
if "%JARVIS_NO_PROMPT%"=="1" exit /b 0
set /p CHOICE="Simdi baslatilsin mi? (e/h): "
if /i "%CHOICE%"=="e" call "%~dp0run.bat"
endlocal
