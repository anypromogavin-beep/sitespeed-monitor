@echo off
rem PageSpeed + WebPageTest 合并周报：两边同时检测 + 发一封邮件
rem 手动双击运行：显示进度，结束后按任意键关闭窗口
rem 任务计划运行：加参数 /nopause，结束后自动退出
rem 其余参数原样传给 perf_report.py，例如 --preview、--to a@x.com
rem 注意：本文件需保存为 GBK(ANSI) 编码
cd /d "%~dp0"
title PageSpeed and WebPageTest 周报 - 运行中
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
echo  PageSpeed and WebPageTest 周报  开始时间 %date% %time:~0,8%
echo ============================================================
echo.
python perf_report.py%ARGS%
set "CODE=%errorlevel%"
if "%CODE%"=="0" (set "RESULT=成功") else (set "RESULT=有失败，详见上方输出")

echo.
echo ============================================================
echo  结果：%RESULT%
echo  结束时间 %date% %time:~0,8%
echo ============================================================
title PageSpeed and WebPageTest 周报 - %RESULT%
if not defined NOPAUSE (
    echo.
    echo 按任意键关闭窗口...
    pause >nul
)
exit /b %CODE%
