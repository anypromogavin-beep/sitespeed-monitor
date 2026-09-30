@echo off
rem PageSpeed + WebPageTest combined report: run both checks at the same time and send one email
rem Double-click: shows progress, press any key to close when finished
rem Task Scheduler: add /nopause so the window closes automatically
rem Other arguments are passed to perf_report.py, e.g. --preview, --to a@x.com
rem This file is plain ASCII on purpose, so it displays correctly on any system language
cd /d "%~dp0"
title PageSpeed and WebPageTest report - running
set PYTHONUNBUFFERED=1

set "NOPAUSE="
set "ARGS="
:parse
if "%~1"=="" goto :run
if /i "%~1"=="/nopause" (set "NOPAUSE=1") else (set ARGS=%ARGS% %1)
shift
goto :parse

:run
echo ============================================================
echo  PageSpeed and WebPageTest report   Start %date% %time:~0,8%
echo ============================================================
echo.
python perf_report.py%ARGS%
set "CODE=%errorlevel%"
if "%CODE%"=="0" (set "RESULT=SUCCESS") else (set "RESULT=FAILED - see output above or logs\perf-*.log")

echo.
echo ============================================================
echo  Result: %RESULT%
echo  End %date% %time:~0,8%
echo ============================================================
title PageSpeed and WebPageTest report - %RESULT%
if not defined NOPAUSE (
    echo.
    echo Press any key to close...
    pause >nul
)
exit /b %CODE%
