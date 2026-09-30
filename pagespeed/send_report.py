"""把 psi_results.csv 生成 PageSpeed 周报 HTML 邮件并通过 SMTP 发送。

用法:
    python send_report.py --preview          只生成 report_preview.html，不发邮件
    python send_report.py                    生成并发送（SMTP/收件人见 config.json 的 mail）
    python send_report.py --to a@x.com       测试发送：只发给指定收件人（忽略 cc/bcc）
    python send_report.py --periods 3        趋势表保留最近几期（默认用配置 report_periods）

页面类型按 URL 识别：根路径=Home，带 -p<数字> 的商品页=Detail，其余=Category。
同一天多次运行时，取当天最后一次结果。
邮件只用 table + 内联样式，兼容 Outlook / Gmail / Foxmail。
"""
import argparse
import csv
import html
import os
import re
import smtplib
import sys
import urllib.parse
from datetime import date
from email.header import Header
from email.mime.text import MIMEText
from email.utils import formataddr

from common import BASE, CONFIG_FILE, load_config, page_type, secret, ssl_context


PAGES = ["Home", "Category", "Detail"]
SITES = ["US", "CA"]
PERF_COL = "Performance(中位数)"
SI_COL = "Speed Index(s)(中位数)"

# Google 官方阈值：https://developer.chrome.com/docs/lighthouse/performance/speed-index
SI_LIMITS = {"PC": (1.3, 2.3), "Mobile": (3.4, 5.8)}
GOOD, AVG, POOR = ("#0c7a3e", "#e6f4ea"), ("#b35c00", "#fef3e2"), ("#c5221f", "#fce8e6")

FONT = "font-family:'Segoe UI',Arial,'Microsoft YaHei',sans-serif;"
C_TEXT, C_MUTED, C_LINE, C_HEAD = "#202124", "#5f6368", "#dadce0", "#f1f3f4"
DEVICE_BG = {"PC": "#e8f0fe", "Mobile": "#f3e8fd"}
DEVICE_NAME = {"PC": "Desktop", "Mobile": "Mobile"}


def load_results(csv_path):
    """返回 {日期: {(站点, 页面, 设备): 行}}，同一天同一格取最后一条。"""
    data = {}
    with open(csv_path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            day = row["时间"][:10]
            key = (row["站点"], page_type(row["URL"]), row["设备"])
            data.setdefault(day, {})[key] = row
    return data


def num(row, col):
    try:
        return float(row[col]) if row else None
    except (TypeError, ValueError):
        return None


def shown(value, metric):
    """与 show() 显示的精度一致（Performance 取整、Speed Index 一位小数）。
    着色和对比都按显示值算，避免出现“显示 1.3s 却不是 ≤1.3s 的颜色”这类矛盾。"""
    return round(value) if metric == "perf" else round(value, 1)


def rating(value, metric, device):
    if value is None:
        return None
    value = shown(value, metric)
    if metric == "perf":
        return GOOD if value >= 90 else AVG if value >= 50 else POOR
    good, avg = SI_LIMITS[device]
    return GOOD if value <= good else AVG if value <= avg else POOR


def show(value, metric):
    if value is None:
        return "-"
    return f"{value:.0f}" if metric == "perf" else f"{value:.1f}s"


def badge(value, metric, device, bold=True):
    """带底色的数值单元格内容。"""
    r = rating(value, metric, device)
    if not r:
        return f'<span style="color:{C_MUTED};">-</span>'
    fg, bg = r
    weight = "700" if bold else "400"
    return (f'<span style="display:inline-block;min-width:44px;padding:2px 6px;border-radius:10px;'
            f'background:{bg};color:{fg};font-weight:{weight};">{show(value, metric)}</span>')


def badge_td(value, metric, device, bold=True, extra=""):
    """趋势表用的数值单元格：颜色直接放在 td 上（不用 span 徽章）。
    桌面版 Outlook 不支持 span 的 inline-block/圆角/固定宽度，但支持 td 背景色；HTML 体积也小一半左右。"""
    base = "padding:6px 4px;border-left:1px solid #fff;"
    r = rating(value, metric, device)
    if not r:
        return td("-", f"{base}color:{C_MUTED};{extra}")
    fg, bg = r
    weight = "700" if bold else "400"
    return td(show(value, metric), f"{base}background:{bg};color:{fg};font-weight:{weight};{extra}")


def delta(cur, prev, metric):
    """与上期对比：Performance 升为好，Speed Index 降为好。按显示值相减，两格显示相同就是“持平”。"""
    if cur is None or prev is None:
        return ""
    diff = shown(cur, metric) - shown(prev, metric)
    if metric == "perf":
        diff = round(diff)
        if diff == 0:
            return f'<div style="font-size:11px;color:{C_MUTED};">持平</div>'
        better, text = diff > 0, f"{diff:+d}"
    else:
        diff = round(diff, 1)
        if diff == 0:
            return f'<div style="font-size:11px;color:{C_MUTED};">持平</div>'
        better, text = diff < 0, f"{diff:+.1f}s"
    color = GOOD[0] if better else POOR[0]
    arrow = "▲" if diff > 0 else "▼"
    return f'<div style="font-size:11px;color:{color};">{arrow} {text}</div>'


def td(content, extra=""):
    return f'<td style="padding:8px 10px;border-bottom:1px solid {C_LINE};text-align:center;{extra}">{content}</td>'


def th(content, extra=""):
    return (f'<th style="padding:8px 10px;border-bottom:1px solid {C_LINE};font-weight:600;'
            f'color:{C_TEXT};text-align:center;{extra}">{content}</th>')


def section_title(text, note=""):
    note_html = f'<span style="font-size:12px;font-weight:400;color:{C_MUTED};margin-left:8px;">{note}</span>' if note else ""
    return f'<div style="margin:28px 0 10px;font-size:16px;font-weight:600;color:{C_TEXT};">{text}{note_html}</div>'


def summary_table(cur, prev):
    """本期：每页一行，Desktop / Mobile 各两列，带与上期对比。"""
    out = [f'<table cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%;font-size:13px;{FONT}">']
    out.append("<tr>" + th("Site", f"background:{C_HEAD};").replace("<th ", '<th rowspan="2" ', 1)
               + th("页面", f"background:{C_HEAD};text-align:left;").replace("<th ", '<th rowspan="2" ', 1))
    for dev in ("PC", "Mobile"):
        out.append(th(DEVICE_NAME[dev], f"background:{DEVICE_BG[dev]};").replace("<th ", '<th colspan="2" ', 1))
    out.append("</tr><tr>")
    for dev in ("PC", "Mobile"):
        out.append(th("Performance", f"background:{DEVICE_BG[dev]};font-weight:400;font-size:12px;"))
        out.append(th("Speed Index", f"background:{DEVICE_BG[dev]};font-weight:400;font-size:12px;"))
    out.append("</tr>")

    for site in SITES:
        for i, page in enumerate(PAGES):
            any_row = cur.get((site, page, "PC")) or cur.get((site, page, "Mobile"))
            url = any_row["URL"] if any_row else ""
            name = (f'<a href="{html.escape(url)}" style="color:#1a73e8;text-decoration:none;">{page}</a>'
                    if url else page)
            out.append("<tr>")
            if i == 0:
                out.append(td(f"<b>{site}</b>", f"border-right:1px solid {C_LINE};").replace(
                    "<td ", f'<td rowspan="{len(PAGES)}" ', 1))
            out.append(td(name, "text-align:left;"))
            for dev in ("PC", "Mobile"):
                c, p = cur.get((site, page, dev)), prev.get((site, page, dev)) if prev else None
                for metric, col in (("perf", PERF_COL), ("si", SI_COL)):
                    v = num(c, col)
                    out.append(td(badge(v, metric, dev) + delta(v, num(p, col), metric)))
            out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def trend_table(data, days):
    """近几期趋势：结构同原 Excel 报表，最新一期加粗。"""
    groups = [("Desktop", "Performance", "PC", "perf", PERF_COL), ("Mobile", "Performance", "Mobile", "perf", PERF_COL),
              ("Desktop", "Speed Index", "PC", "si", SI_COL), ("Mobile", "Speed Index", "Mobile", "si", SI_COL)]
    out = [f'<table cellpadding="0" cellspacing="0" style="border-collapse:collapse;width:100%;font-size:12px;{FONT}">']
    out.append("<tr>" + th("日期", f"background:{C_HEAD};").replace("<th ", '<th rowspan="2" ', 1)
               + th("Site", f"background:{C_HEAD};").replace("<th ", '<th rowspan="2" ', 1))
    for dev_name, metric_name, dev, _, _ in groups:
        out.append(th(f"{dev_name}<br><span style='font-weight:400;font-size:11px;color:{C_MUTED};'>{metric_name}</span>",
                      f"background:{DEVICE_BG[dev]};border-left:2px solid #fff;").replace("<th ", '<th colspan="3" ', 1))
    out.append("</tr><tr>")
    for _, _, dev, _, _ in groups:
        for j, p in enumerate(PAGES):
            left = "border-left:2px solid #fff;" if j == 0 else ""
            out.append(th(p, f"background:{DEVICE_BG[dev]};font-weight:400;font-size:11px;{left}"))
    out.append("</tr>")

    for day in days:
        latest = day == days[-1]
        label = f"{day[5:7]}/{day[8:10]}/{day[:4]}"
        for i, site in enumerate(SITES):
            out.append("<tr>")
            if i == 0:
                weight = "font-weight:600;" if latest else ""
                out.append(td(label, f"white-space:nowrap;{weight}").replace("<td ", f'<td rowspan="{len(SITES)}" ', 1))
            out.append(td(site))
            for _, _, dev, metric, col in groups:
                for j, p in enumerate(PAGES):
                    left = f"border-left:2px solid {C_HEAD};" if j == 0 else ""
                    v = num(data[day].get((site, p, dev)), col)
                    out.append(badge_td(v, metric, dev, bold=latest, extra=left))
            out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def legend(compact=False):
    """compact: 合并邮件只有趋势表、没有 ▲▼ 对比，不显示那行说明。"""
    def dot(c, text):
        return (f'<span style="display:inline-block;padding:1px 8px;border-radius:10px;background:{c[1]};'
                f'color:{c[0]};margin-right:6px;">{text}</span>')
    lines = [
        "Performance：" + dot(GOOD, "90–100 良好") + dot(AVG, "50–89 需改进") + dot(POOR, "0–49 较差"),
        "Speed Index（Desktop）：" + dot(GOOD, "≤1.3s") + dot(AVG, "≤2.3s") + dot(POOR, ">2.3s")
        + "&nbsp;&nbsp;（Mobile）：" + dot(GOOD, "≤3.4s") + dot(AVG, "≤5.8s") + dot(POOR, ">5.8s"),
        "每项为同一页面连续检测 3 次的中位数；▲▼ 为与上期对比，绿色表示变好、红色表示变差。",
        "数据来源：Google PageSpeed Insights API（Lighthouse 实验室数据，Mobile 模拟低速 4G）。",
    ]
    if compact:
        del lines[2]  # 合并邮件没有 ▲▼ 对比；"中位数"说明并到数据来源这一行
        lines[-1] += "每项为连续 3 次的中位数。"
    return (f'<div style="margin-top:24px;padding:12px 14px;background:{C_HEAD};border-radius:6px;'
            f'font-size:12px;line-height:22px;color:{C_MUTED};">' + "<br>".join(lines) + "</div>")


def iso_week(day):
    """ISO 8601 周：周一为一周开始，含 1 月 4 日的周为第 1 周，如 2026-W40。"""
    y, w, _ = date.fromisoformat(day).isocalendar()
    return f"{y}-W{w:02d}"


def part_title(text, note=""):
    """合并邮件里区分各工具的大标题（PageSpeed / WebPageTest）。"""
    note_html = f'<span style="font-size:12px;font-weight:400;color:{C_MUTED};margin-left:8px;">{note}</span>' if note else ""
    return (f'<div style="margin:28px 0 0;padding-bottom:6px;border-bottom:2px solid #1a73e8;'
            f'font-size:18px;font-weight:600;color:#1a73e8;">{text}{note_html}</div>')


def build_html(data, periods, title="PageSpeed 性能周报", heading="", extra="", notice="", compact=False):
    """heading: PageSpeed 部分的大标题（合并邮件用）；extra: 追加在 PageSpeed 部分之后的 HTML；
    notice: 放在最前面的提示（如某项检测失败）；
    compact: 合并邮件用，只保留趋势表（不要本期结果表和各小标题）。"""
    days = sorted(data)[-periods:]
    cur = data[days[-1]]
    prev = data[days[-2]] if len(days) > 1 else None
    prev_note = f"对比上期 {days[-2][5:7]}/{days[-2][8:10]}" if prev else "暂无上期数据"

    if compact:
        content = [trend_table(data, days), legend(compact=True)]
    else:
        content = [section_title("本期结果", prev_note), summary_table(cur, prev),
                   section_title(f"近 {len(days)} 期趋势"), trend_table(data, days), legend()]
    body = [
        f'<div style="{FONT}color:{C_TEXT};max-width:960px;">',
        f'<div style="padding:18px 20px;background:#1a73e8;border-radius:8px 8px 0 0;color:#fff;">'
        f'<div style="font-size:20px;font-weight:600;">{html.escape(title)}</div></div>',
        f'<div style="padding:4px 20px 20px;border:1px solid {C_LINE};border-top:none;border-radius:0 0 8px 8px;">',
        notice,
        part_title(heading) if heading else "",
        *content,
        extra,
        "</div></div>",
    ]
    return "".join(body), days


def addr_list(value):
    """兼容数组或逗号/分号分隔的字符串。"""
    items = value if isinstance(value, list) else [value]
    return [a.strip() for item in items for a in str(item).replace(";", ",").split(",") if a.strip()]


def send(cfg, subject, body):
    m = cfg["mail"]
    to, cc, bcc = (addr_list(m[k]) for k in ("to", "cc", "bcc"))
    if not m["smtp_host"] or not to:
        sys.exit(f"{CONFIG_FILE} 的 mail.smtp_host / mail.to 未配置")
    sender = m["from"] or m["username"]

    msg = MIMEText(body, "html", "utf-8")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr((str(Header(m["from_name"], "utf-8")), sender)) if m["from_name"] else sender
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)

    security = m["security"].lower()
    ctx = ssl_context(cfg, m["verify_cert"])
    host, port = m["smtp_host"], int(m["smtp_port"])
    if security == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=60, context=ctx)
    else:
        server = smtplib.SMTP(host, port, timeout=60)
    try:
        if security == "starttls":
            server.starttls(context=ctx)
        if m["username"]:
            server.login(m["username"], secret(m, "password"))
        server.sendmail(sender, to + cc + bcc, msg.as_string())
    finally:
        server.quit()
    print(f"邮件已发送: {', '.join(to + cc + bcc)}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", help="结果 CSV（默认用配置 output_csv）")
    ap.add_argument("--periods", type=int, help="趋势表期数（默认用配置 report_periods）")
    ap.add_argument("--preview", action="store_true", help="只生成 report_preview.html，不发送")
    ap.add_argument("--to", help="临时指定收件人（逗号分隔），并忽略配置里的 cc/bcc，用于测试发送")
    args = ap.parse_args()

    cfg = load_config()
    if args.to:
        cfg["mail"].update(to=args.to, cc=[], bcc=[])
    csv_path = args.csv or cfg["output_csv"]
    data = load_results(csv_path)
    if not data:
        sys.exit(f"{csv_path} 没有数据")
    body, days = build_html(data, args.periods or cfg["report_periods"])

    # 主题模板占位符：{week}=ISO 周（2026-W40），{date}=检测日期（09/29/2026）
    day = days[-1]
    subject = cfg["mail"]["subject"].format(week=iso_week(day), date=f"{day[5:7]}/{day[8:10]}/{day[:4]}")

    preview = os.path.join(BASE, "report_preview.html")
    with open(preview, "w", encoding="utf-8") as f:
        f.write(f"<html><head><meta charset='utf-8'><title>{html.escape(subject)}</title></head>"
                f"<body style='margin:16px;background:#fff;'>{body}</body></html>")
    print(f"预览已生成: {preview}")
    if not args.preview:
        send(cfg, subject, body)


if __name__ == "__main__":
    main()
