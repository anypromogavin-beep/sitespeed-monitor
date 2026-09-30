#!/usr/bin/env python3
"""sitespeed.io 测速工具：执行测速，以及在本机触发 GitHub Actions 运行、下载报告、汇总 Speed Index。

只依赖 Python 标准库。GitHub 相关命令的 Token 按顺序读取：环境变量 GH_TOKEN / GITHUB_TOKEN，
再到本目录的 secrets.local.json（{"github_token": "..."}，已在 .gitignore 里，不会被提交）。Token 权限：
  - 下载报告 / 查看运行记录：Fine-grained Token，本仓库 Actions: Read-only
  - 触发运行：Actions: Read and write

用法:
  python sitespeed_gh.py measure                    # 用 Docker 执行一轮测速(First View + Repeat View)；GitHub Actions 调用的就是它
  python sitespeed_gh.py run                        # 触发 → 等待完成 → 下载本次报告 → 汇总到 history.csv（最常用）
  python sitespeed_gh.py run --view Repeat          # 只测 Repeat View
  python sitespeed_gh.py trigger                    # 只触发，不等待
  python sitespeed_gh.py fetch --count 30           # 下载最近 30 次报告并汇总
  python sitespeed_gh.py summary                    # 不联网，只重新汇总 downloads/ 下已有的报告
  python sitespeed_gh.py runs                       # 查看最近的运行记录

history.csv 是累积记录（downloads/ 里的原始报告被删也不丢趋势）；downloads/ 只保留近 60 天（--keep-report-days）。

退出码: 0=成功; 非0=出错，或 measure 时预算不达标/执行失败、run 时 GitHub 上测速执行失败（预算不达标不算）
"""

import argparse
import csv
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DOWNLOADS = ROOT / "downloads"
HISTORY = ROOT / "history.csv"
RESULTS = ROOT / "results"
LOGS = ROOT / "logs"
SETTINGS = ROOT / "settings.json"
LAST_RUN = ROOT / "last_run.json"
SECRETS = ROOT / "secrets.local.json"

DEFAULT_IMAGE = "sitespeedio/sitespeed.io:latest"
# 两种视图的差异：First View 直接测 URL 列表(每次迭代都是全新浏览器，即冷缓存)；
# Repeat View 用 repeat-view.mjs 先预热再测量(脚本从环境变量 URL_FILE 读 URL 列表)
# budget 对应 settings.json 里 budget 下的键
MEASURE_VIEWS = {
    "First": {"dir": "first-view", "budget": "firstView", "target": lambda url_file: [url_file]},
    "Repeat": {"dir": "repeat-view", "budget": "repeatView", "target": lambda url_file: ["--multi", "repeat-view.mjs"]},
}

API = "https://api.github.com"
DEFAULT_REPO = "anypromogavin-beep/sitespeed-monitor"
WORKFLOW = "sitespeed.yml"
ARTIFACT_PREFIX = "sitespeed-gh-"
VIEWS = ("first-view", "repeat-view")
REDIRECT_CODES = (301, 302, 303, 307, 308)
RETRYABLE_HTTP = (429, 500, 502, 503, 504)
RETRY_WAITS = (5, 15, 45)          # 网络抖动/GitHub 5xx 时的重试间隔（秒），共重试 3 次
KEEP_REPORT_DAYS = 60              # downloads/ 里报告的保留天数；趋势数据存在 history.csv，不受影响
CSV_FIELDS = ["Run", "Time", "View", "Url", "SpeedIndex", "FirstVisualChange", "LastVisualChange"]
NUM_FIELDS = ("SpeedIndex", "FirstVisualChange", "LastVisualChange")


class ToolError(Exception):
    pass


class RetryableError(ToolError):
    """网络抖动、GitHub 5xx/429、下载不完整等可以重试的错误。"""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # 下载报告时 GitHub 返回 302 到存储地址；urllib 默认会把 Authorization 头带过去导致被拒，所以手动处理跳转
    def redirect_request(self, *args, **kwargs):
        return None


def get_token():
    """环境变量优先；没有再读 secrets.local.json"""
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if token or not SECRETS.exists():
        return token

    # 防呆：Token 文件一旦被 git 跟踪，推送时就会泄露，直接拒绝使用
    if shutil.which("git"):
        tracked = subprocess.run(["git", "ls-files", "--error-unmatch", SECRETS.name], cwd=ROOT,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        if tracked:
            raise ToolError(f"{SECRETS.name} 已被 git 跟踪，Token 会随推送泄露！"
                            f"请执行 git rm --cached {SECRETS.name}，并到 GitHub 作废这个 Token 后重新生成")

    try:
        return json.loads(SECRETS.read_text(encoding="utf-8")).get("github_token", "").strip()
    except json.JSONDecodeError as e:
        raise ToolError(f"{SECRETS.name} 格式错误: 第 {e.lineno} 行第 {e.colno} 列 {e.msg}") from None


class GitHub:
    def __init__(self, repo, token):
        if not token:
            raise ToolError(f"未找到 GitHub Token：请设置环境变量 GH_TOKEN，或填写 {SECRETS.name} 里的 github_token")
        self.repo = repo
        self.token = token
        self._opener = urllib.request.build_opener(_NoRedirect)

    def _request(self, method, path, body=None):
        url = path if path.startswith("http") else f"{API}/repos/{self.repo}{path}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "sitespeed-monitor",
        })
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with self._opener.open(req, timeout=60) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:  # 必须在 URLError/OSError 之前：HTTPError 是它们的子类
            if e.code in REDIRECT_CODES:
                return e.code, e.headers, b""
            hint = {
                401: "Token 无效或已过期",
                403: "Token 权限不足（触发运行需要 Actions: Read and write）",
                404: "找不到仓库或工作流：检查仓库名，以及 Token 是否授权了该仓库",
            }.get(e.code, "")
            try:  # 5xx 的响应体读到一半连接断开很常见，读不到就不要了，仍按状态码判断能否重试
                detail = e.read().decode("utf-8", "replace")[:300]
            except (OSError, http.client.HTTPException):
                detail = ""
            err = RetryableError if e.code in RETRYABLE_HTTP else ToolError
            raise err(f"GitHub API {method} {url} 返回 {e.code} {hint}\n{detail}") from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            # 连接失败、连接被重置(RemoteDisconnected)、超时等：urllib 在读响应阶段不会包装成 URLError
            raise RetryableError(f"连接 GitHub 失败: {type(e).__name__}: {getattr(e, 'reason', e)}") from None

    def _retry(self, fn, what):
        """只用于幂等的 GET：可重试错误按 RETRY_WAITS 间隔重试，最后仍失败转成普通 ToolError。"""
        for wait in (*RETRY_WAITS, None):
            try:
                return fn()
            except RetryableError as e:
                if wait is None:
                    raise ToolError(f"{what}失败（已重试 {len(RETRY_WAITS)} 次）: {e}") from None
                print(f"{what}出错，{wait} 秒后重试: {e}", flush=True)
                time.sleep(wait)

    def get(self, path):
        def attempt():
            _, _, raw = self._request("GET", path)
            try:
                return json.loads(raw) if raw else {}
            except json.JSONDecodeError as e:  # 响应被截断
                raise RetryableError(f"GitHub 返回的 JSON 不完整: {e}") from None
        return self._retry(attempt, f"请求 {path}")

    def post(self, path, body):
        self._request("POST", path, body)  # 不重试：dispatch 重试可能重复触发

    def download(self, path, dest, size=None, digest=None):
        """下载到 dest；给了 size / digest（"sha256:..."）就校验，不一致视为下载不完整并重试。"""
        def attempt():
            status, headers, raw = self._request("GET", path)  # 每次重试都重新拿跳转地址（签名地址有时效）
            h, n = hashlib.sha256(), 0
            with open(dest, "wb") as f:
                if status in REDIRECT_CODES:
                    # 跳转后的存储地址自带签名，不能再带 Authorization 头。
                    # 只有网络读取出错才重试；本地写盘出错（如磁盘满）直接抛出，重试也没用
                    net_errors = (urllib.error.URLError, OSError, http.client.HTTPException)
                    try:
                        resp = urllib.request.urlopen(headers["Location"], timeout=600)
                    except net_errors as e:
                        raise RetryableError(f"下载连接失败: {type(e).__name__}: {getattr(e, 'reason', e)}") from None
                    with resp:
                        while True:
                            try:
                                chunk = resp.read(1 << 20)
                            except net_errors as e:
                                raise RetryableError(f"下载中断: {type(e).__name__}: {getattr(e, 'reason', e)}") from None
                            if not chunk:
                                break
                            f.write(chunk)
                            h.update(chunk)
                            n += len(chunk)
                else:
                    f.write(raw)
                    h.update(raw)
                    n = len(raw)
            # 连接提前断开时 urllib 不一定报错，只会写出截断的文件，所以按大小和摘要校验
            if size is not None and n != size:
                raise RetryableError(f"下载不完整: 收到 {n} 字节，应为 {size} 字节")
            if digest and digest.startswith("sha256:") and h.hexdigest() != digest.split(":", 1)[1]:
                raise RetryableError("下载内容 sha256 校验不一致")
        self._retry(attempt, f"下载 {Path(dest).name} ")


def local_time(iso):
    """GitHub 返回的 UTC 时间 → 本地时间字符串"""
    if not iso:
        return ""
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")


# ---------- 下载与汇总 ----------

def long_path(p):
    """Windows 默认路径上限 260 字符，报告里长 URL 的页面目录会超过；加 \\\\?\\ 前缀改用长路径。"""
    p = Path(p).resolve()
    return Path("\\\\?\\" + str(p)) if os.name == "nt" and not str(p).startswith("\\\\?\\") else p


def download_artifact(gh, artifact):
    dest = DOWNLOADS / artifact["name"]
    if dest.exists():
        print(f"已下载过，跳过: {artifact['name']}")
        return
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    zip_path = DOWNLOADS / f"{artifact['name']}.zip"
    part = DOWNLOADS / f"{artifact['name']}.part"
    print(f"下载 {artifact['name']} ({artifact['size_in_bytes'] / 1048576:.1f} MB)")
    gh.download(artifact["archive_download_url"], zip_path,
                size=artifact.get("size_in_bytes"), digest=artifact.get("digest"))
    # 先解压到临时目录再改名，避免中途失败留下不完整的目录被当成"已下载"
    shutil.rmtree(long_path(part), ignore_errors=True)
    try:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(long_path(part))
    except zipfile.BadZipFile as e:
        zip_path.unlink(missing_ok=True)
        shutil.rmtree(long_path(part), ignore_errors=True)
        raise ToolError(f"{artifact['name']} 解压失败（压缩包损坏）: {e}") from None
    zip_path.unlink()
    (part / "artifact.json").write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")
    long_path(part).rename(long_path(dest))


def report_dirs():
    """downloads/ 下已完整下载的报告目录（不含下载中的 .part）"""
    if not DOWNLOADS.exists():
        return []
    return sorted(d for d in DOWNLOADS.glob(f"{ARTIFACT_PREFIX}*") if d.is_dir() and not d.name.endswith(".part"))


def to_num(v):
    """CSV 读回来的是字符串，转回数字；空值保持 ""（与从报告解析出的行一致）"""
    if v in (None, ""):
        return ""
    try:
        f = float(v)
    except ValueError:
        return ""
    return int(f) if f.is_integer() else f


def read_history():
    if not HISTORY.exists():
        return []
    with open(HISTORY, encoding="utf-8-sig", newline="") as f:
        rows = [{k: r.get(k) or "" for k in CSV_FIELDS} for r in csv.DictReader(f)]
    for r in rows:
        for k in NUM_FIELDS:
            r[k] = to_num(r[k])
    return [r for r in rows if r["Run"]]


def page_metrics(page_summary_file):
    """从一个 browsertime.pageSummary.json 里取出汇总需要的几个值（中位数，毫秒）"""
    data = json.loads(Path(page_summary_file).read_text(encoding="utf-8"))
    vm = data.get("statistics", {}).get("visualMetrics", {})
    return {
        "url": data.get("info", {}).get("url", ""),
        "SpeedIndex": vm.get("SpeedIndex", {}).get("median", ""),
        "FirstVisualChange": vm.get("FirstVisualChange", {}).get("median", ""),
        "LastVisualChange": vm.get("LastVisualChange", {}).get("median", ""),
    }


def report_metrics(report_dir):
    """一次运行的全部数值：{视图: [page_metrics...]}。
    新报告只含 summary.json（GitHub 上测完就提取好，完整报告不上传）；旧报告是完整报告，从 pageSummary 解析。"""
    summary = next(long_path(report_dir).glob("results/*/summary.json"), None)
    if summary:
        return json.loads(summary.read_text(encoding="utf-8")).get("views", {})
    views = {}
    for view in VIEWS:
        for f in sorted(long_path(report_dir).rglob("browsertime.pageSummary.json")):
            if view in f.parts:
                views.setdefault(view, []).append(page_metrics(f))
    return views


def write_summary(name):
    """measure 结束后把本次数值提取成 results/<name>/summary.json（几 KB）。
    GitHub 上只上传它（加配置和日志），不上传上百 MB 的完整报告。"""
    out_root = RESULTS / name
    views = {}
    for view in VIEWS:
        view_dir = out_root / MEASURE_VIEWS["First" if view == "first-view" else "Repeat"]["dir"]
        if view_dir.exists():
            items = [page_metrics(f) for f in sorted(long_path(view_dir).rglob("browsertime.pageSummary.json"))]
            if items:
                views[view] = items
    out_root.mkdir(parents=True, exist_ok=True)
    path = out_root / "summary.json"
    path.write_text(json.dumps({"version": 1, "views": views}, ensure_ascii=False, indent=2), encoding="utf-8")
    return path, sum(len(v) for v in views.values())


def summarize():
    """合并 history.csv 已有记录和 downloads/ 里的报告：本地还有报告的运行以报告为准重新解析，
    报告已删除（超过保留期或手动删）的运行保留 history.csv 里的旧行，所以删报告不会丢趋势。"""
    history = read_history()
    old_time = {r["Run"]: r["Time"] for r in history if r["Time"]}
    parsed = []
    for d in report_dirs():
        meta_file = d / "artifact.json"
        meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.exists() else {}
        run = d.name[len("sitespeed-"):]
        for view, items in report_metrics(d).items():
            for m in items:
                parsed.append({
                    "Run": run,
                    "Time": local_time(meta.get("created_at")) or old_time.get(run, ""),
                    "View": view,
                    "Url": m.get("url", ""),
                    "SpeedIndex": m.get("SpeedIndex", ""),
                    "FirstVisualChange": m.get("FirstVisualChange", ""),
                    "LastVisualChange": m.get("LastVisualChange", ""),
                })

    # 按 (运行, 视图) 合并：报告里解析到的以报告为准；没解析到的（报告已删、只删了一部分、某视图缺失）保留旧行
    got = {(r["Run"], r["View"]) for r in parsed}
    kept = [r for r in history if (r["Run"], r["View"]) not in got]
    rows = kept + parsed
    if not rows:
        print("没有可汇总的数据（报告里没有 browsertime.pageSummary.json，早于开启 analysisstorer 的运行会是这样）")
        return rows

    rows.sort(key=lambda r: (r["Time"], r["Run"], r["View"], r["Url"]))
    # 先写临时文件再整体替换：history.csv 是趋势的唯一来源，不能留下写了一半的文件
    # utf-8-sig：Excel 直接打开不乱码
    tmp = HISTORY.with_name(HISTORY.name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        w.writeheader()
        w.writerows(rows)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(tmp, HISTORY)
    except PermissionError:
        tmp.unlink(missing_ok=True)
        raise ToolError(f"{HISTORY.name} 被占用（可能在 Excel 中打开），未更新；请关闭后重试") from None

    print_table(rows)
    print(f"已汇总 {len(rows)} 行到 {HISTORY}")
    return rows


def prune_downloads(days):
    """删除超过保留天数的完整报告（按报告创建时间），以及中断遗留的 .part 目录和 .zip。
    必须在 summarize() 成功写入 history.csv 之后调用，这样删掉的运行在 history.csv 里还有记录。"""
    if not DOWNLOADS.exists() or days <= 0:
        return
    cutoff = time.time() - days * 86400
    removed, failed = 0, []
    for d in report_dirs():
        meta_file = d / "artifact.json"
        try:
            created = datetime.fromisoformat(
                json.loads(meta_file.read_text(encoding="utf-8"))["created_at"].replace("Z", "+00:00")).timestamp()
        except (OSError, KeyError, ValueError):
            created = d.stat().st_mtime
        if created < cutoff:
            # 先删报告内容，最后才删 artifact.json：中途有文件被占用删不掉时，artifact.json 还在，
            # 下次仍按创建时间判断为过期继续删，而不是按刚被改动的目录时间被当成新报告
            errors = []
            for child in long_path(d).iterdir():
                if child.name == "artifact.json":
                    continue
                try:
                    if child.is_dir():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                except OSError as e:
                    errors.append(e)
            if not errors:
                try:
                    shutil.rmtree(long_path(d))
                except OSError as e:
                    errors.append(e)
            if errors:
                failed.append(f"{d.name}（{type(errors[0]).__name__}: {errors[0]}）")
            else:
                removed += 1
    stale = time.time() - 86400  # 下载中断遗留的临时文件，超过一天就清掉
    for p in list(DOWNLOADS.glob("*.part")) + list(DOWNLOADS.glob("*.zip")):
        if p.stat().st_mtime >= stale:
            continue
        if p.is_dir():
            shutil.rmtree(long_path(p), ignore_errors=True)
        else:
            p.unlink(missing_ok=True)
    if removed:
        print(f"已清理 {removed} 个超过 {days} 天的报告目录（趋势数据保留在 {HISTORY.name}）")
    for f in failed:
        print(f"警告: 报告目录 {f} 有文件被占用，未能删干净，下次运行会再试")


def print_table(rows):
    widths = {k: max(len(k), *(len(str(r[k])) for r in rows)) for k in CSV_FIELDS}
    print("  ".join(k.ljust(widths[k]) for k in CSV_FIELDS))
    print("  ".join("-" * widths[k] for k in CSV_FIELDS))
    for r in rows:
        print("  ".join(str(r[k]).ljust(widths[k]) for k in CSV_FIELDS))


# ---------- 子命令 ----------

def load_settings():
    try:
        settings = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ToolError(f"找不到配置文件 {SETTINGS}") from None
    except json.JSONDecodeError as e:
        raise ToolError(f"{SETTINGS.name} 格式错误: 第 {e.lineno} 行第 {e.colno} 列 {e.msg}") from None
    for key in ("sitespeed", "budget"):
        if key not in settings:
            raise ToolError(f"{SETTINGS.name} 缺少 {key} 部分")
    return settings


def write_view_config(settings, name, view):
    """sitespeed.io 要求测试参数和预算是单独的文件：从 settings.json 拆出本视图用的两份，
    放在 results/<name>/settings/ 下(随报告一起归档，也记录了这次用的参数)，返回容器内的配置文件路径"""
    v = MEASURE_VIEWS[view]
    if v["budget"] not in settings["budget"]:
        raise ToolError(f"{SETTINGS.name} 的 budget 下缺少 {v['budget']}")
    rel_dir = f"results/{name}/settings"
    (ROOT / rel_dir).mkdir(parents=True, exist_ok=True)

    budget_rel = f"{rel_dir}/{v['dir']}.budget.json"
    (ROOT / budget_rel).write_text(json.dumps({"budget": settings["budget"][v["budget"]]}, indent=2), encoding="utf-8")

    config = json.loads(json.dumps(settings["sitespeed"]))  # 深拷贝，避免两个视图互相影响
    # 用容器内绝对路径，不依赖 sitespeed.io 按工作目录还是按配置文件目录解析相对路径
    config.setdefault("budget", {})["configPath"] = f"/sitespeed.io/{budget_rel}"
    config_rel = f"{rel_dir}/{v['dir']}.config.json"
    (ROOT / config_rel).write_text(json.dumps(config, indent=2), encoding="utf-8")
    return f"/sitespeed.io/{config_rel}"


def cmd_measure(args):
    if not shutil.which("docker"):
        raise ToolError("未找到 docker 命令，请先安装并启动 Docker")

    settings = load_settings()
    name = args.report_name or datetime.now().strftime("%Y%m%d-%H%M%S")
    views = ["First", "Repeat"] if args.view == "All" else [args.view]
    RESULTS.mkdir(exist_ok=True)
    LOGS.mkdir(exist_ok=True)

    # 直接指定了 URL 时，写成本次报告里的 URL 文件（也记录了这次测了哪些页面），不再读 --url-file
    urls = (args.urls or "").split()
    if urls:
        url_rel = f"results/{name}/settings/urls.txt"
        (ROOT / url_rel).parent.mkdir(parents=True, exist_ok=True)
        (ROOT / url_rel).write_text("\n".join(urls) + "\n", encoding="utf-8")
        args.url_file = url_rel

    code = 0
    with open(LOGS / f"run-{name}.log", "w", encoding="utf-8") as log:
        def out(msg):
            print(msg, flush=True)
            log.write(msg + "\n")
            log.flush()

        for view in views:
            v = MEASURE_VIEWS[view]
            out_dir = f"results/{name}/{v['dir']}"
            cmd = [
                "docker", "run", "--rm", "--shm-size=1g",
                "-e", f"URL_FILE={args.url_file}",
                "-v", f"{ROOT}:/sitespeed.io",
                args.image,
                "--config", write_view_config(settings, name, view),
                "--outputFolder", out_dir,
            ]
            if args.junit:
                cmd += ["--budget.output", "junit"]
            cmd += v["target"](args.url_file)

            out(f"[{name}] 开始测速 {view} View: {args.url_file}")
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace")
            for line in proc.stdout:
                out(line.rstrip("\n"))
            rc = proc.wait()

            if rc == 0:
                out(f"{view} View 完成，预算全部通过。报告: {out_dir}/index.html")
            else:
                out(f"{view} View 结束，退出码 {rc}（预算不达标或执行失败）。报告: {out_dir}/index.html")
                code = code or rc

        summary, n = write_summary(name)
        out(f"已提取 {n} 组数值到 {summary.relative_to(ROOT).as_posix()}")

    # 清理过期报告和日志
    cutoff = time.time() - args.keep_days * 86400
    for d in RESULTS.iterdir():
        if d.is_dir() and d.stat().st_mtime < cutoff:
            shutil.rmtree(long_path(d), ignore_errors=True)
    for f in LOGS.iterdir():
        if f.is_file() and f.stat().st_mtime < cutoff:
            f.unlink(missing_ok=True)

    return code


def cmd_trigger(gh, args):
    base = f"/actions/workflows/{WORKFLOW}"

    def dispatch_runs():
        return gh.get(f"{base}/runs?event=workflow_dispatch&per_page=20").get("workflow_runs", [])

    before = {r["id"] for r in dispatch_runs()}
    inputs = {"view": args.view, "url_file": args.url_file}
    if args.urls:
        inputs["urls"] = "\n".join(args.urls)
    gh.post(f"{base}/dispatches", {"ref": args.ref, "inputs": inputs})
    target = f"{len(args.urls)} 个 URL" if args.urls else f"UrlFile={args.url_file}"
    print(f"已触发 {WORKFLOW}（分支 {args.ref}, View={args.view}, {target}）")

    if not args.wait:
        print(f"查看进度: https://github.com/{gh.repo}/actions/workflows/{WORKFLOW}")
        return 0

    # 触发后运行记录要几秒才出现；用触发前的 id 集合识别新运行
    run = None
    for _ in range(30):
        time.sleep(5)
        new = [r for r in dispatch_runs() if r["id"] not in before]
        if new:
            run = max(new, key=lambda r: r["created_at"])
            break
    if not run:
        raise ToolError("触发后 150 秒内没找到新的运行记录，请到 GitHub Actions 页面确认")
    print(f"运行 #{run['run_number']}: {run['html_url']}")
    # 先记一版（还没有报告），这样后面等待/下载中途出错时，邮件里的失败提示也能带上 GitHub 链接
    write_last_run(run, [])

    deadline = time.monotonic() + args.timeout * 60
    while run["status"] != "completed":
        if time.monotonic() > deadline:
            write_last_run(run, [], conclusion="timeout")
            raise ToolError(f"等待超过 {args.timeout} 分钟仍未完成，运行仍在继续: {run['html_url']}")
        time.sleep(20)
        run = gh.get(f"/actions/runs/{run['id']}")
        print(f"[{datetime.now():%H:%M:%S}] 状态: {run['status']}")

    ok = run["conclusion"] == "success"
    # 工作流只在测速执行失败时才判失败；预算不达标仍是 success（运行页面上有黄色 Warning）
    if ok:
        print(f"运行 #{run['run_number']} 完成")
    else:
        print(f"运行 #{run['run_number']} 结束：{run['conclusion']}（测速执行失败），详见 {run['html_url']}")

    downloaded = []
    if args.fetch:
        artifacts = gh.get(f"/actions/runs/{run['id']}/artifacts").get("artifacts", [])
        artifacts = [a for a in artifacts if a["name"].startswith(ARTIFACT_PREFIX)]
        if not artifacts:
            print("本次运行没有生成报告")
        for a in artifacts:
            download_artifact(gh, a)
            downloaded.append(a["name"])
    # 记录本次运行，供 perf_report.py 生成邮件时读取（在汇总之前写，汇总出错也不影响判断本次成败）
    write_last_run(run, downloaded)

    if args.fetch:
        try:
            backfill(gh, exclude=set(downloaded), keep_days=args.keep_report_days)
        except (ToolError, OSError, zipfile.BadZipFile, http.client.HTTPException, ValueError) as e:
            print(f"补下载之前漏掉的报告失败（不影响本次结果，下次运行会再试）: {type(e).__name__}: {e}")
        summarize()
        prune_downloads(args.keep_report_days)

    return 0 if ok else 1


def write_last_run(run, artifacts, conclusion=None):
    LAST_RUN.write_text(json.dumps({
        "run_id": run["id"],
        "run_number": run["run_number"],
        "html_url": run["html_url"],
        "conclusion": conclusion or run.get("conclusion"),
        "finished_at": run.get("updated_at"),
        "artifacts": artifacts,
    }, ensure_ascii=False, indent=2), encoding="utf-8")


def backfill(gh, exclude, keep_days=0, limit=5):
    """补下载之前因网络等原因漏掉的报告：GitHub 上还没过期、本地没有、history.csv 里也没有的最近几期。
    超过本地保留天数的不补（下完马上就会被 prune 删掉）。"""
    have = {r["Run"] for r in read_history()} | {d.name[len("sitespeed-"):] for d in report_dirs()}
    cutoff = time.time() - keep_days * 86400 if keep_days > 0 else 0

    def too_old(a):
        return datetime.fromisoformat(a["created_at"].replace("Z", "+00:00")).timestamp() < cutoff

    artifacts = gh.get("/actions/artifacts?per_page=100").get("artifacts", [])
    missing = [a for a in artifacts
               if a["name"].startswith(ARTIFACT_PREFIX) and not a.get("expired")
               and a["name"] not in exclude and a["name"][len("sitespeed-"):] not in have and not too_old(a)]
    missing.sort(key=lambda a: a["created_at"], reverse=True)
    for a in missing[:limit]:
        print(f"补下载之前漏掉的报告: {a['name']}")
        download_artifact(gh, a)


def cmd_fetch(gh, args):
    artifacts = gh.get("/actions/artifacts?per_page=100").get("artifacts", [])
    artifacts = [a for a in artifacts if a["name"].startswith(ARTIFACT_PREFIX) and not a.get("expired")]
    artifacts.sort(key=lambda a: a["created_at"], reverse=True)
    for a in artifacts[:args.count]:
        download_artifact(gh, a)
    summarize()
    prune_downloads(args.keep_report_days)
    return 0


def cmd_summary(args):
    summarize()
    return 0


def cmd_runs(gh, args):
    runs = gh.get(f"/actions/workflows/{WORKFLOW}/runs?per_page={args.count}").get("workflow_runs", [])
    for r in runs:
        result = r["conclusion"] or r["status"]
        print(f"#{r['run_number']:<5} {local_time(r['created_at'])}  {r['event']:<17} {result:<12} {r['html_url']}")
    return 0


def main():
    parser = argparse.ArgumentParser(description="sitespeed.io 测速工具：执行测速 / 操作 GitHub Actions")
    parser.add_argument("--repo", default=DEFAULT_REPO, help=f"GitHub 仓库，默认 {DEFAULT_REPO}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_trigger_args(p):
        p.add_argument("--view", choices=["All", "First", "Repeat"], default="All", help="默认 All（两种都测）")
        p.add_argument("--url-file", default="urls.txt", help="URL 列表文件（sitespeed/ 下，需已推送到仓库），默认 urls.txt")
        p.add_argument("--urls", nargs="+", help="直接指定要测的 URL（不用推送），指定后忽略 --url-file")
        p.add_argument("--ref", default="main", help="分支，默认 main")
        p.add_argument("--timeout", type=int, default=60, help="等待完成的最长分钟数，默认 60")
        add_keep_arg(p)

    def add_keep_arg(p):
        p.add_argument("--keep-report-days", type=int, default=KEEP_REPORT_DAYS,
                       help=f"downloads/ 报告保留天数，默认 {KEEP_REPORT_DAYS}（0=不清理；趋势数据在 history.csv，不受影响）")

    p = sub.add_parser("measure", help="用 Docker 执行一轮测速（GitHub Actions 调用它，本机装了 Docker 也能跑）")
    p.add_argument("--view", choices=["All", "First", "Repeat"], default="All", help="默认 All（两种都测）")
    p.add_argument("--url-file", default="urls.txt", help="URL 列表文件，默认 urls.txt")
    p.add_argument("--urls", default="", help="直接指定 URL，空格或换行分隔；非空时忽略 --url-file")
    p.add_argument("--report-name", default="", help="报告目录名，默认用时间戳")
    p.add_argument("--image", default=DEFAULT_IMAGE, help=f"sitespeed.io 镜像，默认 {DEFAULT_IMAGE}")
    p.add_argument("--keep-days", type=int, default=14, help="results/ 和 logs/ 保留天数，默认 14")
    p.add_argument("--junit", action="store_true", help="同时输出 junit.xml 格式的预算结果")
    p.set_defaults(func=cmd_measure, needs_github=False)

    p = sub.add_parser("run", help="触发 → 等待完成 → 下载本次报告 → 汇总")
    add_trigger_args(p)
    p.set_defaults(func=cmd_trigger, wait=True, fetch=True)

    p = sub.add_parser("trigger", help="触发运行")
    add_trigger_args(p)
    p.add_argument("--wait", action="store_true", help="等待运行完成")
    p.add_argument("--fetch", action="store_true", help="完成后下载报告并汇总（需同时加 --wait）")
    p.set_defaults(func=cmd_trigger)

    p = sub.add_parser("fetch", help="下载最近的报告并汇总")
    p.add_argument("--count", type=int, default=10, help="下载最近几次，默认 10")
    add_keep_arg(p)
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("summary", help="不联网，只重新汇总已下载的报告")
    p.set_defaults(func=cmd_summary, needs_github=False)

    p = sub.add_parser("runs", help="查看最近的运行记录")
    p.add_argument("--count", type=int, default=10, help="显示最近几次，默认 10")
    p.set_defaults(func=cmd_runs)

    args = parser.parse_args()
    try:
        if not getattr(args, "needs_github", True):
            return args.func(args)
        gh = GitHub(args.repo, get_token())
        return args.func(gh, args)
    except ToolError as e:
        print(f"错误: {e}", file=sys.stderr)
        return 1
    except (OSError, zipfile.BadZipFile, http.client.HTTPException) as e:
        # 兜底：磁盘满、文件被占用、未预料的网络异常等，给一行可读的错误而不是 traceback
        print(f"错误: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("已中断（已触发的 GitHub 运行不受影响）", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
