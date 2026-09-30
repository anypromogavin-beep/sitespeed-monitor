@echo off
rem PageSpeed 周报：检测 + 发邮件
rem 手动双击运行：显示进度，结束后按任意键关闭窗口
rem 任务计划运行：加参数 /nopause，结束后自动退出（避免窗口一直挂着）
rem 注意：本文件需保存为 GBK(ANSI) 编码；不要加 chcp 65001，否则控制台字体切到 Consolas 无法显示中文
cd /d "%~dp0"
title PageSpeed 周报 - 运行中
set PYTHONUNBUFFERED=1
set "RESULT=成功"
set "CODE=0"

echo ============================================================
echo  PageSpeed 周报  开始时间 %date% %time:~0,8%
echo ============================================================
echo.
echo [步骤 1/2] 检测页面性能...
echo.
python psi_monitor.py
if errorlevel 1 (
    set "RESULT=失败：检测步骤出错，未发送邮件"
    set "CODE=1"
    goto :end
)

echo.
echo [步骤 2/2] 生成并发送邮件...
echo.
python send_report.py
if errorlevel 1 (
    set "RESULT=失败：邮件发送出错"
    set "CODE=1"
)

:end
echo.
echo ============================================================
echo  结果：%RESULT%
echo  结束时间 %date% %time:~0,8%
echo ============================================================
title PageSpeed 周报 - %RESULT%
if /i not "%~1"=="/nopause" (
    echo.
    echo 按任意键关闭窗口...
    pause >nul
)
exit /b %CODE%
