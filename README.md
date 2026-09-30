# web-perf-monitor

一条命令同时跑 **PageSpeed Insights** 和 **WebPageTest（sitespeed.io）** 两套检测，合并成一封邮件 `PageSpeed and WebPagetest {week}` 发送。

## 目录
| 路径 | 说明 |
|---|---|
| `perf_report.py` | 总入口：两边同时检测 → 生成合并邮件 → 发送 |
| `run_report.bat` | 双击 / Windows 任务计划入口（任务计划加 `/nopause`） |
| `pagespeed/` | PageSpeed Insights：本机调 Google API，US + CA 共 6 个页面，PC / Mobile 的 Performance 和 Speed Index。详见 [pagespeed/README.md](pagespeed/README.md) |
| `sitespeed/` | WebPageTest：触发 GitHub Actions 用 sitespeed.io 测 First View / Repeat View Speed Index。详见 [sitespeed/README.md](sitespeed/README.md) |
| `.github/workflows/sitespeed.yml` | GitHub Actions 配置（只手动触发，在 `sitespeed/` 下执行） |

## 使用
```bat
python perf_report.py                        :: 检测 + 发送
python perf_report.py --preview              :: 检测 + 只生成 report_preview.html
python perf_report.py --no-run --preview     :: 不检测，用已有数据生成预览
python perf_report.py --to a@x.com           :: 测试发送，只发给指定收件人
run_report.bat                               :: 同 python perf_report.py，结束后按任意键关闭
run_report.bat /nopause                      :: 任务计划用，结束后自动退出
```

## 运行流程
1. **同时开始**：PageSpeed 在控制台显示进度（约 15–20 分钟）；WebPageTest 在后台触发 GitHub 测速（约 10 分钟）
2. 两边都结束后生成邮件：PageSpeed 与 WebPageTest 两部分都只含近 N 期趋势表和图例（N=`report_periods`，WebPageTest 图例带 GitHub 报告链接）
3. 用 `pagespeed/config.json` 的 `mail` 配置发送；一边失败时邮件照发，开头会注明；两边都失败则不发送

## 日志
- `logs\perf-<时间>.log`：本次完整输出（PageSpeed 进度、邮件发送、错误和 traceback）。任务计划 `/nopause` 运行时窗口会自动关闭，出问题先看这个
- `logs\sitespeed-<时间>.log`：WebPageTest 那一侧（触发、等待、下载）的输出
- 日志用记事本打开即可（UTF-8），`logs\` 只保留近 60 天

## 配置
- **URL 只在 `pagespeed/config.json` 的 `urls` 里维护**；WebPageTest 自动取其中站点为 US 的页面，通过触发参数传给 GitHub，不需要改 `sitespeed/urls.txt` 或推送
- 邮件（SMTP、收件人、标题）：`pagespeed/config.json` 的 `mail`
- 趋势期数：`pagespeed/config.json` 的 `report_periods`，两部分共用；建议不超过 10，期数太多邮件超过约 100KB 时 Gmail 会折叠尾部的 WebPageTest 部分（超过时运行会打印警告）
- sitespeed.io 测试参数和预算：`sitespeed/settings.json`
- 密钥：`pagespeed/config.json`（PSI API Key、SMTP 密码）、`sitespeed/secrets.local.json`（GitHub Token），都在 `.gitignore` 里，不会提交
