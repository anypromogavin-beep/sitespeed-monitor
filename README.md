# sitespeed.io 定时测速

在 GitHub Actions 上定时用 sitespeed.io 测页面的 **First View** 和 **Repeat View** Speed Index，本机用 `sitespeed_gh.py` 触发运行、下载报告、汇总趋势。

## 文件
| 文件 | 作用 |
|---|---|
| `urls.txt` | 要测的页面，一行一个 |
| `settings.json` | 全部配置：`sitespeed` 部分是测试参数（次数、浏览器、视口、网速模拟、保存 JSON 数据）；`budget.firstView` / `budget.repeatView` 是两种视图的性能预算，超标时本次运行标红 |
| `repeat-view.mjs` | Repeat View 脚本：每个 URL 先预热一次，切到空白页，再测第二次加载 |
| `.github/workflows/sitespeed.yml` | GitHub Actions 配置：定时 / 手动触发、Speed Index 汇总、上传报告 |
| `sitespeed_gh.py` | 全部逻辑：执行测速（GitHub Actions 调用）；本机触发运行、等待完成、下载报告、汇总到 `history.csv` |

## First View 与 Repeat View
- **First View**：每次迭代都启动全新的浏览器配置，缓存为空，相当于用户第一次访问
- **Repeat View**：同一个浏览器先完整打开一次页面（不计入结果），切到空白页，再打开一次并测量，相当于用户再次访问；每个 URL 之间会清空缓存，互不影响（同 WebPageTest 口径）

## GitHub Actions
- 默认每 6 小时跑一次（cron 按 UTC 时间），也可以在仓库 Actions 页面选 sitespeed → Run workflow 手动触发，可选 View 和 URL 文件
- 每次运行的 Summary 里有 First View / Repeat View 的 Speed Index 汇总表；完整报告在 Artifact `sitespeed-gh-<运行号>` 里，保留 30 天
- 预算不达标或执行失败时，本次运行标红，GitHub 会按通知设置发邮件

注意：
- 运行机在美国，只能测公网可访问的站点
- 私有仓库每月免费时长约 2000 分钟；每次运行大约 5–15 分钟（含拉镜像），按页面数量估算后再调整 cron 频率
- 运行机是共享虚拟机，Speed Index 会有一定波动，看趋势时以多次结果为准

## 本机工具：sitespeed_gh.py
只用 Python 标准库，不需要装第三方包。

**准备（只需一次）**
1. GitHub → Settings → Developer settings → Fine-grained tokens 生成 Token：只选本仓库，权限 Actions 设为 **Read and write**（只下载结果时 Read-only 就够）
2. 二选一存放 Token：
   - 填到本目录的 `secrets.local.json` 的 `github_token` 里（该文件已在 `.gitignore` 中，不会被提交；万一被 git 跟踪，脚本会拒绝使用并提示）
   - 或设为当前用户的环境变量 `GH_TOKEN`（设置后新开的终端才生效；环境变量优先于文件）
   - **不要**放进 `settings.json`，它会被提交到 GitHub

**命令**
| 命令 | 作用 |
|---|---|
| `python sitespeed_gh.py run` | 触发 → 等待完成 → 下载本次报告 → 汇总到 `history.csv`（最常用） |
| `python sitespeed_gh.py run --view Repeat` | 只测一种视图；也可以 `--url-file xxx.txt`（文件需已推送） |
| `python sitespeed_gh.py trigger` | 只触发，不等待；加 `--wait`、`--fetch` 等价于 run |
| `python sitespeed_gh.py fetch --count 30` | 下载最近 30 次报告并汇总（已下载的跳过） |
| `python sitespeed_gh.py summary` | 不联网，只重新汇总 `downloads\` 下已有的报告 |
| `python sitespeed_gh.py runs` | 查看最近的运行记录 |
| `python sitespeed_gh.py measure` | 用 Docker 直接执行一轮测速（GitHub Actions 调用的就是它）；本机装了 Docker 也能跑，报告在 `results\<时间戳>\`，可加 `--view`、`--url-file`、`--keep-days` |

报告下载到 `downloads\sitespeed-gh-<运行号>\`，打开其中的 `first-view/index.html`、`repeat-view/index.html` 看瀑布图和视频；`history.csv` 用 Excel 直接打开。`run` 在运行失败或预算不达标时退出码为 1。

## 调整
- **预算阈值**：按实际结果改 `settings.json` 里的 `budget.firstView`、`budget.repeatView`
- **模拟网速**：改 `settings.json` 里 `sitespeed.browsertime.connectivity.profile`：`native`（不限速）、`cable`、`4g`、`3g`、`3gfast` 等
- 每次测速时，`measure` 会把 `settings.json` 拆成 sitespeed.io 需要的配置和预算文件，放在报告的 `settings\` 目录下，同时也记录了这次用的参数
- **运行频率**：改 `.github/workflows/sitespeed.yml` 里的 `cron`
