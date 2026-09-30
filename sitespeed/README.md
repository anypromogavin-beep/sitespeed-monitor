# sitespeed.io 测速

本机用 `sitespeed_gh.py` 触发 GitHub Actions，在 GitHub 运行机上用 sitespeed.io 测页面的 **First View** 和 **Repeat View** Speed Index，跑完自动下载报告、汇总趋势。GitHub 上不定时跑，只在本机触发时运行。

> 平时用上一级的 `perf_report.py` 和 PageSpeed 一起跑并发邮件，它会从 `pagespeed/config.json` 取 US 页面，用 `--urls` 传给这里。下面的命令用于单独运行或排查。

## 文件
| 文件 | 作用 |
|---|---|
| `urls.txt` | 单独运行时默认测的页面，一行一个（用 `--urls` 直接传 URL 时不读它） |
| `settings.json` | 全部配置：`sitespeed` 部分是测试参数（次数、浏览器、视口、网速模拟、保存 JSON 数据）；`budget.firstView` / `budget.repeatView` 是两种视图的性能预算，超标时运行页面显示黄色 Warning（不标红、邮件里不提示） |
| `repeat-view.mjs` | Repeat View 脚本：每个 URL 先预热一次，切到空白页，再测第二次加载 |
| `../.github/workflows/sitespeed.yml` | GitHub Actions 配置（在仓库根目录）：手动触发、在本目录下执行、Speed Index 汇总、上传报告 |
| `sitespeed_gh.py` | 全部逻辑：执行测速（GitHub Actions 调用）；本机触发运行、等待完成、下载报告、汇总到 `history.csv` |

## First View 与 Repeat View
- **First View**：每次迭代都启动全新的浏览器配置，缓存为空，相当于用户第一次访问
- **Repeat View**：同一个浏览器先完整打开一次页面（不计入结果），切到空白页，再打开一次并测量，相当于用户再次访问；每个 URL 之间会清空缓存，互不影响（同 WebPageTest 口径）

## GitHub Actions
- 只手动触发：本机 `python sitespeed_gh.py run`，或在仓库 Actions 页面选 sitespeed → Run workflow，可选 View 和 URL 文件
- 每次运行的 Summary 里有 First View / Repeat View 的 Speed Index 汇总表
- 测完在运行机上把数值提取成 `summary.json`，Artifact `sitespeed-gh-<运行号>` 只含它、本次配置和日志（几 KB，保留 30 天）。**完整报告（HTML、瀑布图、视频、截图，每次上百 MB）不上传**，运行结束即随运行机销毁
- 需要看瀑布图或视频排查时：在装了 Docker 的机器上执行 `python sitespeed_gh.py measure`（报告在 `results\<时间戳>\`），或临时把工作流“上传数值”一步的 path 改成 `sitespeed/results/${{ env.REPORT }}/` 跑一次
- 只有测速执行失败（没生成报告）时本次运行才标红，GitHub 会按通知设置发邮件；预算不达标只在运行页面显示黄色 Warning，运行仍为成功

注意：
- 运行机在美国，只能测公网可访问的站点
- 私有仓库每月免费时长约 2000 分钟；每次运行大约 5–15 分钟（含拉镜像）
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
| `python sitespeed_gh.py run --urls <URL1> <URL2> ...` | 直接指定要测的页面，不需要改文件或推送 |
| `python sitespeed_gh.py trigger` | 只触发，不等待；加 `--wait`、`--fetch` 等价于 run |
| `python sitespeed_gh.py fetch --count 30` | 下载最近 30 次报告并汇总（已下载的跳过） |
| `python sitespeed_gh.py summary` | 不联网，只重新汇总 `downloads\` 下已有的报告 |
| `python sitespeed_gh.py runs` | 查看最近的运行记录 |
| `python sitespeed_gh.py measure` | 用 Docker 直接执行一轮测速（GitHub Actions 调用的就是它）；本机装了 Docker 也能跑，报告在 `results\<时间戳>\`，可加 `--view`、`--url-file`、`--keep-days` |

数值下载到 `downloads\sitespeed-gh-<运行号>\results\gh-<运行号>\summary.json`（早期运行下载的是完整报告，仍兼容）；`history.csv` 用 Excel 直接打开（看完请关闭，运行时它被占用会写入失败）。`run` 只在 GitHub 上测速执行失败时退出码为 1，预算不达标不影响。

**数据保留**
- `history.csv` 是**累积记录**：每次汇总都会保留已有的行、合并新下载的报告。趋势数据只靠它，**不要删**；换机器时拷过去即可
- `downloads\` 里的报告只保留近 60 天（`run` / `fetch` 结束时自动清理，可用 `--keep-report-days` 调整，0 表示不清理）；删掉旧报告不影响趋势
- 查询运行状态、下载报告时遇到网络抖动、GitHub 5xx/429 会自动重试 3 次（5/15/45 秒）；触发运行（dispatch）本身不重试，以免重复触发，失败请直接重跑。下载的报告按大小校验（GitHub 提供摘要时同时校验 sha256），不完整会重新下载。`run` 结束时还会补下载 GitHub 上还没过期、在本地保留期内、但本地漏掉的报告（最多 5 个）

## 调整
- **预算阈值**：按实际结果改 `settings.json` 里的 `budget.firstView`、`budget.repeatView`
- **模拟网速**：改 `settings.json` 里 `sitespeed.browsertime.connectivity.profile`：`native`（不限速）、`cable`、`4g`、`3g`、`3gfast` 等
- 每次测速时，`measure` 会把 `settings.json` 拆成 sitespeed.io 需要的配置和预算文件，放在报告的 `settings\` 目录下，同时也记录了这次用的参数