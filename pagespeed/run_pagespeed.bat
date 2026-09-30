@echo off
rem PageSpeed only: check + send the PageSpeed report
rem (normally use ..\run_report.bat, which also runs WebPageTest and sends one combined email)
rem Double-click: shows progress, press any key to close when finished
rem Task Scheduler: add /nopause so the window closes automatically
rem This file is plain ASCII on purpose, so it displays correctly on any system language
cd /d "%~dp0"
title PageSpeed report - running
set PYTHONUNBUFFERED=1
set "RESULT=SUCCESS"
set "CODE=0"

echo ============================================================
echo  PageSpeed report   Start %date% %time:~0,8%
echo ============================================================
echo.
echo [Step 1/2] Checking page speed...
echo.
python psi_monitor.py
if errorlevel 1 (
    set "RESULT=FAILED - check step failed, email not sent"
    set "CODE=1"
    goto :end
)

echo.
echo [Step 2/2] Building and sending email...
echo.
python send_report.py
if errorlevel 1 (
    set "RESULT=FAILED - sending email failed"
    set "CODE=1"
)

:end
echo.
echo ============================================================
echo  Result: %RESULT%
echo  End %date% %time:~0,8%
echo ============================================================
title PageSpeed report - %RESULT%
if /i not "%~1"=="/nopause" (
    echo.
    echo Press any key to close...
    pause >nul
)
exit /b %CODE%
