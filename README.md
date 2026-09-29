# sitespeed.io 定时测速

## 文件
| 文件 | 作用 |
|---|---|
| `urls.txt` | 要测的页面，一行一个 |
| `config.json` | 测试参数（次数、浏览器、视口、网速模拟） |
| `budget.json` | First View 性能预算，超标时退出码非 0 |
| `budget-repeat.json` | Repeat View 性能预算（热缓存，阈值更严） |
| `repeat-view.mjs` | Repeat View 脚本：每个 URL 先预热一次，再测第二次加载 |
| `run.ps1` | 跑一轮测速（默认 First View + Repeat View），报告按时间戳存到 `results\`，日志存到 `logs\` |
| `register-task.ps1` | 注册 Windows 计划任务，定时执行 |
| `docker-compose.yml` | 可选：Graphite + Grafana 趋势看板 |

## 使用步骤
1. 安装并启动 Docker Desktop
2. 改 `urls.txt`，填入真实页面
3. 手动跑一次验证：`powershell -NoProfile -ExecutionPolicy Bypass -File .\run.ps1`
4. 打开 `results\<时间戳>\first-view\index.html` 和 `results\<时间戳>\repeat-view\index.html` 看报告（Speed Index、瀑布图、视频、Web Vitals）
5. 按首轮结果调整 `budget.json` 和 `budget-repeat.json` 的阈值

## First View 与 Repeat View
- **First View**：每次迭代都启动全新的浏览器配置，缓存为空，相当于用户第一次访问
- **Repeat View**：同一个浏览器先完整打开一次页面（不计入结果），再打开一次并测量，相当于用户再次访问；每个 URL 之间会清空缓存，互不影响
- 只测其中一种：`run.ps1 -View First` 或 `run.ps1 -View Repeat`
- 写入 Graphite 时两者分别使用命名空间 `sitespeed_io.firstView` 和 `sitespeed_io.repeatView`，在 Grafana 看板里切换命名空间查看
6. 注册定时任务：`powershell -NoProfile -ExecutionPolicy Bypass -File .\register-task.ps1 -IntervalMinutes 60`

## 可选：趋势看板
1. `docker compose up -d`
2. 注册任务时加 `-Graphite`
3. 打开 http://localhost:3000 查看 sitespeed.io 看板

## 模拟网速
改 `config.json` 里 `connectivity.profile`：`native`（不限速）、`cable`、`4g`、`3g`、`3gfast` 等。

## 用 GitHub Actions 跑（不需要自己的服务器）
1. 以本目录为根目录建 GitHub 仓库并推送（配置文件在 `.github/workflows/sitespeed.yml`）
2. 默认每 6 小时跑一次（cron 按 UTC 时间），也可以在仓库的 Actions 页面选 sitespeed → Run workflow 手动触发，可选 View 和 URL 文件
3. 每次运行的 Summary 里有 First View / Repeat View 的 Speed Index 汇总表；完整报告在 Artifact `sitespeed-gh-<运行号>` 里，下载解压后打开 `first-view/index.html`、`repeat-view/index.html`，保留 30 天
4. 预算不达标或执行失败时，本次运行标红，GitHub 会按通知设置发邮件

注意：
- 运行机在美国，只能测公网可访问的站点
- 私有仓库每月免费时长约 2000 分钟；每次运行大约 5–15 分钟（含拉镜像），按页面数量估算后再调整 cron 频率
- 运行机是共享虚拟机，Speed Index 会有一定波动，看趋势时以多次结果为准

## 把 GitHub Actions 的结果拿到本机
1. 在 GitHub → Settings → Developer settings → Fine-grained tokens 生成一个 Token：只选本仓库，权限 Actions 设为 Read-only
2. 设为当前用户的环境变量 `GH_TOKEN`（设置后新开的终端才生效）
3. 运行 `powershell -NoProfile -ExecutionPolicy Bypass -File .\fetch-results.ps1`：下载最近 10 次报告到 `downloads\`（已下载的跳过），并汇总 Speed Index 到 `history.csv`
4. 不联网只重新汇总：加 `-SkipDownload`；下载更多次：加 `-Count 30`

## 接 Jenkins
1. 把本目录放进 Git 仓库（`results/`、`logs/` 加进 `.gitignore`）
2. Jenkins 新建 Pipeline 任务，选 "Pipeline script from SCM" 并指向该仓库，脚本路径填 `Jenkinsfile`
3. 需要的插件：Pipeline、HTML Publisher、JUnit
4. Agent 要求：Windows 上装 Docker Desktop，agent 以已登录的普通用户运行；把 `Jenkinsfile` 里的 `label 'windows-docker'` 改成实际标签
5. 定时频率在 `Jenkinsfile` 的 `cron(...)` 里改

构建结果：预算通过为绿色；预算超标为黄色（UNSTABLE），每一项预算在测试结果里按用例展示；执行失败为红色。

HTML 报告在构建页左侧"Sitespeed 报告"里，First View 和 Repeat View 分两个标签页。如果打开后样式或视频不显示，是 Jenkins 默认的 CSP 拦截了 JS。推荐在"系统管理 → 安全"里配置 **Resource Root URL**，比直接关闭 CSP 安全；也可以下载归档的 zip 在本地打开。
