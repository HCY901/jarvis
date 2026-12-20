@echo off
rem Kullanim:  yayinla.bat 1.2.0 "Ne degisti"
rem Surum numarasini gunceller, GitHub'a yukler; kullanicilarin programi "GUNCELLE" ile yeni surumu alir.
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if "%~1"=="" (
    echo Kullanim: yayinla.bat ^<surum^> "mesaj"   ornek: yayinla.bat 1.2.0 "Yeni ozellik"
    exit /b 1
)
echo %~1> version.txt
git add -A
git commit -m "%~2 (v%~1)"
git push origin main
if errorlevel 1 ( echo [HATA] GitHub'a yuklenemedi. & exit /b 1 )
echo.
echo [OK] v%~1 yayinlandi. Kullanicilar GUNCELLE butonuyla alabilir.
endlocal
