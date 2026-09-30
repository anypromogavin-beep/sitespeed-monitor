"""读取 config.json 及公共网络设置。"""
import json
import os
import re
import ssl
import sys
import urllib.parse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE, "config.json")

DEFAULTS = {
    "urls": [],
    "site_by_domain": {"anypromo.com": "US", "anypromo.ca": "CA"},
    "psi_api_key": "",
    "psi_api_key_env": "PSI_API_KEY",
    "proxy": "",
    "ca_file": "",
    "runs": 3,
    "timeout_seconds": 180,
    "output_csv": "psi_results.csv",
    "report_periods": 3,
    "mail": {
        "smtp_host": "",
        "smtp_port": 465,
        "security": "ssl",
        "verify_cert": True,
        "username": "",
        "password": "",
        "password_env": "PSI_SMTP_PASSWORD",
        "from": "",
        "from_name": "PageSpeed Monitor",
        "subject": "PageSpeed and WebPagetest {week}",
        "to": [],
        "cc": [],
        "bcc": [],
    },
}


def page_type(url):
    """根路径=Home，以 -p<数字> 结尾的商品页=Detail，其余=Category。"""
    path = urllib.parse.urlsplit(url).path.strip("/")
    if not path:
        return "Home"
    if re.search(r"-p\d+$", path):
        return "Detail"
    return "Category"


def secret(section, key):
    """优先取环境变量（<key>_env 指定的变量名），否则取配置里的明文值。"""
    env_name = section.get(f"{key}_env")
    return (os.environ.get(env_name) if env_name else None) or section.get(key) or ""


def load_config(path=CONFIG_FILE):
    if not os.path.exists(path):
        sys.exit(f"未找到配置文件 {path}，请复制 config.example.json 为 config.json 后填写")
    with open(path, encoding="utf-8") as f:
        user = json.load(f)
    cfg = {**DEFAULTS, **user, "mail": {**DEFAULTS["mail"], **user.get("mail", {})}}
    out = cfg["output_csv"]
    cfg["output_csv"] = out if os.path.isabs(out) else os.path.join(BASE, out)
    return cfg


def ssl_context(cfg, verify=True):
    if not verify:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context(cafile=cfg["ca_file"] or None)


def build_opener(cfg):
    handlers = [urllib.request.HTTPSHandler(context=ssl_context(cfg))]
    if cfg["proxy"]:
        handlers.append(urllib.request.ProxyHandler({"http": cfg["proxy"], "https": cfg["proxy"]}))
    return urllib.request.build_opener(*handlers)
