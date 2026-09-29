# sitespeed.io 定时测速脚本（每轮分别测 First View 和 Repeat View）
# 用法:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\run.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\run.ps1 -View First     # 只测 First View(冷缓存)
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\run.ps1 -View Repeat    # 只测 Repeat View(热缓存)
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\run.ps1 -Graphite       # 同时把指标写入本地 Graphite(需先 docker compose up -d)
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\run.ps1 -KeepDays 30    # 报告保留天数
# 报告: results\<时间戳>\first-view\index.html 和 results\<时间戳>\repeat-view\index.html
# 退出码: 0=通过; 非0=性能预算不达标或执行失败(可直接给 CI 判定)

param(
    [ValidateSet("All", "First", "Repeat")]
    [string]$View = "All",
    [switch]$Graphite,
    [int]$KeepDays = 14,
    [string]$Image = "sitespeedio/sitespeed.io:latest",
    [string]$UrlFile = "urls.txt",
    [string]$ReportName = "",          # 报告目录名，默认用时间戳；Jenkins 传构建号以便归档
    [string[]]$ExtraArgs = @()         # 透传给 sitespeed.io 的额外参数，如 --budget.output junit
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$ts = if ($ReportName) { $ReportName } else { Get-Date -Format "yyyyMMdd-HHmmss" }

# 两种视图的差异：First View 直接测 URL 列表(每次迭代都是全新浏览器，即冷缓存)；
# Repeat View 用 repeat-view.mjs 先预热再测量。Graphite 命名空间分开，避免两种数据混在一起。
$views = @{
    First  = @{ Dir = "first-view";  Budget = "budget.json";        Namespace = "sitespeed_io.firstView";  Target = @($UrlFile) }
    Repeat = @{ Dir = "repeat-view"; Budget = "budget-repeat.json"; Namespace = "sitespeed_io.repeatView"; Target = @("--multi", "repeat-view.mjs") }
}
$selected = if ($View -eq "All") { @("First", "Repeat") } else { @($View) }

New-Item -ItemType Directory -Force -Path (Join-Path $root "results"), (Join-Path $root "logs") | Out-Null
Start-Transcript -Path (Join-Path (Join-Path $root "logs") "run-$ts.log") | Out-Null

$code = 0
try {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw "未找到 docker 命令，请先安装并启动 Docker Desktop"
    }

    foreach ($name in $selected) {
        $v = $views[$name]
        $out = "results/$ts/$($v.Dir)"

        $dockerArgs = @(
            "run", "--rm",
            "--shm-size=1g",
            "-e", "URL_FILE=$UrlFile",
            "-v", "${root}:/sitespeed.io",
            $Image,
            "--config", "config.json",
            "--budget.configPath", $v.Budget,
            "--outputFolder", $out
        )

        if ($Graphite) {
            # 容器内访问宿主机上的 Graphite
            $dockerArgs += @("--graphite.host", "host.docker.internal", "--graphite.port", "2003",
                             "--graphite.namespace", $v.Namespace)
        }

        $dockerArgs += $ExtraArgs
        $dockerArgs += $v.Target

        Write-Host "[$ts] 开始测速 $name View: $UrlFile"
        & docker @dockerArgs
        $viewCode = $LASTEXITCODE

        if ($viewCode -eq 0) {
            Write-Host "$name View 完成，预算全部通过。报告: $out/index.html"
        } else {
            Write-Warning "$name View 结束，退出码 $viewCode (预算不达标或执行失败)。报告: $out/index.html"
            if ($code -eq 0) { $code = $viewCode }
        }
    }

    # 清理过期报告
    Get-ChildItem (Join-Path $root "results") -Directory |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } |
        Remove-Item -Recurse -Force
    Get-ChildItem (Join-Path $root "logs") -File |
        Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$KeepDays) } |
        Remove-Item -Force
}
catch {
    # 不用 Write-Error：在 Stop 模式下它会再次抛出，导致下面的 exit $code 执行不到
    Write-Warning "执行失败: $_"
    $code = 1
}
finally {
    Stop-Transcript | Out-Null
}

exit $code
