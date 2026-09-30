# pagespeed

通过 PageSpeed Insights API v5 监测 PC / Mobile 的 **Performance** 分数和 **Speed Index**，并发送 HTML 邮件周报。
检测在 Google 服务器上执行（与本机配置无关），结果与 pagespeed.web.dev 一致；内网地址无法检测。

> 平时用上一级的 `perf_report.py` / `run_report.bat`：和 WebPageTest 一起跑，发一封合并邮件。
> 本目录的 `config.json` 同时是合并邮件的配置来源（`urls`、`mail`、`report_periods`）；下面的命令用于单独运行 PageSpeed。

## 文件

| 文件 | 说明 |
|---|---|
| `config.json` | 全部配置（URL、API Key、代理、邮件），不入库 |
| `config.example.json` | 配置模板，复制为 `config.json` 后填写 |
| `psi_monitor.py` | 检测，结果追加到 `psi_results.csv` |
| `send_report.py` | 读取 CSV 生成邮件并发送 |
| `run_pagespeed.bat` | 检测 + 发邮件，可挂 Windows 任务计划 |
| `common.py` | 配置读取、代理/证书等公共逻辑 |

## 使用

```bat
python psi_monitor.py                        :: 检测 config.json 中全部 urls
python psi_monitor.py https://... --runs 1   :: 临时只测指定 URL
python send_report.py --preview              :: 只生成 report_preview.html 预览
python send_report.py                        :: 生成并发送
run_pagespeed.bat                            :: 检测 + 发送（显示进度，结束后按任意键关闭）
run_pagespeed.bat /nopause                   :: 同上，结束后自动退出（Windows 任务计划用）
```

检测时每次请求都会显示进度，例如：
`[ 5/36  11%] US Category PC     第2/3次 Performance=79  Speed Index=0.98s (18秒) | 已用 1分35秒，预计剩余 5分40秒`

## 配置项（config.json）

| 字段 | 说明 |
|---|---|
| `urls` | 要检测的页面。页面类型按 URL 识别：根路径=Home，`-p<数字>` 结尾=Detail，其余=Category |
| `site_by_domain` | 域名 → 站点，如 `anypromo.com`=US、`anypromo.ca`=CA |
| `psi_api_key` / `psi_api_key_env` | API Key；若 `psi_api_key_env` 指定的环境变量有值则优先使用 |
| `proxy` / `ca_file` | 访问 Google API 的代理（如 `http://127.0.0.1:7890`）和自定义 CA 证书 |
| `runs` | 每个 URL 每种设备检测次数，取中位数（默认 3） |
| `timeout_seconds` | 单次请求超时 |
| `output_csv` | 结果文件（相对路径以脚本目录为准） |
| `report_periods` | 邮件趋势表保留期数（同一天多次运行取最后一次）；建议不超过 10，否则合并邮件可能被 Gmail 折叠尾部 |
| `mail.smtp_host` / `smtp_port` / `security` | SMTP 服务器；`security` 可选 `ssl`（465）/ `starttls`（587）/ `none` |
| `mail.verify_cert` | 是否校验 SMTP 证书（内网自签证书可设 false） |
| `mail.username` / `password` / `password_env` | 登录账号；密码优先取 `password_env` 指定的环境变量 |
| `mail.from` / `from_name` / `subject` | 发件人、显示名、主题模板：`{week}`=ISO 周（如 `2026-W40`，周一为一周开始，按检测日期计算），`{date}`=检测日期 |
| `mail.to` / `cc` / `bcc` | 收件人数组 |

## 注意
- anypromo 直接访问对 Lighthouse 返回 403，URL 需带 `?pst=kkk`。
- 目标站返回 403 等导致页面未正常加载时，结果记为 `ERROR`（否则会得到错误页的虚高 100 分）。
- PSI 会缓存同一 URL 的近期结果，脚本每次请求自动追加 `psi_nc=<时间戳>` 参数强制重新检测；CSV 中记录的是原始 URL。
- 不带 API Key 会很快 429 限流。
- 运行时不要用 Excel 打开 `psi_results.csv`，否则写入失败。
