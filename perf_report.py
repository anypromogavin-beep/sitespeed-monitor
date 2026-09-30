#!/usr/bin/env python3
"""PageSpeed + WebPageTest(sitespeed.io) 合并周报：两边同时检测，生成一封邮件发送。

流程:
  1. 同时开始:
     - pagespeed/psi_monitor.py        本机调 Google PageSpeed Insights API，US + CA 共 6 个页面
     - sitespeed/sitespeed_gh.py run   触发 GitHub Actions 测 US 的 3 个页面(First View / Repeat View)，等待完成并下载报告
  2. 两边都结束后，生成合并 HTML 邮件（PageSpeed 部分沿用原周报，后面追加 WebPageTest 部分）
  3. 用 pagespeed/config.json 的 mail 配置发送；某一边失败时邮件照发，并在开头注明

用法:
  python perf_report.py                   检测 + 发送
  python perf_report.py --preview         检测 + 只生成 report_preview.html，不发送
  python perf_report.py --no-run --preview   不检测，用已有数据生成预览（调样式用）
  python perf_report.py --to a@x.com      测试发送：只发给指定收件人（忽略 cc/bcc）

URL 只在 pagespeed/config.json 的 urls 里维护；sitespeed 只测其中站点为 US 的页面。
日志: 每次运行的完整输出（含 PageSpeed 进度、邮件发送、异常）写到 logs/perf-<时间>.log，
      WebPageTest 子进程输出写到 logs/sitespeed-<时间>.log；logs/ 只保留近 60 天。
退出码: 0=两边都拿到数据并已发送(或已生成预览)，sitespeed 预算是否达标不影响;
        1=有一边失败(邮件仍会发送)或两边都失败(不发送)
"""
import argparse
import codecs
import html
import json
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PSI_DIR = ROOT / "pagespeed"
SS_DIR = ROOT / "sitespeed"
LOGS = ROOT / "logs"
PREVIEW = ROOT / "report_preview.html"
sys.path[:0] = [str(PSI_DIR), str(SS_DIR)]

import send_report as psi_report  # noqa: E402
import sitespeed_gh as ss  # noqa: E402
from common import load_config, page_type  # noqa: E402
from psi_monitor import fmt_duration, site_of  # noqa: E402
from send_report import (C_HEAD, C_MUTED, FONT, GOOD, AVG, POOR, PAGES,  # noqa: E402
                         badge_td, part_title, td, th)

SITESPEED_SITE = "US"
SS_VIEWS = [("first-view", "First View", "#e8f0fe"), ("repeat-view", "Repeat View", "#e6f4ea")]
TITLE = "PageSpeed & WebPageTest 性能周报"
LOG_KEEP_DAYS = 60
GMAIL_CLIP_BYTES = 100_000   # Gmail 超过约 102KB 会折叠邮件尾部（正好是 WebPageTest 部分）


# ---------- 日志 ----------

class Tee:
    """同时写控制台和日志文件。日志里把 \\r（PageSpeed 原地刷新进度）换成换行，用记事本看也是一行一条。"""

    def __init__(self, stream, log):
        self.stream, self.log = stream, log

    def write(self, s):
        self.stream.write(s)
        self.log.write(s.replace("\r\n", "\n").replace("\r", "\n"))
        return len(s)

    def flush(self):
        self.stream.flush()
        self.log.flush()

    def __getattr__(self, name):  # isatty / encoding 等其余属性沿用原控制台流
        return getattr(self.stream, name)


def prune_logs(days):
    """清理旧日志；清理失败（文件被占用等）只警告，不影响本次运行。"""
    cutoff = time.time() - days * 86400
    for f in LOGS.glob("*.log"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
        except OSError as e:
            print(f"警告: 清理旧日志 {f.name} 失败: {e}")


def forward_output(proc):
    """把子进程输出实时转发到 sys.stdout（经 Tee 同时进日志）。按块读而不是按行读：
    PageSpeed 的进度用 end="" + \\r 原地刷新，按行读要等整行结束才显示。
    Windows 下子进程输出的换行是 \\r\\n，原样写出去会再被转成 \\r\\r\\n，所以先归一成 \\n；
    \\r\\n 可能被拆在两块之间，块末尾的 \\r 留到下一块再处理。"""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    pending = ""
    while chunk := proc.stdout.read1(4096):
        text = pending + decoder.decode(chunk)
        pending = "\r" if text.endswith("\r") else ""
        if pending:
            text = text[:-1]
        sys.stdout.write(text.replace("\r\n", "\n"))
        sys.stdout.flush()
    sys.stdout.write((pending + decoder.decode(b"", final=True)).replace("\r\n", "\n"))
    return proc.wait()


# ---------- 执行两边检测 ----------

def run_checks(cfg, stamp):
    """同时启动两边检测，返回 (psi_ok, sitespeed_ran, sitespeed_log)。
    PageSpeed 输出实时显示在控制台（有进度）并写入本次总日志；sitespeed 输出单独写日志文件，避免两边进度交错。"""
    us_urls = [u for u in cfg["urls"] if site_of(u, cfg["site_by_domain"]) == SITESPEED_SITE]
    ss_log = LOGS / f"sitespeed-{stamp}.log"
    ss.LAST_RUN.unlink(missing_ok=True)  # 用于判断这次 sitespeed 是否真的跑完

    env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
    ss_proc = None
    if us_urls:
        print(f"[WebPageTest] 已在后台触发 GitHub 测速：{len(us_urls)} 个 US 页面，日志 {ss_log}")
        with open(ss_log, "w", encoding="utf-8") as log:
            ss_proc = subprocess.Popen([sys.executable, "-u", "sitespeed_gh.py", "run", "--urls", *us_urls],
                                       cwd=SS_DIR, env=env, stdout=log, stderr=subprocess.STDOUT)
    else:
        print(f"[WebPageTest] config.json 的 urls 里没有 {SITESPEED_SITE} 页面，跳过")

    print("[PageSpeed] 开始检测\n")
    psi_proc = subprocess.Popen([sys.executable, "-u", "psi_monitor.py"], cwd=PSI_DIR, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    psi_rc = forward_output(psi_proc)

    if ss_proc:
        if ss_proc.poll() is None:
            print("\n[WebPageTest] PageSpeed 已完成，等待 GitHub 测速结束...")
        ss_proc.wait()  # 成败由 last_run.json 是否拿到报告判断
        tail = ss_log.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-8:]
        print("[WebPageTest] 结束，日志末尾:\n  " + "\n  ".join(tail))
    return psi_rc == 0, ss_proc is not None, ss_log


# ---------- WebPageTest 部分 ----------

def sitespeed_periods(periods):
    """按天分期（同一天取最后一次运行），返回 [(day, run, {(页面, 视图): 行})]，旧→新。"""
    rows = [r for r in ss.summarize() if r["SpeedIndex"] != ""]
    by_run = {}
    for r in rows:
        by_run.setdefault((r["Time"], r["Run"]), {})[(page_type(r["Url"]), r["View"])] = r
    by_day = {}
    for (t, run), cells in sorted(by_run.items(), key=lambda kv: (kv[0][0], int(kv[0][1].split("-")[-1]))):
        by_day[t[:10]] = (run, cells)  # 同一天后面的覆盖前面的
    return [(day, run, cells) for day, (run, cells) in sorted(by_day.items())][-periods:]


def si_seconds(cells, page, view):
    r = cells.get((page, view)) if cells else None
    return r["SpeedIndex"] / 1000 if r else None


def sitespeed_trend(periods):
    out = [f'<table cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%;font-size:12px;{FONT}">',
           "<tr>" + th("日期", f"background:{C_HEAD};").replace("<th ", '<th rowspan="2" ', 1)]
    for _, name, bg in SS_VIEWS:
        out.append(th(f"{name}<br><span style='font-weight:400;font-size:11px;color:{C_MUTED};'>Speed Index</span>",
                      f"background:{bg};border-left:2px solid #fff;").replace("<th ", f'<th colspan="{len(PAGES)}" ', 1))
    out.append("</tr><tr>")
    for _, _, bg in SS_VIEWS:
        for j, p in enumerate(PAGES):
            left = "border-left:2px solid #fff;" if j == 0 else ""
            out.append(th(p, f"background:{bg};font-weight:400;font-size:11px;{left}"))
    out.append("</tr>")
    for day, _, cells in periods:
        latest = day == periods[-1][0]
        weight = "font-weight:600;" if latest else ""
        out.append("<tr>" + td(f"{day[5:7]}/{day[8:10]}/{day[:4]}", f"white-space:nowrap;{weight}"))
        for view, _, _ in SS_VIEWS:
            for j, p in enumerate(PAGES):
                left = f"border-left:2px solid {C_HEAD};" if j == 0 else ""
                out.append(badge_td(si_seconds(cells, p, view), "si", "PC", bold=latest, extra=left))
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def sitespeed_legend(last_run):
    def dot(c, text):
        return (f'<span style="display:inline-block;padding:1px 8px;border-radius:10px;background:{c[1]};'
                f'color:{c[0]};margin-right:6px;">{text}</span>')
    link = (f'；本期完整报告（瀑布图、视频）：<a href="{html.escape(last_run["html_url"])}" style="color:#1a73e8;">'
            f'GitHub 运行 #{last_run["run_number"]}</a>（Artifacts 保留 30 天）' if last_run else "")
    lines = [
        "Speed Index：" + dot(GOOD, "≤1.3s") + dot(AVG, "≤2.3s") + dot(POOR, ">2.3s") + "（按 Desktop 阈值着色）",
        "<b>First View</b>：空缓存首次访问；<b>Repeat View</b>：同一浏览器预热后再次访问（热缓存），口径同 WebPageTest。",
        "测试条件：GitHub 美国运行机，Chrome 桌面 1366×768，不限速，每项为连续 3 次的中位数" + link + "。",
    ]
    return (f'<div style="margin-top:24px;padding:12px 14px;background:{C_HEAD};border-radius:6px;'
            f'font-size:12px;line-height:22px;color:{C_MUTED};">' + "<br>".join(lines) + "</div>")


def sitespeed_section(periods_n, last_run):
    periods = sitespeed_periods(periods_n)
    parts = [part_title("WebPageTest", "sitespeed.io · First View / Repeat View")]
    if not periods:
        parts.append(f'<div style="margin-top:12px;color:{C_MUTED};">暂无 WebPageTest 数据</div>')
        return "".join(parts)
    parts += [sitespeed_trend(periods), sitespeed_legend(last_run)]
    return "".join(parts)


def notice_box(messages):
    if not messages:
        return ""
    items = "<br>".join(f"⚠️ {m}" for m in messages)
    return (f'<div style="margin-top:16px;padding:10px 14px;background:{POOR[1]};color:{POOR[0]};'
            f'border-radius:6px;font-size:13px;line-height:22px;">{items}</div>')


# ---------- 主流程 ----------

def main(stamp, log_path):
    ap = argparse.ArgumentParser(description="PageSpeed + WebPageTest 合并周报")
    ap.add_argument("--preview", action="store_true", help="只生成 report_preview.html，不发送")
    ap.add_argument("--no-run", action="store_true", help="不检测，直接用已有数据生成邮件")
    ap.add_argument("--to", help="临时指定收件人（逗号分隔），并忽略配置里的 cc/bcc，用于测试发送")
    args = ap.parse_args()

    cfg = load_config()
    start = time.time()
    notices = []
    psi_ok = ss_ok = True
    if not args.no_run:
        psi_ok, ss_ran, ss_log = run_checks(cfg, stamp)
    last_run = json.loads(ss.LAST_RUN.read_text(encoding="utf-8")) if ss.LAST_RUN.exists() else None
    if not args.no_run:
        # 以是否拿到本次报告判断成败（没有 US 页面而跳过不算失败）；预算是否达标不在邮件里体现
        ss_ok = not ss_ran or bool(last_run and last_run.get("artifacts"))
        if not psi_ok:
            notices.append(f"PageSpeed 本次检测失败，下方 PageSpeed 部分可能是上一期的数据，详情见日志 {log_path.name}。")
        if not ss_ok:
            notices.append(f"WebPageTest 本次测速失败，下方 WebPageTest 部分是上一期的数据，详情见日志 {ss_log.name}"
                           + (f"，GitHub 运行：{last_run['html_url']}" if last_run else "") + "。")
        if not psi_ok and not ss_ok:
            print("\n两边检测都失败，不发送邮件")
            return 1
    data = psi_report.load_results(cfg["output_csv"])
    if not data:
        print(f"{cfg['output_csv']} 没有 PageSpeed 数据，无法生成邮件")
        return 1

    periods = cfg["report_periods"]
    body, days = psi_report.build_html(
        data, periods, title=TITLE, heading="PageSpeed Insights", notice=notice_box(notices), compact=True,
        extra=sitespeed_section(periods, last_run))
    size = len(body.encode("utf-8"))
    if size > GMAIL_CLIP_BYTES:
        print(f"警告: 邮件 HTML 约 {size // 1024}KB，Gmail 可能折叠尾部的 WebPageTest 部分；"
              f"建议把 config.json 的 report_periods 调小（建议不超过 10）")
    day = days[-1]
    subject = cfg["mail"]["subject"].format(week=psi_report.iso_week(day), date=f"{day[5:7]}/{day[8:10]}/{day[:4]}")

    PREVIEW.write_text(f"<html><head><meta charset='utf-8'><title>{html.escape(subject)}</title></head>"
                       f"<body style='margin:16px;background:#fff;'>{body}</body></html>", encoding="utf-8")
    print(f"\n预览已生成: {PREVIEW}")
    if not args.preview:
        if args.to:
            cfg["mail"].update(to=args.to, cc=[], bcc=[])
        psi_report.send(cfg, subject, body)
    if not args.no_run:
        print(f"总用时 {fmt_duration(time.time() - start)}")
    return 0 if psi_ok and ss_ok else 1


def entry():
    """入口：本次所有输出（含未捕获的异常、sys.exit 的错误信息）同时写到 logs/perf-<时间>.log，
    任务计划 /nopause 或后台运行时窗口关了也能事后排查。"""
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    LOGS.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = LOGS / f"perf-{stamp}.log"
    orig_out, orig_err = sys.stdout, sys.stderr
    # buffering=1 按行写盘：进程被任务计划强制结束时，日志里也能留下结束前的输出；
    # 默认换行转换把 \n 写成 \r\n，旧版记事本也能按行显示
    with open(log_path, "w", encoding="utf-8", buffering=1) as log:
        sys.stdout, sys.stderr = Tee(orig_out, log), Tee(orig_err, log)
        print(f"日志: {log_path}")
        try:
            prune_logs(LOG_KEEP_DAYS)
            return main(stamp, log_path)
        except SystemExit as e:  # argparse 报错、send() 里 sys.exit("配置缺失…") 等
            if isinstance(e.code, str):
                print(e.code, file=sys.stderr)
                return 1
            return e.code or 0
        except KeyboardInterrupt:
            print("已中断（已触发的 GitHub 运行不受影响）", file=sys.stderr)
            return 130
        except BaseException:  # SMTP 认证失败、超时等未预料的异常：traceback 也进日志
            traceback.print_exc()
            print(f"运行失败，详情见日志 {log_path}", file=sys.stderr)
            return 1
        finally:
            sys.stdout.flush()
            sys.stderr.flush()
            sys.stdout, sys.stderr = orig_out, orig_err


if __name__ == "__main__":
    sys.exit(entry())
