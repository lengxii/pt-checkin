#!/usr/bin/env python3
"""PT 站点批量签到核心模块 — v2 并行版"""

import os
import sys
import re
import json
import time
import random
import logging
import argparse
import yaml
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

CONFIG_PATH = os.path.expanduser("~/.hermes/pt-checkin/config.yaml")
LOG_DIR = os.path.expanduser("~/.hermes/pt-checkin/logs")
MAX_WORKERS = 2
MAX_RETRIES = 3
RETRYABLE = {"error", "cf_blocked", "need_click"}

DEFAULT_SITE_PACKAGES = [
    "/root/.hermes/hermes-agent/venv/lib/python3.11/site-packages",
    "/root/.hermes/hermes-agent/venv/local/lib/python3.11/dist-packages",
    "/root/.hermes/hermes-agent/venv/lib/python3/dist-packages",
    "/root/.hermes/hermes-agent/venv/lib/python3.11/dist-packages",
]

# ── defaults (config 中可省略) ──────────────────────────────
DEFAULT_ALREADY_TEXT = "已经签到过了"
DEFAULT_SUCCESS_TEXT = "签到成功"


def bootstrap_pythonpath():
    extra = os.environ.get("PT_CHECKIN_SITE_PACKAGES", "")
    paths = [p for p in extra.split(":") if p] + DEFAULT_SITE_PACKAGES
    for p in paths:
        if p and os.path.exists(p) and p not in sys.path:
            sys.path.insert(0, p)


bootstrap_pythonpath()

# ── logging ─────────────────────────────────────────────────
os.makedirs(LOG_DIR, exist_ok=True)
_log_file = os.path.join(LOG_DIR, f"{datetime.now():%Y-%m-%d}.log")
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.FileHandler(_log_file, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger("pt-checkin")


# ── config helpers ──────────────────────────────────────────
def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def save_config(config):
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.dump(config, f, allow_unicode=True, default_flow_style=False, sort_keys=False)


def parse_cookies(cookie_str, domain):
    cookies = []
    for part in cookie_str.split(";"):
        part = part.strip()
        if "=" in part:
            name, value = part.split("=", 1)
            cookies.append({"name": name.strip(), "value": value.strip(),
                            "domain": f".{domain}", "path": "/"})
    return cookies


# ── core checkin ────────────────────────────────────────────
def checkin_site(site):
    from scrapling.fetchers import StealthyFetcher

    name = site["name"]
    url = site["attendance_url"]
    domain = site["domain"]
    cookies = parse_cookies(site["cookies"], domain)
    already_text = site.get("already_text", DEFAULT_ALREADY_TEXT)
    success_text = site.get("success_text", DEFAULT_SUCCESS_TEXT)

    result = {"name": name, "domain": domain,
              "time": datetime.now().strftime("%H:%M:%S"),
              "status": "unknown", "message": "", "raw_text": ""}

    try:
        page = StealthyFetcher.fetch(
            url, headless=True, solve_cloudflare=True,
            timeout=30000, wait=3000, cookies=cookies,
        )
        title = (page.css("title::text").get() or "").strip()
        body = page.css("body")
        text = body[0].get_all_text(strip=True) if body else ""

        # ── Cloudflare 拦截 ──
        if "Just a moment" in title or "安全验证" in text or "Performing security" in text:
            result["status"] = "cf_blocked"
            result["message"] = "Cloudflare 拦截"
            return result

        # ── Cookie 过期 ──
        if "登录" in text and "欢迎回来" not in text and "UID" not in text:
            result["status"] = "cookie_expired"
            result["message"] = "Cookie 过期，需要更新"
            return result

        result["raw_text"] = text[:500]

        # ── 提取 UID ──
        uid_match = re.search(r"UID:\s*(\d+)", text)
        if uid_match:
            result["uid"] = uid_match.group(1)

        # ── 提取今日魔力 ──
        bonus_match = re.search(r"[\d,]+\.?\d*\s*\(签到已得(\d+)\)", text)
        if bonus_match:
            result["bonus_today"] = bonus_match.group(1)

        # ── 签到状态判断 ──
        if already_text in text:
            result["status"] = "already"
            result["message"] = "今日已签到"
        elif success_text in text or "签到成功" in text:
            result["status"] = "success"
            result["message"] = "签到成功"
        elif "签到" in text:
            # 有"签到"文字但无成功/已签 — 尝试自动提交
            btn = _find_submit_btn(page)
            if btn is not None:
                result = _try_form_submit(page, url, cookies, success_text, result)
            else:
                result["status"] = "need_click"
                result["message"] = "签到页面存在但无可用按钮"
        else:
            result["status"] = "unknown"
            result["message"] = "无法判断签到状态"

    except Exception as e:
        result["status"] = "error"
        result["message"] = f"异常: {type(e).__name__}: {str(e)[:100]}"

    return result


def _find_submit_btn(page):
    """在页面中查找真正的签到提交按钮，排除导航链接。"""
    btns = page.xpath(
        '//input[@type="submit" and contains(@value,"签到")]'
        ' | //button[contains(text(),"签到")]'
        ' | //a[contains(@class,"签到")]'
        ' | //a[contains(text(),"签到")]'
    )
    for b in btns:
        href = b.attrib.get("href", "")
        # 排除纯导航链接 (attendance.php 且不在 form 内)
        if href == "attendance.php" and b.tag == "a":
            if b.xpath("./ancestor::form"):
                return b
        else:
            return b
    return None


def _try_form_submit(page, url, cookies, success_text, result):
    """尝试自动 POST 签到表单。成功返回更新后的 result，失败回退原 result。"""
    from scrapling.fetchers import StealthyFetcher

    form = page.xpath('//form[contains(@action,"attendance") or .//input[contains(@value,"签到")]]')
    if not form:
        form = page.xpath("//form")

    if not form:
        result["status"] = "need_click"
        result["message"] = "找不到签到表单"
        return result

    form = form[0]
    action = form.attrib.get("action", "")
    if action and not action.startswith("http"):
        from urllib.parse import urljoin
        action = urljoin(url, action)
    if not action:
        action = url

    # 收集隐藏字段
    fields = {}
    for inp in form.xpath('.//input[@type="hidden"]'):
        n = inp.attrib.get("name")
        v = inp.attrib.get("value", "")
        if n:
            fields[n] = v

    log.info(f"  {result['name']}: POST {action} fields={list(fields.keys())}")

    try:
        resp = StealthyFetcher.fetch(
            action, headless=True, solve_cloudflare=True,
            timeout=30000, wait=2000, cookies=cookies,
            extra_headers={"Content-Type": "application/x-www-form-urlencoded"},
            body="&".join(f"{k}={v}" for k, v in fields.items()),
        )
        resp_text = resp.css("body")[0].get_all_text(strip=True) if resp.css("body") else ""
        if success_text in resp_text or "签到成功" in resp_text:
            result["status"] = "success"
            result["message"] = "自动提交签到成功"
            # 提取魔力
            m = re.search(r"[\d,]+\.?\d*\s*\(签到已得(\d+)\)", resp_text)
            if m:
                result["bonus_today"] = m.group(1)
        elif "已经签到过了" in resp_text:
            result["status"] = "already"
            result["message"] = "今日已签到"
        else:
            result["status"] = "need_click"
            result["message"] = "表单提交未成功，请手动签到"
    except Exception as e:
        log.warning(f"  {result['name']}: 表单提交异常 {e}")
        result["status"] = "need_click"
        result["message"] = f"表单提交失败: {type(e).__name__}"

    return result


# ── parallel orchestrator ───────────────────────────────────
def _worker(site):
    """单站签到 worker (含随机延时防并发触发 CF)。"""
    time.sleep(random.uniform(0.5, 2.0))
    return checkin_site(site)


def checkin_all():
    config = load_config()
    sites = [s for s in config.get("sites", []) if s.get("enabled", True)]
    skipped = [s for s in config.get("sites", []) if not s.get("enabled", True)]

    results = []

    # 并行签到
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(_worker, s): s for s in sites}
        for fut in as_completed(futures):
            site = futures[fut]
            try:
                r = fut.result()
            except Exception as e:
                r = {"name": site["name"], "domain": site["domain"],
                     "status": "error", "message": f"线程异常: {e}",
                     "time": datetime.now().strftime("%H:%M:%S")}

            # retry
            retries = 0
            while r["status"] in RETRYABLE and retries < MAX_RETRIES:
                retries += 1
                delay = 2 * retries
                log.info(f"  ↻ {site['name']} 第{retries}次重试 ({delay}s 后)...")
                time.sleep(delay)
                try:
                    r = _worker(site)
                except Exception as e:
                    r = {"name": site["name"], "domain": site["domain"],
                         "status": "error", "message": f"重试异常: {e}",
                         "time": datetime.now().strftime("%H:%M:%S")}

            if retries and r["status"] in RETRYABLE:
                r["message"] += f"（已重试{MAX_RETRIES}次）"

            results.append(r)

    # 禁用的站
    for s in skipped:
        results.append({"name": s["name"], "domain": s["domain"],
                        "status": "skipped", "message": "已禁用，跳过"})

    # 按 config 顺序排列
    order = {s["domain"]: i for i, s in enumerate(config.get("sites", []))}
    results.sort(key=lambda r: order.get(r["domain"], 999))

    _save_last_results(results)
    return results


def _save_last_results(results):
    path = os.path.join(os.path.dirname(CONFIG_PATH), "last_results.json")
    data = {r["domain"]: r for r in results}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ── formatting ──────────────────────────────────────────────
def format_results(results):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines = [f"📋 PT 签到报告 — {now}", ""]

    emoji_map = {
        "success": "✅", "already": "☑️", "cookie_expired": "🔑",
        "cf_blocked": "🛡️", "error": "❌", "skipped": "⏭️",
        "need_click": "👆", "unknown": "❓",
    }

    for r in results:
        e = emoji_map.get(r["status"], "❓")
        line = f"{e} {r['name']} — {r.get('message', '')}"
        extras = []
        if r.get("uid"):
            extras.append(f"UID {r['uid']}")
        if r.get("bonus_today"):
            extras.append(f"今日 +{r['bonus_today']} 魔力")
        if extras:
            line += f" ({', '.join(extras)})"
        lines.append(line)

    total = len(results)
    ok = sum(1 for r in results if r["status"] in ("success", "already"))
    fail = total - ok - sum(1 for r in results if r["status"] == "skipped")
    lines.append(f"\n总计 {total} 站，成功 {ok}，失败 {fail}")
    return "\n".join(lines)


# ── site management ─────────────────────────────────────────
def add_site(name, domain, attendance_url, cookies):
    config = load_config()
    for s in config["sites"]:
        if s["domain"] == domain:
            return False, f"{name} ({domain}) 已存在"
    config["sites"].append({
        "name": name, "domain": domain,
        "attendance_url": attendance_url, "cookies": cookies,
        "enabled": True,
    })
    save_config(config)
    return True, f"✅ 已添加 {name} ({domain})"


def remove_site(domain):
    config = load_config()
    before = len(config["sites"])
    config["sites"] = [s for s in config["sites"] if s["domain"] != domain]
    if len(config["sites"]) == before:
        return False, f"未找到 {domain}"
    save_config(config)
    return True, f"✅ 已删除 {domain}"


def update_site_cookies(domain, cookies):
    config = load_config()
    for s in config["sites"]:
        if s["domain"] == domain:
            s["cookies"] = cookies
            save_config(config)
            return True, f"✅ {s['name']} cookie 已更新"
    return False, f"未找到 {domain}"


def toggle_site(domain, enabled=None):
    config = load_config()
    for s in config["sites"]:
        if s["domain"] == domain:
            if enabled is None:
                s["enabled"] = not s.get("enabled", True)
            else:
                s["enabled"] = enabled
            state = "启用" if s["enabled"] else "禁用"
            save_config(config)
            return True, f"✅ {s['name']} 已{state}"
    return False, f"未找到 {domain}"


def list_sites():
    config = load_config()
    if not config.get("sites"):
        return "暂无站点"
    lines = []
    for i, s in enumerate(config["sites"], 1):
        st = "🟢" if s.get("enabled", True) else "⚪"
        ck = len(s.get("cookies", ""))
        lines.append(f"{st} {i}. {s['name']} ({s['domain']}) — cookie {ck}字符")
    return "\n".join(lines)


def show_status():
    path = os.path.join(os.path.dirname(CONFIG_PATH), "last_results.json")
    if not os.path.exists(path):
        return "暂无签到记录"
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    lines = []
    emoji_map = {
        "success": "✅", "already": "☑️", "cookie_expired": "🔑",
        "cf_blocked": "🛡️", "error": "❌", "need_click": "👆", "unknown": "❓",
    }
    for domain, r in data.items():
        e = emoji_map.get(r.get("status"), "❓")
        t = r.get("time", "??:??")
        lines.append(f"{e} {r['name']} ({domain}) — {r.get('message', '')} [{t}]")
    return "\n".join(lines)


# ── CLI ─────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="PT 站点批量签到")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("run", help="立即签到所有站点")
    sub.add_parser("list", help="列出站点")
    sub.add_parser("status", help="查看上次签到状态")

    p_add = sub.add_parser("add", help="添加站点")
    p_add.add_argument("name")
    p_add.add_argument("domain")
    p_add.add_argument("url")
    p_add.add_argument("cookies")

    p_rm = sub.add_parser("remove", help="删除站点")
    p_rm.add_argument("domain")

    p_ck = sub.add_parser("cookie", help="更新 cookie")
    p_ck.add_argument("domain")
    p_ck.add_argument("cookies")

    p_en = sub.add_parser("enable", help="启用站点")
    p_en.add_argument("domain")

    p_dis = sub.add_parser("disable", help="禁用站点")
    p_dis.add_argument("domain")

    args = parser.parse_args()

    if args.cmd == "run":
        results = checkin_all()
        print(format_results(results))
    elif args.cmd == "list":
        print(list_sites())
    elif args.cmd == "status":
        print(show_status())
    elif args.cmd == "add":
        ok, msg = add_site(args.name, args.domain, args.url, args.cookies)
        print(msg)
    elif args.cmd == "remove":
        ok, msg = remove_site(args.domain)
        print(msg)
    elif args.cmd == "cookie":
        ok, msg = update_site_cookies(args.domain, args.cookies)
        print(msg)
    elif args.cmd == "enable":
        ok, msg = toggle_site(args.domain, enabled=True)
        print(msg)
    elif args.cmd == "disable":
        ok, msg = toggle_site(args.domain, enabled=False)
        print(msg)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
