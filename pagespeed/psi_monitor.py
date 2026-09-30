"""PageSpeed Insights 监控：采集 PC / Mobile 的 Performance 分数和 Speed Index。

用法:
    python psi_monitor.py                      检测 config.json 里的 urls
    python psi_monitor.py https://www.example.com [更多URL...]   只测指定 URL
    python psi_monitor.py --runs 1             临时覆盖配置里的检测次数

配置见 config.json；API Key 优先取环境变量（psi_api_key_env 指定），否则取 psi_api_key。
"""
import argparse
import csv
import json
import os
import statistics
import sys
import time
import urllib.parse
from datetime import datetime

from common import CONFIG_FILE, build_opener, load_config, page_type, secret

API = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
STRATEGIES = {"desktop": "PC", "mobile": "Mobile"}


class InvalidRun(Exception):
    """页面没被正常加载（如 403 拦截），分数不可信。"""


def site_of(url, site_by_domain):
    host = urllib.parse.urlsplit(url).hostname or ""
    for domain, site in site_by_domain.items():
        if host == domain or host.endswith("." + domain):
            return site
    return host


def no_cache_url(url):
    """PSI 会缓存同一 URL 的近期结果，加唯一参数确保每次都是重新检测。"""
    sep = "&" if urllib.parse.urlsplit(url).query else "?"
    return f"{url}{sep}psi_nc={time.time_ns()}"


def run_once(url, strategy, key, opener, timeout):
    params = {"url": no_cache_url(url), "strategy": strategy, "category": "performance"}
    if key:
        params["key"] = key
    req = API + "?" + urllib.parse.urlencode(params)
    with opener.open(req, timeout=timeout) as resp:
        data = json.load(resp)
    lh = data["lighthouseResult"]
    warnings = lh.get("runWarnings") or []
    bad = [w for w in warnings if "unable to reliably load" in w or "Status code" in w]
    if bad:
        raise InvalidRun(bad[0])
    score = lh["categories"]["performance"]["score"]
    si_ms = lh["audits"]["speed-index"]["numericValue"]
    return round(score * 100), round(si_ms / 1000, 2)


def fmt_duration(seconds):
    m, s = divmod(int(seconds), 60)
    return f"{m}分{s:02d}秒" if m else f"{s}秒"


class Progress:
    """按请求次数统计进度，并根据已完成请求的平均耗时估算剩余时间。"""

    def __init__(self, total):
        self.total, self.done, self.start = total, 0, time.time()

    def prefix(self):
        return f"[{self.done + 1:>2}/{self.total} {self.done * 100 // self.total:>3}%]"

    def step(self):
        self.done += 1
        elapsed = time.time() - self.start
        remain = elapsed / self.done * (self.total - self.done)
        return f"已用 {fmt_duration(elapsed)}，预计剩余 {fmt_duration(remain)}"

    def skip(self, n):
        self.done += n


def measure(url, strategy, key, runs, opener, timeout, progress, name):
    scores, sis = [], []
    for i in range(runs):
        for attempt in range(3):
            tag = f"{progress.prefix()} {name} 第{i + 1}/{runs}次"
            print(f"{tag} 检测中...", end="", flush=True)
            t0 = time.time()
            try:
                s, si = run_once(url, strategy, key, opener, timeout)
                scores.append(s)
                sis.append(si)
                print(f"\r{tag} Performance={s:<3} Speed Index={si:.2f}s "
                      f"({time.time() - t0:.0f}秒) | {progress.step()}", flush=True)
                break
            except InvalidRun as e:
                print(f"\r{tag} 页面加载异常，结果作废: {e}", flush=True)
                progress.skip(runs - i)
                return None, None, [], []
            except Exception as e:  # 限流/超时重试
                print(f"\r{tag} 尝试{attempt + 1}/3 失败: {e}，{10 * (attempt + 1)}秒后重试", flush=True)
                time.sleep(10 * (attempt + 1))
        else:
            progress.step()
    if not scores:
        return None, None, [], []
    return round(statistics.median(scores)), round(statistics.median(sis), 2), scores, sis


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("urls", nargs="*", help="只测这些 URL（默认用 config.json 的 urls）")
    ap.add_argument("--runs", type=int, help="每个 URL 每端跑几次取中位数（默认用配置 runs）")
    ap.add_argument("--out", help="结果 CSV（默认用配置 output_csv）")
    args = ap.parse_args()

    cfg = load_config()
    urls = args.urls or cfg["urls"]
    runs = args.runs or cfg["runs"]
    out = args.out or cfg["output_csv"]
    key = secret(cfg, "psi_api_key")
    opener = build_opener(cfg)
    if not urls:
        ap.error(f"没有要检测的 URL，请在 {CONFIG_FILE} 的 urls 里配置")
    if not key:
        print(f"警告: 未配置 API Key（{CONFIG_FILE}），容易被 429 限流", file=sys.stderr)

    new_file = not os.path.exists(out)
    with open(out, "a", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["时间", "站点", "URL", "设备", "Performance(中位数)", "Speed Index(s)(中位数)",
                        "Performance各次", "Speed Index各次"])
        progress = Progress(len(urls) * len(STRATEGIES) * runs)
        print(f"共 {len(urls)} 个页面 × {len(STRATEGIES)} 种设备 × {runs} 次 = {progress.total} 次检测\n")
        failed = 0
        for url in urls:
            site = site_of(url, cfg["site_by_domain"])
            for strategy, label in STRATEGIES.items():
                name = f"{site} {page_type(url):<8} {label:<6}"
                score, si, scores, sis = measure(url, strategy, key, runs, opener, cfg["timeout_seconds"],
                                                 progress, name)
                failed += score is None
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                w.writerow([ts, site, url, label,
                            score if score is not None else "ERROR", si if si is not None else "ERROR",
                            "/".join(map(str, scores)), "/".join(map(str, sis))])
                f.flush()
                print(f"  => {name} 中位数: Performance={score if score is not None else 'ERROR'}  "
                      f"Speed Index={f'{si}s' if si is not None else 'ERROR'}\n", flush=True)

    print(f"检测完成，用时 {fmt_duration(time.time() - progress.start)}，结果已写入 {out}")
    if failed:
        print(f"其中 {failed} 项检测失败（记为 ERROR）")
    return 1 if failed == len(urls) * len(STRATEGIES) else 0


if __name__ == "__main__":
    sys.exit(main())
