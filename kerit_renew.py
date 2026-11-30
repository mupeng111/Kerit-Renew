import os
import time
import json
import socket
import imaplib
import email
import re
import datetime
import subprocess
import urllib.request
import urllib.parse
import requests
from seleniumbase import SB

# ============================================================
# 工具函数
# ============================================================

def mask_email(email_str: str) -> str:
    """掩码邮箱：保留第一个字符和@前最后一个字符，其他用*替代"""
    if "@" not in email_str:
        return "***"
    local, domain = email_str.split("@", 1)
    if len(local) > 2:
        return local[0] + "*" * (len(local) - 2) + local[-1] + "@" + domain
    return local[0] + "*" * max(0, len(local) - 1) + ("" if len(local) == 1 else local[-1]) + "@" + domain


def ensure_connected(sb):
    """确保 UC 模式下 WebDriver 处于连接状态"""
    try:
        if hasattr(sb, "is_connected") and not sb.is_connected():
            print("🔌 检测到 WebDriver 已断开，正在重新连接...")
            sb.connect()
    except Exception as e:
        print(f"⚠️ 检查/重连 WebDriver 异常: {e}")


def safe_type(sb, selector: str, text: str):
    """优先使用 SeleniumBase 输入，若值未写入再用原生 setter 兜底"""
    sb.wait_for_element_visible(selector, timeout=20)
    sb.click(selector)
    sb.type(selector, text)
    cur_val = sb.execute_script(
        "var el = document.querySelector(arguments[0]); return el ? el.value : '';",
        selector
    )
    if cur_val != text:
        sb.execute_script("""
            var el = document.querySelector(arguments[0]);
            var val = arguments[1];
            if (!el) return;
            var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
            setter.call(el, val);
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
        """, selector, text)


# ============================================================
# 配置（从环境变量读取）
# ============================================================

_raw_account = os.environ.get("KERIT_ACCOUNT", "").strip()
_parts = [p.strip() for p in _raw_account.split(",", 2)]
if len(_parts) < 2 or not _parts[0]:
    raise ValueError("KERIT_ACCOUNT 格式错误，应为: 邮箱,Kerit登录密码 或 邮箱,Kerit登录密码,Gmail应用密码")

KERIT_EMAIL    = _parts[0]
KERIT_PASSWORD = _parts[1]
GMAIL_PASSWORD = _parts[2].replace(" ", "") if len(_parts) >= 3 else ""

PROXY_CONFIG = (os.getenv("PROXY_NODE") or os.getenv("GOST_PROXY") or "").strip()
PROXY_HOST   = "127.0.0.1"
PROXY_PORT   = int(os.getenv("GOST_PORT", "8080"))

MASKED_EMAIL  = mask_email(KERIT_EMAIL)
LOGIN_URL     = "https://billing.kerit.cloud/"
DASHBOARD_URL = "https://billing.kerit.cloud/dashboard"

_tg_raw = os.environ.get("TG_BOT", "").strip()
if _tg_raw and "," in _tg_raw:
    _tg = _tg_raw.split(",", 1)
    TG_CHAT_ID = _tg[0].strip()
    TG_TOKEN   = _tg[1].strip()
else:
    TG_CHAT_ID = ""
    TG_TOKEN   = ""


# ============================================================
# 本地代理检测与 IP 查询
# ============================================================

def get_local_proxy(max_retries=5):
    if not PROXY_CONFIG:
        print("⚠️ 未配置 PROXY_NODE / GOST_PROXY，使用直连模式")
        return None, None

    for attempt in range(1, max_retries + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            if s.connect_ex((PROXY_HOST, PROXY_PORT)) == 0:
                req_proxy = f"http://{PROXY_HOST}:{PROXY_PORT}"
                sb_proxy = f"{PROXY_HOST}:{PROXY_PORT}"
                print(f"✅ 检测到本地代理已就绪：{req_proxy}")
                return req_proxy, sb_proxy
        print(f"⏳ 等待本地代理端口 {PROXY_HOST}:{PROXY_PORT} 就绪 ({attempt}/{max_retries})...")
        time.sleep(2)

    print("⚠️ 本地代理未响应，将回退为直连模式")
    return None, None


def mask_ip(ip: str) -> str:
    return ip.rsplit(".", 1)[0] + ".***"


def check_ip(proxy: str = None) -> str:
    try:
        proxies = {"http": proxy, "https": proxy} if proxy else None
        r = requests.get(
            "http://ip-api.com/json/?fields=status,query,countryCode",
            proxies=proxies,
            timeout=30
        ).json()
        if r.get("status") == "success":
            ip_str = f"{mask_ip(r['query'])} ({r['countryCode']})"
            mode = "✅ 代理" if proxy else "⚠️ 直连"
            return f"{ip_str} [{mode}]"
    except Exception as e:
        print(f"⚠️ 查询 IP 归属地失败：{e}")
    mode = "✅ 代理" if proxy else "⚠️ 直连"
    return f"未知 IP [{mode}]"


# ============================================================
# TG 推送
# ============================================================

def now_str():
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def send_tg(result, server_name=None, remaining=None, ip_info=None, email=None):
    lines = [
        "🎮 Kerit 服务器续期通知",
        f"🕐 运行时间: {now_str()}",
    ]
    if email:
        tg_user_id = TG_CHAT_ID if TG_CHAT_ID else "0000"
        tg_user_link = f'<a href="tg://user?id={tg_user_id}">{email}</a>'
        lines.append(f"📮 邮箱: {tg_user_link}")

    lines.append(f"📊 续期结果: {result}")
    if server_name:
        lines.append(f"🖥 服务器: {server_name}")
    if remaining:
        lines.append(f"⏱️ 剩余时长: {remaining}")
    if ip_info:
        lines.append(f"🌐 IP信息: {ip_info}")
    msg = "\n".join(lines)

    if not TG_TOKEN or not TG_CHAT_ID:
        print("⚠️ TG未配置，跳过推送")
        return

    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": TG_CHAT_ID,
        "text": msg,
        "parse_mode": "HTML",
    }).encode()
    try:
        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=15):
            print("📨 TG推送成功")
    except Exception as e:
        print(f"⚠️ TG推送失败：{e}")


# ============================================================
# IMAP 读取 Gmail OTP
# ============================================================

def fetch_otp_from_gmail(wait_seconds=60) -> str:
    print(f"📬 连接Gmail，等待{wait_seconds}s...")
    deadline = time.time() + wait_seconds

    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(KERIT_EMAIL, GMAIL_PASSWORD)
    except imaplib.IMAP4.error as e:
        print(f"❌ Gmail 认证失败: {e}")
        raise TimeoutError(f"Gmail 认证失败: {e}")

    spam_folder = None
    _, folder_list = mail.list()
    for f in folder_list:
        decoded = f.decode("utf-8", errors="ignore")
        if any(k in decoded for k in ["Spam", "Junk", "垃圾", "spam", "junk"]):
            match = re.search(r'"([^"]+)"\s*$', decoded) or re.search(r'(\S+)\s*$', decoded)
            if match:
                spam_folder = match.group(1).strip('"')
                break

    folders_to_check = ["INBOX"] + ([spam_folder] if spam_folder else [])
    seen_uids = {}
    for folder in folders_to_check:
        try:
            status, _ = mail.select(folder)
            if status == "OK":
                _, data = mail.uid("search", None, "ALL")
                seen_uids[folder] = set(data[0].split())
            else:
                seen_uids[folder] = set()
        except Exception:
            seen_uids[folder] = set()

    while time.time() < deadline:
        time.sleep(5)
        for folder in folders_to_check:
            try:
                status, _ = mail.select(folder)
                if status != "OK":
                    continue
                _, data = mail.uid("search", None, 'FROM "kerit"')
                all_uids = set(data[0].split())
                new_uids = all_uids - seen_uids[folder]

                for uid in new_uids:
                    seen_uids[folder].add(uid)
                    _, msg_data = mail.uid("fetch", uid, "(RFC822)")
                    raw = msg_data[0][1]
                    msg = email.message_from_bytes(raw)

                    body = ""
                    if msg.is_multipart():
                        for part in msg.walk():
                            if part.get_content_type() == "text/plain":
                                body = part.get_payload(decode=True).decode("utf-8", errors="ignore")
                                break
                        if not body:
                            for part in msg.walk():
                                if part.get_content_type() == "text/html":
                                    html = part.get_payload(decode=True).decode("utf-8", errors="ignore")
                                    body = re.sub(r'<[^>]+>', ' ', html)
                                    break
                    else:
                        body = msg.get_payload(decode=True).decode("utf-8", errors="ignore")

                    otp = re.search(r'\b(\d{4,6})\b', body)
                    if otp:
                        code = otp.group(1)
                        print(f"✅ Gmail OTP: {code}")
                        mail.logout()
                        return code
            except Exception as e:
                print(f"⚠️ 检查{folder}出错: {e}")

    mail.logout()
    raise TimeoutError("❌ Gmail超时")


# ============================================================
# xdotool 与 hCaptcha 处理
# ============================================================

def xdotool_click(x, y):
    x, y = int(x), int(y)
    try:
        result = subprocess.run(
            ["xdotool", "search", "--onlyvisible", "--class", "chrome"],
            capture_output=True, text=True, timeout=3
        )
        wids = [w for w in result.stdout.strip().split('\n') if w]
        if wids:
            subprocess.run(["xdotool", "windowactivate", wids[-1]], timeout=2, stderr=subprocess.DEVNULL)
            time.sleep(0.2)
        subprocess.run(["xdotool", "mousemove", str(x), str(y)], timeout=2, check=True)
        time.sleep(0.15)
        subprocess.run(["xdotool", "click", "1"], timeout=2, check=True)
        print(f"📐 坐标点击成功: ({x}, {y})")
        return True
    except Exception as e:
        print(f"⚠️ xdotool点击失败：{e}")
        return False


def get_window_offset(sb):
    try:
        result = subprocess.run(
            ["xdotool", "search", "--onlyvisible", "--class", "chrome"],
            capture_output=True, text=True, timeout=3
        )
        wids = [w for w in result.stdout.strip().split('\n') if w]
        if wids:
            geo = subprocess.run(
                ["xdotool", "getwindowgeometry", "--shell", wids[-1]],
                capture_output=True, text=True, timeout=3
            ).stdout
            geo_dict = {}
            for line in geo.strip().split('\n'):
                if '=' in line:
                    k, v = line.split('=', 1)
                    geo_dict[k.strip()] = int(v.strip())
            win_x = geo_dict.get('X', 0)
            win_y = geo_dict.get('Y', 0)
            info = sb.execute_script(
                "return { outer: window.outerHeight, inner: window.innerHeight };"
            )
            toolbar = info['outer'] - info['inner']
            if not (30 <= toolbar <= 200):
                toolbar = 87
            return win_x, win_y, toolbar
    except Exception:
        pass
    return 0, 0, 87


def get_hcaptcha_token(sb) -> str:
    """获取页面当前 hCaptcha 或 Turnstile 响应 Token"""
    try:
        token = sb.execute_script("""
            return (function() {
                var els = document.querySelectorAll(
                    'textarea[name="h-captcha-response"], input[name="h-captcha-response"], input[name="cf-turnstile-response"]'
                );
                for (var i = 0; i < els.length; i++) {
                    if (els[i].value && els[i].value.length > 20) return els[i].value;
                }
                var iframes = document.querySelectorAll('iframe[data-hcaptcha-response]');
                for (var j = 0; j < iframes.length; j++) {
                    var v = iframes[j].getAttribute('data-hcaptcha-response');
                    if (v && v.length > 20) return v;
                }
                try {
                    if (window.hcaptcha && typeof window.hcaptcha.getResponse === 'function') {
                        var h = window.hcaptcha.getResponse();
                        if (h && h.length > 20) return h;
                    }
                } catch (e) {}
                return '';
            })();
        """)
        return token or ''
    except Exception:
        return ''


def locate_hcaptcha_checkbox(sb):
    """定位可见的 hCaptcha 勾选框 iframe 并滚动居中"""
    try:
        return sb.execute_script("""
            return (function() {
                var iframes = document.querySelectorAll('iframe');
                for (var i = 0; i < iframes.length; i++) {
                    var src = (iframes[i].src || '').toLowerCase();
                    if (src.indexOf('hcaptcha') === -1 && src.indexOf('turnstile') === -1) continue;
                    var s = window.getComputedStyle(iframes[i]);
                    var r = iframes[i].getBoundingClientRect();
                    if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity || '1') === 0) continue;
                    if (r.width >= 200 && r.height >= 50 && r.height <= 140) {
                        iframes[i].scrollIntoView({ block: 'center', inline: 'center' });
                        var r2 = iframes[i].getBoundingClientRect();
                        return {
                            click_x: Math.round(r2.x + 28),
                            click_y: Math.round(r2.y + r2.height / 2),
                            w: Math.round(r2.width),
                            h: Math.round(r2.height)
                        };
                    }
                }
                return null;
            })();
        """)
    except Exception:
        return None


def is_hcaptcha_challenge_open(sb) -> bool:
    """检测 hCaptcha 是否弹出了图片选择验证窗口"""
    try:
        return bool(sb.execute_script("""
            return (function() {
                var iframes = document.querySelectorAll('iframe');
                for (var i = 0; i < iframes.length; i++) {
                    var src = (iframes[i].src || '').toLowerCase();
                    if (src.indexOf('hcaptcha') === -1) continue;
                    var r = iframes[i].getBoundingClientRect();
                    if (r.width > 250 && r.height > 250) {
                        var cur = iframes[i];
                        var visible = true;
                        while (cur && cur.nodeType === 1) {
                            var s = window.getComputedStyle(cur);
                            if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity || '1') === 0) {
                                visible = false;
                                break;
                            }
                            cur = cur.parentElement;
                        }
                        if (visible) return true;
                    }
                }
                return false;
            })();
        """))
    except Exception:
        return False


def solve_hcaptcha(sb, max_attempts=2) -> str:
    """
    尝试点击 hCaptcha 复选框。
    返回: 'passed' | 'challenge' | 'failed'
    """
    if len(get_hcaptcha_token(sb)) > 20:
        print("✅ hCaptcha Token 已就绪")
        return "passed"

    for attempt in range(1, max_attempts + 1):
        coords = None
        for _ in range(10):
            coords = locate_hcaptcha_checkbox(sb)
            if coords:
                break
            time.sleep(1)

        if not coords:
            print(f"⚠️ 第{attempt}次未找到可见 hCaptcha 复选框")
            continue

        time.sleep(0.5)
        win_x, win_y, toolbar = get_window_offset(sb)
        abs_x = coords["click_x"] + win_x
        abs_y = coords["click_y"] + win_y + toolbar
        print(f"🖱️ 第{attempt}/{max_attempts}次点击 hCaptcha 复选框: ({abs_x}, {abs_y})")
        xdotool_click(abs_x, abs_y)

        challenge_seen_at = None
        for _ in range(30):
            time.sleep(0.5)
            if len(get_hcaptcha_token(sb)) > 20:
                print("✅ hCaptcha 验证直接通过！")
                return "passed"
            if is_hcaptcha_challenge_open(sb):
                if challenge_seen_at is None:
                    challenge_seen_at = time.time()
                elif time.time() - challenge_seen_at >= 2.5:
                    print("⚠️ hCaptcha 弹出了图片选择验证，纯点击无法自动通过")
                    sb.save_screenshot("hcaptcha_challenge.png")
                    return "challenge"

        print(f"⚠️ 第{attempt}次勾选后未拿到 Token，重试...")
        time.sleep(2)

    sb.save_screenshot("hcaptcha_fail.png")
    return "failed"


# ============================================================
# 新版 Free Hosting 续期流程
# ============================================================

def parse_free_hosting_state(sb) -> dict:
    """解析新版 Free Hosting 面板上的服务器名称、剩余时间、天数与心跳次数"""
    text = sb.execute_script("return document.body ? document.body.innerText : '';") or ""
    server_match = re.search(r'(\[FREE\]\s*[^\n]+)', text)
    time_match = re.search(r'(\d+d\s+\d+h\s+\d+m|\d+h\s+\d+m)', text)
    days_match = re.search(r'(\d+)\s+of\s+7\s+days\s+left', text, re.IGNORECASE)
    hb_match = re.search(r'(\d+)\s+heartbeats?\s+left', text, re.IGNORECASE)

    btn_info = sb.execute_script("""
        return (function() {
            var btn = Array.from(document.querySelectorAll('button, a')).find(function(b) {
                var r = b.getBoundingClientRect();
                if (r.width <= 0 || r.height <= 0) return false;
                return (b.innerText || '').toLowerCase().indexOf('send a heartbeat') !== -1;
            });
            if (!btn) return { exists: false, disabled: true, text: '' };
            var isDis = !!btn.disabled || btn.getAttribute('aria-disabled') === 'true' || btn.className.indexOf('disabled') !== -1;
            return { exists: true, disabled: isDis, text: (btn.innerText || '').trim().replace(/\\s+/g, ' ') };
        })();
    """) or {"exists": False, "disabled": True, "text": ""}

    return {
        "server_name": server_match.group(1).strip() if server_match else "Free Server",
        "time_remaining": time_match.group(1).strip() if time_match else "未知",
        "days_left": int(days_match.group(1)) if days_match else None,
        "heartbeats_left": int(hb_match.group(1)) if hb_match else None,
        "btn_exists": btn_info["exists"],
        "btn_disabled": btn_info["disabled"],
        "btn_text": btn_info["text"],
    }


def open_free_hosting_tab(sb) -> bool:
    """在 Dashboard 左侧导航栏点击进入 Free Hosting 面板"""
    if "/dashboard" not in sb.get_current_url():
        sb.open(DASHBOARD_URL)
        time.sleep(3)
        ensure_connected(sb)

    print("🔄 点击左侧导航栏「Free Hosting」...")
    clicked = sb.execute_script("""
        return (function() {
            var nodes = Array.from(document.querySelectorAll('a, button, li, div'));
            var target = nodes.find(function(el) {
                var r = el.getBoundingClientRect();
                if (r.width <= 0 || r.height <= 0 || r.width > 350) return false;
                var txt = (el.innerText || '').trim().replace(/\\s+/g, ' ');
                return txt === 'Free Hosting' || txt === 'Free Hosting FREE';
            });
            if (target) {
                target.click();
                return true;
            }
            return false;
        })();
    """)
    if not clicked:
        print("❌ 未找到「Free Hosting」导航入口")
        sb.save_screenshot("no_free_hosting_nav.png")
        return False

    for _ in range(15):
        time.sleep(1)
        ready = sb.execute_script("""
            return (document.body.innerText || '').indexOf('Free Discord Bot Hosting') !== -1
                || (document.body.innerText || '').toLowerCase().indexOf('send a heartbeat') !== -1;
        """)
        if ready:
            time.sleep(2)
            sb.save_screenshot("free_hosting.png")
            return True

    sb.save_screenshot("free_hosting_timeout.png")
    return False


def do_renew(sb, ip_info=None, email=None):
    if not open_free_hosting_tab(sb):
        send_tg("❌ 未能打开 Free Hosting 页面", ip_info=ip_info, email=email)
        return

    state = parse_free_hosting_state(sb)
    print(f"📊 当前状态: {json.dumps(state, ensure_ascii=False)}")

    server_name = state["server_name"]
    if not state["btn_exists"]:
        print("❌ 未找到「Send a heartbeat」按钮")
        send_tg("❌ 未找到续期按钮", server_name, state["time_remaining"], ip_info=ip_info, email=email)
        return

    if state["days_left"] is not None and state["days_left"] >= 7:
        print("✅ 剩余天数已满 7 天，无需续期")
        send_tg("✅ 无需续期（剩余天数已满 7 天）", server_name, state["time_remaining"], ip_info=ip_info, email=email)
        return

    if state["heartbeats_left"] == 0 or state["btn_disabled"]:
        print("ℹ️ 本周已无可用心跳次数或按钮处于冷却状态")
        send_tg("ℹ️ 当前无需/无法续期（本周无可用次数或冷却中）", server_name, state["time_remaining"], ip_info=ip_info, email=email)
        return

    max_runs = state["heartbeats_left"] if state["heartbeats_left"] is not None else 1
    if state["days_left"] is not None:
        max_runs = min(max_runs, max(1, 7 - state["days_left"]))

    success_count = 0
    for step in range(1, max_runs + 1):
        print(f"💓 开始第 {step}/{max_runs} 次心跳续期...")

        # 1. 处理 hCaptcha
        cap_status = solve_hcaptcha(sb, max_attempts=2)
        if cap_status == "challenge":
            msg = f"⚠️ hCaptcha 弹出选图验证，已成功 {success_count} 次（建议更换干净住宅 IP 或接入打码 API）"
            send_tg(msg, server_name, state["time_remaining"], ip_info=ip_info, email=email)
            return
        if cap_status != "passed":
            msg = f"❌ hCaptcha 勾选超时，已成功 {success_count} 次"
            send_tg(msg, server_name, state["time_remaining"], ip_info=ip_info, email=email)
            return

        # 2. 点击 Send a heartbeat 按钮
        before_time = state["time_remaining"]
        before_hb = state["heartbeats_left"]
        clicked = sb.execute_script("""
            return (function() {
                var btn = Array.from(document.querySelectorAll('button, a')).find(function(b) {
                    var r = b.getBoundingClientRect();
                    return r.width > 0 && r.height > 0 && (b.innerText || '').toLowerCase().indexOf('send a heartbeat') !== -1;
                });
                if (!btn) return false;
                btn.setAttribute('data-kerit-bot', 'heartbeat');
                return true;
            })();
        """)
        if not clicked:
            print("❌ 找不到 Send a heartbeat 按钮")
            break

        try:
            sb.click('[data-kerit-bot="heartbeat"]')
        except Exception:
            sb.execute_script("document.querySelector('[data-kerit-bot=\"heartbeat\"]')?.click();")
        print("🚀 已点击「Send a heartbeat」")

        time.sleep(5)
        sb.save_screenshot(f"after_heartbeat_{step}.png")

        new_state = parse_free_hosting_state(sb)
        print(f"📊 续期后状态: {json.dumps(new_state, ensure_ascii=False)}")

        changed = (
            new_state["time_remaining"] != before_time
            or (before_hb is not None and new_state["heartbeats_left"] != before_hb)
            or new_state["btn_disabled"]
        )
        if changed:
            success_count += 1
            print(f"✅ 第 {step} 次心跳续期生效！")
        else:
            print("⚠️ 点击后页面数值未变化，可能处于冷却期或被拦截，停止继续点击")
            state = new_state
            break

        state = new_state
        if state["btn_disabled"] or state["heartbeats_left"] == 0 or (state["days_left"] is not None and state["days_left"] >= 7):
            print("🎉 已达到当前可续期上限")
            break

        time.sleep(3)

    if success_count > 0:
        send_tg(
            f"✅ 续期成功（本次 +{success_count} 天）",
            server_name,
            state["time_remaining"],
            ip_info=ip_info,
            email=email
        )
    else:
        send_tg(
            "⚠️ 已提交续期但剩余时长未变化，请查看 after_heartbeat_1.png",
            server_name,
            state["time_remaining"],
            ip_info=ip_info,
            email=email
        )

# ============================================================
# 主流程
# ============================================================

def get_element_screen_coords(sb, selector: str):
    """获取元素中心点的屏幕绝对坐标，用于脱离驱动后 xdotool 点击"""
    rect = sb.execute_script("""
        var el = document.querySelector(arguments[0]);
        if (!el) return null;
        el.scrollIntoView({ block: 'center', inline: 'center' });
        var r = el.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) return null;
        return { cx: Math.round(r.x + r.width / 2), cy: Math.round(r.y + r.height / 2) };
    """, selector)
    if not rect:
        return None
    win_x, win_y, toolbar = get_window_offset(sb)
    return rect["cx"] + win_x, rect["cy"] + win_y + toolbar


def human_click_detached(sb, selector: str) -> bool:
    """先断开 WebDriver，再用 xdotool 模拟鼠标轨迹真实点击，避免 Turnstile 抓到驱动连接"""
    coords = get_element_screen_coords(sb, selector)
    if not coords:
        return False

    btn_x, btn_y = coords
    try:
        sb.disconnect()
        print("🔌 已主动断开 WebDriver，准备模拟人工点击...")
    except Exception as e:
        print(f"⚠️ 断开 WebDriver 异常（忽略）: {e}")

    time.sleep(0.6)
    try:
        subprocess.run(["xdotool", "mousemove", str(max(10, btn_x - 120)), str(max(10, btn_y - 60))], timeout=2)
        time.sleep(0.25)
        subprocess.run(["xdotool", "mousemove", str(max(10, btn_x - 35)), str(max(10, btn_y - 15))], timeout=2)
        time.sleep(0.2)
    except Exception:
        pass

    return xdotool_click(btn_x, btn_y)


def wait_turnstile_ready(sb, max_wait=12):
    """等待登录页隐藏 Turnstile 初始化完成或提前生成 Token"""
    start = time.time()
    while time.time() - start < max_wait:
        state = sb.execute_script("""
            return (function() {
                var inp = document.querySelector('input[name="cf-turnstile-response"]');
                var valLen = (inp && inp.value) ? inp.value.length : 0;
                return {
                    has_api: typeof window.turnstile !== 'undefined',
                    has_input: !!inp,
                    token_len: valLen
                };
            })();
        """) or {}

        if state.get("token_len", 0) > 20:
            print(f"✅ 登录页无感验证 Token 已就绪（长度: {state['token_len']}）")
            return
        if state.get("has_api") and state.get("has_input") and (time.time() - start >= 6):
            print("✅ 登录页验证组件已就绪")
            return
        time.sleep(1)

    print("ℹ️ 验证组件等待结束，准备提交登录")


def run_script():
    print("🔧 启动浏览器...")
    req_proxy, sb_proxy = get_local_proxy(max_retries=5)

    print(f"🔍 正在检查 IP 信息（使用代理: {bool(req_proxy)}）...")
    ip_info = check_ip(req_proxy)
    print(f"🌐 IP 信息：{ip_info}")

    with SB(uc=True, test=True, proxy=sb_proxy) as sb:
        print("🚀 浏览器就绪！")

        # ── IP 验证 ──────────────────────────────────────────
        print("🌐 验证出口IP...")
        try:
            sb.open("https://api.ipify.org/?format=json")
            ip_text = sb.get_text('body')
            ip_text = re.sub(r'(\d+\.\d+\.\d+\.)\d+', r'\1xx', ip_text)
            print(f"✅ 出口IP确认：{ip_text}")
        except Exception:
            print("⚠️ IP验证超时，跳过")

        # ── 登录流程（脱离驱动点击 + 静默等待验证） ──────────
        email_sel = '#login-email'
        pwd_sel   = '#login-form input[type="password"]'
        btn_sel   = '#login-btn'
        logged_in = False
        last_err  = "登录响应超时（按钮持续转圈）"

        for login_attempt in range(1, 3):
            print(f"🔑 打开登录页面（第 {login_attempt}/2 次尝试）...")
            sb.uc_open_with_reconnect(LOGIN_URL, reconnect_time=6)
            ensure_connected(sb)
            time.sleep(2)

            try:
                sb.wait_for_element_visible(email_sel, timeout=20)
                sb.wait_for_element_visible(pwd_sel, timeout=20)
            except Exception as e:
                last_err = f"登录表单加载失败: {e}"
                print(f"❌ {last_err}")
                sb.save_screenshot(f"kerit_no_login_form_{login_attempt}.png")
                continue

            safe_type(sb, email_sel, KERIT_EMAIL)
            print(f"✅ 已填入邮箱：{MASKED_EMAIL}")

            safe_type(sb, pwd_sel, KERIT_PASSWORD)
            print("✅ 已填入密码")

            wait_turnstile_ready(sb, max_wait=10)

            print("🚀 脱离驱动并真实点击 Sign in (#login-btn)...")
            if not human_click_detached(sb, btn_sel):
                print("⚠️ 坐标点击不可用，回退为普通点击")
                ensure_connected(sb)
                sb.click(btn_sel)

            # 分段静默等待：期间不连 WebDriver、不注入任何 JS，避免打断 Turnstile
            tfa_handled = False
            for wait_round, sleep_sec in enumerate([12, 10, 10], start=1):
                print(f"⏳ 静默等待登录与人机验证完成（第 {wait_round}/3 段，{sleep_sec}s）...")
                time.sleep(sleep_sec)
                ensure_connected(sb)

                status = sb.execute_script("""
                    return (function() {
                        var err = document.getElementById('login-error');
                        var tfa = document.getElementById('login-2fa');
                        var btn = document.getElementById('login-btn');
                        var tfaVisible = false;
                        if (tfa) {
                            var s = window.getComputedStyle(tfa);
                            tfaVisible = s.display !== 'none' && s.visibility !== 'hidden';
                        }
                        return {
                            url: location.href,
                            has_email_input: !!document.getElementById('login-email'),
                            error: err ? (err.innerText || '').trim() : '',
                            tfa_visible: tfaVisible,
                            btn_disabled: btn ? !!btn.disabled : false
                        };
                    })();
                """) or {}

                if wait_round == 1:
                    sb.save_screenshot(f"after_signin_{login_attempt}.png")

                # 1. 已跳转进入后台
                if "/dashboard" in status.get("url", "") or not status.get("has_email_input", True):
                    logged_in = True
                    break

                # 2. 触发 2FA 二次验证
                if status.get("tfa_visible") and not tfa_handled:
                    tfa_handled = True
                    print("📨 检测到 #login-2fa 二次验证界面...")
                    if not GMAIL_PASSWORD:
                        last_err = "登录触发 2FA，但 KERIT_ACCOUNT 未提供第 3 段 Gmail 应用密码"
                        print(f"❌ {last_err}")
                        send_tg(f"❌ {last_err}", ip_info=ip_info, email=MASKED_EMAIL)
                        return
                    try:
                        code = fetch_otp_from_gmail(wait_seconds=60)
                    except TimeoutError as e:
                        print(e)
                        send_tg("❌ Gmail OTP获取超时", ip_info=ip_info, email=MASKED_EMAIL)
                        return
                    safe_type(sb, '#login-2fa input', code)
                    sb.execute_script("document.querySelector('#login-form button[type=\"submit\"]')?.click();")
                    continue

                # 3. 出现明确报错，结束当前尝试
                if status.get("error"):
                    last_err = status["error"]
                    print(f"⚠️ 登录报错: {last_err}")
                    break

                # 4. 按钮仍在转圈则再次断开驱动，进入下一段静默等待
                if status.get("btn_disabled") and wait_round < 3:
                    try:
                        sb.disconnect()
                    except Exception:
                        pass
                else:
                    break

            if logged_in:
                break

            sb.save_screenshot(f"kerit_login_timeout_{login_attempt}.png")
            if login_attempt < 2:
                print(f"🔁 第 {login_attempt} 次未完成登录（{last_err}），3 秒后刷新重试...")
                time.sleep(3)

        cur_url = sb.get_current_url()
        if not logged_in:
            print(f"❌ 登录未成功，当前 URL：{cur_url}，原因：{last_err}")
            send_tg(f"❌ 登录失败：{last_err}", ip_info=ip_info, email=MASKED_EMAIL)
            return

        print(f"✅ 登录成功！当前 URL：{cur_url}")
        do_renew(sb, ip_info, MASKED_EMAIL)


if __name__ == "__main__":
    run_script()
