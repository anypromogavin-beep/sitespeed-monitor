# 从 GitHub Actions 下载 sitespeed.io 测速报告到本机，并汇总 Speed Index 到 history.csv
# 前提: 在环境变量 GH_TOKEN 里放一个 GitHub Fine-grained Token(只授权本仓库，权限 Actions: Read-only)
# 用法:
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\fetch-results.ps1              # 下载最近 10 次
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\fetch-results.ps1 -Count 30
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\fetch-results.ps1 -SkipDownload   # 不联网，只重新汇总已下载的报告
# 输出:
#   downloads\sitespeed-gh-<运行号>\   每次运行的完整报告(已下载过的跳过)
#   history.csv                        所有已下载运行的 Speed Index 汇总，可直接用 Excel 打开

param(
    [string]$Repo = "anypromogavin-beep/sitespeed-monitor",
    [int]$Count = 10,
    [string]$Token = $env:GH_TOKEN,
    [switch]$SkipDownload
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$root = $PSScriptRoot
$dl = Join-Path $root "downloads"
New-Item -ItemType Directory -Force -Path $dl | Out-Null

# Windows PowerShell 5.1 的 ConvertFrom-Json 有 2MB 上限，大 JSON 改用 JavaScriptSerializer
function Read-Json([string]$Path) {
    $text = [IO.File]::ReadAllText($Path)
    if ($PSVersionTable.PSVersion.Major -ge 6) { return $text | ConvertFrom-Json }
    Add-Type -AssemblyName System.Web.Extensions
    $s = New-Object System.Web.Script.Serialization.JavaScriptSerializer
    $s.MaxJsonLength = [int]::MaxValue
    return $s.DeserializeObject($text)
}

# 1. 下载最近的报告
if (-not $SkipDownload) {
    if (-not $Token) { $Token = $env:GITHUB_TOKEN }
    if (-not $Token) { throw "未找到 GitHub Token，请先设置环境变量 GH_TOKEN" }

    $headers = @{
        Authorization          = "Bearer $Token"
        Accept                 = "application/vnd.github+json"
        "X-GitHub-Api-Version" = "2022-11-28"
        "User-Agent"           = "sitespeed-monitor"
    }

    $resp = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/actions/artifacts?per_page=100" -Headers $headers
    $artifacts = $resp.artifacts |
        Where-Object { $_.name -like "sitespeed-gh-*" -and -not $_.expired } |
        Sort-Object created_at -Descending |
        Select-Object -First $Count
} else {
    $artifacts = @()
}

foreach ($a in $artifacts) {
    $dest = Join-Path $dl $a.name
    if (Test-Path $dest) { Write-Host "已下载过，跳过: $($a.name)"; continue }

    $zip = Join-Path $dl "$($a.name).zip"
    Write-Host ("下载 {0} ({1:N1} MB)" -f $a.name, ($a.size_in_bytes / 1MB))
    Invoke-WebRequest -Uri $a.archive_download_url -Headers $headers -OutFile $zip -UseBasicParsing
    Expand-Archive -Path $zip -DestinationPath $dest -Force
    Remove-Item $zip
    $a | ConvertTo-Json -Depth 5 | Set-Content -Path (Join-Path $dest "artifact.json") -Encoding UTF8
}

# 2. 汇总所有已下载的报告
$rows = foreach ($d in Get-ChildItem $dl -Directory) {
    $metaFile = Join-Path $d.FullName "artifact.json"
    $time = if (Test-Path $metaFile) {
        ([datetime](Get-Content $metaFile -Raw | ConvertFrom-Json).created_at).ToString("yyyy-MM-dd HH:mm")
    } else { "" }

    foreach ($view in "first-view", "repeat-view") {
        Get-ChildItem -Path $d.FullName -Recurse -Filter "browsertime.pageSummary.json" |
            Where-Object { $_.FullName -match "\\$view\\" } |
            ForEach-Object {
                $j = Read-Json $_.FullName
                $vm = $j.statistics.visualMetrics
                [pscustomobject]@{
                    Run               = $d.Name -replace "^sitespeed-", ""
                    Time              = $time
                    View              = $view
                    Url               = $j.info.url
                    SpeedIndex        = $vm.SpeedIndex.median
                    FirstVisualChange = $vm.FirstVisualChange.median
                    LastVisualChange  = $vm.LastVisualChange.median
                }
            }
    }
}

if (-not $rows) {
    Write-Warning "没有可汇总的数据（报告里没有 browsertime.pageSummary.json，早于开启 analysisstorer 的运行会是这样）"
    exit 0
}

$rows = $rows | Sort-Object Time, View
$csv = Join-Path $root "history.csv"
$rows | Export-Csv -Path $csv -NoTypeInformation -Encoding UTF8
$rows | Format-Table -AutoSize
Write-Host "已汇总 $(@($rows).Count) 行到 $csv"
