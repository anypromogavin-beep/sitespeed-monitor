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
退出码: 0=两边都拿到数据并已发送(或已生成预览)，sitespeed 预算不达标不算失败;
        1=有一边失败(邮件仍会发送)或两边都失败(不发送)
"""
import argparse
import html
import json
import os
import subprocess
import sys
import time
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
from send_report import (C_HEAD, C_LINE, C_MUTED, FONT, GOOD, AVG, POOR, PAGES,  # noqa: E402
                         badge, delta, part_title, section_title, td, th)

SITESPEED_SITE = "US"
SS_VIEWS = [("first-view", "First View", "#e8f0fe"), ("repeat-view", "Repeat View", "#e6f4ea")]
TITLE = "PageSpeed & WebPageTest 性能周报"


# ---------- 执行两边检测 ----------

def run_checks(cfg):
    """同时启动两边检测，返回 (psi_ok, sitespeed_ran, sitespeed_log)。
    PageSpeed 输出直接显示在控制台（有进度）；sitespeed 输出写日志文件，避免两边进度交错。"""
    us_urls = [u for u in cfg["urls"] if site_of(u, cfg["site_by_domain"]) == SITESPEED_SITE]
    LOGS.mkdir(exist_ok=True)
    ss_log = LOGS / f"sitespeed-{datetime.now():%Y%m%d-%H%M%S}.log"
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
    psi_rc = subprocess.run([sys.executable, "-u", "psi_monitor.py"], cwd=PSI_DIR, env=env).returncode

    if ss_proc:
        if ss_proc.poll() is None:
            print("\n[WebPageTest] PageSpeed 已完成，等待 GitHub 测速结束...")
        ss_proc.wait()  # 成败由 last_run.json 判断，退出码非 0 可能只是预算不达标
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


def sitespeed_summary(cur, prev):
    out = [f'<table cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%;font-size:13px;{FONT}">',
           "<tr>" + th("Site", f"background:{C_HEAD};") + th("页面", f"background:{C_HEAD};text-align:left;")]
    for _, name, bg in SS_VIEWS:
        out.append(th(f"{name}<br><span style='font-weight:400;font-size:11px;color:{C_MUTED};'>Speed Index</span>",
                      f"background:{bg};"))
    out.append("</tr>")
    for i, page in enumerate(PAGES):
        any_row = next((cur.get((page, v)) for v, _, _ in SS_VIEWS if cur.get((page, v))), None)
        url = any_row["Url"] if any_row else ""
        name = (f'<a href="{html.escape(url)}" style="color:#1a73e8;text-decoration:none;">{page}</a>' if url else page)
        out.append("<tr>")
        if i == 0:
            out.append(td(f"<b>{SITESPEED_SITE}</b>", f"border-right:1px solid {C_LINE};").replace(
                "<td ", f'<td rowspan="{len(PAGES)}" ', 1))
        out.append(td(name, "text-align:left;"))
        for view, _, _ in SS_VIEWS:
            v = si_seconds(cur, page, view)
            out.append(td(badge(v, "si", "PC") + delta(v, si_seconds(prev, page, view), "si")))
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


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
                out.append(td(badge(si_seconds(cells, p, view), "si", "PC", bold=latest), f"padding:6px 4px;{left}"))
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
        "与上方 PageSpeed 的测试条件不同（PageSpeed Mobile 模拟低速 4G），两者数值不能直接比较，请各自看趋势。",
    ]
    return (f'<div style="margin-top:24px;padding:12px 14px;background:{C_HEAD};border-radius:6px;'
            f'font-size:12px;line-height:22px;color:{C_MUTED};">' + "<br>".join(lines) + "</div>")


def sitespeed_section(periods_n, last_run, budget_failed=False):
    periods = sitespeed_periods(periods_n)
    parts = [part_title("WebPageTest", "sitespeed.io · First View / Repeat View")]
    if budget_failed:
        parts.append(f'<div style="margin-top:12px;padding:8px 12px;background:{AVG[1]};color:{AVG[0]};'
                     f'border-radius:6px;font-size:12px;">本次有指标未达到 sitespeed.io 性能预算（sitespeed/settings.json），'
                     f'数据完整，未达标明细见 GitHub 报告的 Budget 页。</div>')
    if not periods:
        parts.append(f'<div style="margin-top:12px;color:{C_MUTED};">暂无 WebPageTest 数据</div>')
        return "".join(parts)
    cur_day, _, cur = periods[-1]
    prev = periods[-2][2] if len(periods) > 1 else None
    prev_note = f"对比上期 {periods[-2][0][5:7]}/{periods[-2][0][8:10]}" if prev else "暂无上期数据"
    parts += [section_title("本期结果", prev_note), sitespeed_summary(cur, prev),
              section_title(f"近 {len(periods)} 期趋势"), sitespeed_trend(periods), sitespeed_legend(last_run)]
    return "".join(parts)


def notice_box(messages):
    if not messages:
        return ""
    items = "<br>".join(f"⚠️ {m}" for m in messages)
    return (f'<div style="margin-top:16px;padding:10px 14px;background:{POOR[1]};color:{POOR[0]};'
            f'border-radius:6px;font-size:13px;line-height:22px;">{items}</div>')


# ---------- 主流程 ----------

def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="PageSpeed + WebPageTest 合并周报")
    ap.add_argument("--preview", action="store_true", help="只生成 report_preview.html，不发送")
    ap.add_argument("--no-run", action="store_true", help="不检测，直接用已有数据生成邮件")
    ap.add_argument("--to", help="临时指定收件人（逗号分隔），并忽略配置里的 cc/bcc，用于测试发送")
    args = ap.parse_args()

    cfg = load_config()
    start = time.time()
    notices = []
    psi_ok = ss_ok = True
    budget_failed = False
    if not args.no_run:
        psi_ok, ss_ran, ss_log = run_checks(cfg)
    last_run = json.loads(ss.LAST_RUN.read_text(encoding="utf-8")) if ss.LAST_RUN.exists() else None
    if not args.no_run:
        # sitespeed 退出码非 0 可能只是预算不达标；以是否拿到本次报告判断成败（没有 US 页面而跳过不算失败）
        ss_ok = not ss_ran or bool(last_run and last_run.get("artifacts"))
        budget_failed = ss_ok and last_run["conclusion"] != "success"
        if not psi_ok:
            notices.append("PageSpeed 本次检测失败，下方 PageSpeed 部分可能是上一期的数据，请查看控制台输出。")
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
        data, periods, title=TITLE, heading="PageSpeed Insights", notice=notice_box(notices),
        extra=sitespeed_section(periods, last_run, budget_failed))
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


if __name__ == "__main__":
    sys.exit(main())
