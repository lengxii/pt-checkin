#!/usr/bin/env python3
"""PT 站点批量签到核心模块"""

import os
import sys
import re
import json
import yaml
from datetime import datetime

CONFIG_PATH = os.path.expanduser("~/.hermes/pt-checkin/config.yaml")
DEFAULT_SITE_PACKAGES = [
    "/root/.hermes/hermes-agent/venv/lib/python3.11/site-packages",
    "/root/.hermes/hermes-agent/venv/local/lib/python3.11/dist-packages",
    "/root/.hermes/hermes-agent/venv/lib/python3/dist-packages",
    "/root/.hermes/hermes-agent/venv/lib/python3.11/dist-packages",
]


def bootstrap_pythonpath():
    """确保系统 python 也能导入 Hermes venv 里的依赖。"""
    extra_paths = []
    if os.environ.get("PT_CHECKIN_SITE_PACKAGES"):
        extra_paths.extend([p for p in os.environ["PT_CHECKIN_SITE_PACKAGES"].split(":") if p])
    extra_paths.extend(DEFAULT_SITE_PACKAGES)
    for path in extra_paths:
        if path and os.path.exists(path) and path not in sys.path:
            sys.path.insert(0, path)


bootstrap_pythonpath()


def load_config():
    """加载 YAML 配置"""
    with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
        return yaml.safe_load(f)


def save_config(config):
    """保存配置"""
    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
        yaml.dump(config, f, allow_unicode=True, default_flow_style=False, sort_keys=False)


def parse_cookies(cookie_str, domain):
    """把 cookie 字符串转成 Playwright 格式的数组"""
    cookies = []
    for part in cookie_str.split(';'):
        part = part.strip()
        if '=' in part:
            name, value = part.split('=', 1)
            cookies.append({
                "name": name.strip(),
                "value": value.strip(),
                "domain": f".{domain}",
                "path": "/"
            })
    return cookies





def checkin_site(site):
    """对单个站点执行签到，返回结果 dict"""
    from scrapling.fetchers import StealthyFetcher

    name = site['name']
    url = site['attendance_url']
    domain = site['domain']
    cookies = parse_cookies(site['cookies'], domain)

    result = {
        "name": name,
        "domain": domain,
        "time": datetime.now().strftime("%H:%M:%S"),
        "status": "unknown",
        "message": "",
        "raw_text": "",
    }

    try:
        page = StealthyFetcher.fetch(
            url,
            headless=True,
            solve_cloudflare=True,
            timeout=90000,
            wait=3000,
            cookies=cookies,
        )

        title = page.css('title::text').get() or ''
        body = page.css('body')
        text = body[0].get_all_text(strip=True) if body else ''

        # Cloudflare 拦截判断
        if 'Just a moment' in title or '安全验证' in text or 'Performing security' in text:
            result["status"] = "cf_blocked"
            result["message"] = "Cloudflare 拦截，未通过"
            return result

        # Cookie 过期 / 未登录判断
        if '登录' in text and '欢迎回来' not in text and 'UID' not in text:
            result["status"] = "cookie_expired"
            result["message"] = "Cookie 过期，需要更新"
            return result

        result["raw_text"] = text[:500]

        # 提取用户信息
        if 'UID' in text:
            uid_match = re.search(r'UID:\s*(\d+)', text)
            if uid_match:
                result["uid"] = uid_match.group(1)

        # 提取魔力值
        bonus_match = re.search(r'[\d,]+\.?\d*\s*\(签到已得(\d+)\)', text)
        if bonus_match:
            result["bonus_today"] = bonus_match.group(1)

        # 判断签到状态
        already = site.get('already_text', '已经签到过了')
        success = site.get('success_text', '签到成功')

        if already in text:
            result["status"] = "already"
            result["message"] = "今日已签到"
        elif success in text or '签到成功' in text:
            result["status"] = "success"
            result["message"] = "签到成功"
        elif '签到' in text:
            # 页面有"签到"文字但不包含成功/已签提示
            # 检查是否有实际的签到按钮（排除导航栏的 attendance 链接）
            # 注意：有些站签到链接是 <a> 文字含"签到"但 class 不含"签到"，也要匹配
            btn = page.xpath(
                '//input[@type="submit" and contains(@value,"签到")]'
                ' | //button[contains(text(),"签到")]'
                ' | //a[contains(@class,"签到")]'
                ' | //a[contains(text(),"签到")]'
            )
            # 排除导航栏的 attendance.php 链接（header 里的通用导航）
            real_btns = []
            for b in btn:
                href = b.attrib.get('href', '')
                text_content = b.get_all_text(strip=True) if hasattr(b, 'get_all_text') else ''
                # 排除纯导航链接（class 含 faqlink/nav 等，或文字只是"签到"且无表单关联）
                if href == 'attendance.php' and b.tag == 'a':
                    # 检查是否有关联的可提交表单（真正的签到按钮通常触发提交）
                    parent_form = b.xpath('./ancestor::form')
                    if parent_form:
                        real_btns.append(b)
                    # 没有表单关联的 attendance.php 链接通常是导航栏，跳过
                else:
                    real_btns.append(b)

            if real_btns:
                result["status"] = "need_click"
                result["message"] = "需要点击签到按钮"
            else:
                # 没有真正的签到按钮 — 可能是 Turnstile 验证或需要 JS 交互
                result["status"] = "need_click"
                result["message"] = "签到页面存在但无法自动提交（可能需要验证）"
        else:
            result["status"] = "unknown"
            result["message"] = "无法判断签到状态"

    except Exception as e:
        result["status"] = "error"
        result["message"] = f"异常: {type(e).__name__}: {str(e)[:100]}"

    return result


def checkin_all():
    """批量签到所有 enabled 站点，返回结果列表"""
    config = load_config()
    results = []

    for site in config.get('sites', []):
        if not site.get('enabled', True):
            results.append({
                "name": site['name'],
                "domain": site['domain'],
                "status": "skipped",
                "message": "已禁用，跳过",
            })
            continue

        r = checkin_site(site)
        results.append(r)

    return results


def format_results(results):
    """把结果格式化成可读文本"""
    lines = []
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines.append(f"📋 PT 签到报告 — {now}\n")

    status_emoji = {
        "success": "✅",
        "already": "☑️",
        "cookie_expired": "🔑",
        "cf_blocked": "🛡️",
        "error": "❌",
        "skipped": "⏭️",
        "need_click": "👆",
        "unknown": "❓",
    }

    for r in results:
        emoji = status_emoji.get(r['status'], "❓")
        line = f"{emoji} **{r['name']}** — {r.get('message', '')}"

        # 附加信息
        extras = []
        if r.get('uid'):
            extras.append(f"UID {r['uid']}")
        if r.get('bonus_today'):
            extras.append(f"今日 +{r['bonus_today']} 魔力")
        if extras:
            line += f" ({', '.join(extras)})"

        lines.append(line)

    # 统计
    total = len(results)
    ok = sum(1 for r in results if r['status'] in ('success', 'already'))
    fail = total - ok - sum(1 for r in results if r['status'] == 'skipped')
    lines.append(f"\n总计 {total} 站，成功 {ok}，失败 {fail}")

    return '\n'.join(lines)


def add_site(name, domain, attendance_url, cookies):
    """添加新站点"""
    config = load_config()
    # 检查是否已存在
    for s in config['sites']:
        if s['domain'] == domain:
            return False, f"{name} ({domain}) 已存在，如需更新请用 update 命令"

    config['sites'].append({
        'name': name,
        'domain': domain,
        'attendance_url': attendance_url,
        'cookies': cookies,
        'already_text': '已经签到过了',
        'success_text': '签到成功',
        'enabled': True,
    })
    save_config(config)
    return True, f"✅ 已添加 {name} ({domain})"


def remove_site(domain):
    """删除站点"""
    config = load_config()
    before = len(config['sites'])
    config['sites'] = [s for s in config['sites'] if s['domain'] != domain]
    after = len(config['sites'])
    if before == after:
        return False, f"未找到 {domain}"
    save_config(config)
    return True, f"✅ 已删除 {domain}"


def update_site_cookies(domain, cookies):
    """更新站点 cookie"""
    config = load_config()
    for s in config['sites']:
        if s['domain'] == domain:
            s['cookies'] = cookies
            save_config(config)
            return True, f"✅ {s['name']} cookie 已更新"
    return False, f"未找到 {domain}"


def toggle_site(domain, enabled=None):
    """启用/禁用站点"""
    config = load_config()
    for s in config['sites']:
        if s['domain'] == domain:
            if enabled is None:
                s['enabled'] = not s.get('enabled', True)
            else:
                s['enabled'] = enabled
            state = "启用" if s['enabled'] else "禁用"
            save_config(config)
            return True, f"✅ {s['name']} 已{state}"
    return False, f"未找到 {domain}"


def list_sites():
    """列出所有站点"""
    config = load_config()
    if not config.get('sites'):
        return "暂无站点，用 add 命令添加"

    lines = []
    for i, s in enumerate(config['sites'], 1):
        status = "🟢" if s.get('enabled', True) else "⚪"
        cookie_len = len(s.get('cookies', ''))
        lines.append(f"{status} {i}. **{s['name']}** ({s['domain']}) — cookie {cookie_len} 字符")
    return '\n'.join(lines)


# CLI 入口
if __name__ == '__main__':
    if len(sys.argv) < 2:
        print("Usage: checkin.py [run|list|add|remove|update|toggle]")
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == 'run':
        results = checkin_all()
        print(format_results(results))
    elif cmd == 'list':
        print(list_sites())
    elif cmd == 'json':
        results = checkin_all()
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        print(f"Unknown command: {cmd}")
