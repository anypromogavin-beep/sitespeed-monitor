# 注册 Windows 计划任务，定时执行 run.ps1
# 用法:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\register-task.ps1                     # 默认每 60 分钟
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\register-task.ps1 -IntervalMinutes 30
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\register-task.ps1 -Graphite
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\register-task.ps1 -Unregister          # 删除任务
# 注意: Docker Desktop 需要用户登录才运行，所以任务以当前用户"仅登录时运行"。

param(
    [int]$IntervalMinutes = 60,
    [switch]$Graphite,
    [switch]$Unregister,
    [string]$TaskName = "SitespeedMonitor"
)

if ($Unregister) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "已删除计划任务 $TaskName"
    return
}

$script = Join-Path $PSScriptRoot "run.ps1"
$argLine = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
if ($Graphite) { $argLine += " -Graphite" }

$action  = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argLine -WorkingDirectory $PSScriptRoot
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) `
    -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
    -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 2)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "已注册计划任务 $TaskName：每 $IntervalMinutes 分钟执行一次（1 分钟后首次运行）"
