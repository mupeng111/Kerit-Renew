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


def safe_fill(sb, el, text: str):
    """优先真实键入，若前端受控输入框未同步值则用原生 setter 兜底"""
    try:
        el.click()
        el.clear()
        el.send_keys(text)
    except Exception:
        pass
    try:
        cur_val = sb.execute_script("return arguments[0].value || '';", el)
        if cur_val != text:
            sb.execute_script("""
                var inp = arguments[0];
                var val = arguments[1];
                var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                setter.call(inp, val);
                inp.dispatchEvent(new Event('input', { bubbles: true }));
                inp.dispatchEvent(new Event('change', { bubbles: true }));
            """, el, text)
    except Exception:
        pass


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

MASKED_EMAIL   = mask_email(KERIT_EMAIL)
LOGIN_URL      = "https://billing.kerit.cloud/"
FREE_PANEL_URL = "https://billing.kerit.cloud/free_panel"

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


def send_tg(result, server_id=None, remaining=None, ip_info=None, email=None):
    lines = [
        "🎮 Kerit 服务器续期通知",
        f"🕐 运行时间: {now_str()}",
    ]
    if email:
        tg_user_id = TG_CHAT_ID if TG_CHAT_ID else "0000"
        tg_user_link = f'<a href="tg://user?id={tg_user_id}">{email}</a>'
        lines.append(f"📮 邮箱: {tg_user_link}")

    lines.append(f"📊 续期结果: {result}")
    if server_id is not None:
        lines.append(f"🖥 服务器ID: {server_id}")
    if remaining is not None:
        lines.append(f"⏱️ 剩余天数: {remaining}天")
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
# 毫秒级 DOM 定位器（兼容 Shadow DOM 与 iframe）
# ============================================================

LOCATE_LOGIN_JS = """
(function() {
    function collect(root, out) {
        if (!root) return;
        var nodes = root.querySelectorAll('input, button, [role="button"]');
        for (var i = 0; i < nodes.length; i++) out.push(nodes[i]);
        var all = root.querySelectorAll('*');
        for (var j = 0; j < all.length; j++) {
            if (all[j].shadowRoot) collect(all[j].shadowRoot, out);
        }
    }

    function isVisible(el) {
        if (!el) return false;
        var r = el.getBoundingClientRect();
        if (r.width <= 0 || r.height <= 0) return false;
        var cur = el;
        while (cur && cur.nodeType === 1) {
            var s = window.getComputedStyle(cur);
            if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity || '1') === 0) {
                return false;
            }
            cur = cur.parentElement;
        }
        return true;
    }

    var allEls = [];
    collect(document, allEls);

    var visibleInputs = [];
    var visibleButtons = [];
    for (var i = 0; i < allEls.length; i++) {
        var el = allEls[i];
        var tag = el.tagName.toLowerCase();
        if (tag === 'input') {
            var t = (el.getAttribute('type') || 'text').toLowerCase();
            if (['hidden', 'checkbox', 'radio', 'submit', 'button', 'file'].indexOf(t) !== -1) continue;
            if ((el.getAttribute('name') || '').indexOf('turnstile') !== -1) continue;
            if (isVisible(el)) visibleInputs.push(el);
        } else {
            if (isVisible(el)) visibleButtons.push(el);
        }
    }

    var emailEl = null;
    var pwdEl = null;
    for (var k = 0; k < visibleInputs.length; k++) {
        var inp = visibleInputs[k];
        var t = (inp.getAttribute('type') || 'text').toLowerCase();
        var meta = (
            (inp.getAttribute('name') || '') + ' ' +
            (inp.getAttribute('id') || '') + ' ' +
            (inp.getAttribute('placeholder') || '') + ' ' +
            (inp.getAttribute('aria-label') || '') + ' ' +
            (inp.getAttribute('autocomplete') || '')
        ).toLowerCase();

        if (!pwdEl && (t === 'password' || meta.indexOf('pass') !== -1)) {
            pwdEl = inp;
        } else if (!emailEl && (t === 'email' || meta.indexOf('email') !== -1 || meta.indexOf('@') !== -1 || meta.indexOf('user') !== -1)) {
            emailEl = inp;
        }
    }

    if (!emailEl && visibleInputs.length >= 1) {
        emailEl = visibleInputs.find(function(x) { return x !== pwdEl; }) || null;
    }
    if (!pwdEl && visibleInputs.length >= 2) {
        pwdEl = visibleInputs.find(function(x) { return x !== emailEl; }) || null;
    }

    var signinBtn = null;
    for (var b = 0; b < visibleButtons.length; b++) {
        var btn = visibleButtons[b];
        var txt = (btn.innerText || btn.textContent || '').trim().toLowerCase();
        if (txt === 'sign in' || txt.indexOf('sign in') !== -1 || txt === 'log in' || txt === 'login') {
            signinBtn = btn;
            break;
        }
    }
    if (!signinBtn) {
        signinBtn = visibleButtons.find(function(btn) {
            return (btn.getAttribute('type') || '').toLowerCase() === 'submit';
        }) || null;
    }

    return { email: emailEl, password: pwdEl, signin: signinBtn };
})()
"""


def locate_login_form(sb):
    """在主文档和所有 iframe 中快速查找可见登录表单"""
    try:
        sb.driver.switch_to.default_content()
        res = sb.execute_script(LOCATE_LOGIN_JS) or {}
        if res.get("email") and res.get("password"):
            return res

        iframes = sb.driver.find_elements("tag name", "iframe")
        for idx, frame in enumerate(iframes):
            try:
                sb.driver.switch_to.default_content()
                sb.driver.switch_to.frame(frame)
                res = sb.execute_script(LOCATE_LOGIN_JS) or {}
                if res.get("email") and res.get("password"):
                    print(f"✅ 在第 {idx + 1} 个 iframe 中定位到登录表单")
                    return res
            except Exception:
                continue
        sb.driver.switch_to.default_content()
    except Exception as e:
        print(f"⚠️ 定位登录表单异常：{e}")
    return {}


def locate_otp_form(sb):
    """快速检测是否存在二次验证码输入框"""
    try:
        return sb.execute_script("""
            (function() {
                var inputs = Array.from(document.querySelectorAll('input')).filter(function(el) {
                    var r = el.getBoundingClientRect();
                    if (r.width <= 0 || r.height <= 0) return false;
                    var s = window.getComputedStyle(el);
                    if (s.display === 'none' || s.visibility === 'hidden') return false;
                    var meta = ((el.className || '') + ' ' + (el.name || '') + ' ' + (el.autocomplete || '') + ' ' + (el.placeholder || '')).toLowerCase();
                    return meta.indexOf('otp') !== -1 || meta.indexOf('one-time-code') !== -1 || meta.indexOf('code') !== -1;
                });
                var btn = Array.from(document.querySelectorAll('button')).find(function(b) {
                    var t = (b.innerText || '').toLowerCase();
                    return t.indexOf('verify') !== -1 || t.indexOf('continue') !== -1 || b.type === 'submit';
                }) || null;
                return { inputs: inputs, button: btn };
            })()
        """) or {}
    except Exception:
        return {}


def dump_page_debug(sb):
    """失败时输出页面基础 DOM 诊断信息"""
    try:
        sb.driver.switch_to.default_content()
        info = sb.execute_script("""
            (function(){
                var inputs = Array.from(document.querySelectorAll('input')).map(function(el){
                    var r = el.getBoundingClientRect();
                    return {
                        type: el.type, name: el.name, id: el.id,
                        placeholder: el.placeholder,
                        w: Math.round(r.width), h: Math.round(r.height)
                    };
                });
                var iframes = Array.from(document.querySelectorAll('iframe')).map(function(f){
                    return f.src || '(no-src)';
                });
                return {
                    url: location.href,
                    title: document.title,
                    input_count: inputs.length,
                    inputs: inputs.slice(0, 10),
                    iframe_count: iframes.length,
                    iframes: iframes.slice(0, 10)
                };
            })()
        """)
        print(f"🔎 页面诊断: {json.dumps(info, ensure_ascii=False)}")
    except Exception as e:
        print(f"⚠️ 页面诊断获取失败: {e}")


# ============================================================
# Turnstile 工具函数
# ============================================================

TURNSTILE_LOCATOR_JS = """
(function() {
    function isTrulyVisible(el) {
        if (!el) return false;
        var rect = el.getBoundingClientRect();
        if (rect.width <= 50 || rect.height <= 30) return false;
        var cur = el;
        while (cur && cur.nodeType === 1) {
            var s = window.getComputedStyle(cur);
            if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity || '1') === 0) {
                return false;
            }
            cur = cur.parentElement;
        }
        return true;
    }

    var iframes = document.querySelectorAll('iframe');
    for (var i = 0; i < iframes.length; i++) {
        var src = iframes[i].src || '';
        if (src.indexOf('cloudflare') !== -1 || src.indexOf('turnstile') !== -1) {
            if (isTrulyVisible(iframes[i])) {
                var rect = iframes[i].getBoundingClientRect();
                return {
                    click_x: Math.round(rect.x + 30),
                    click_y: Math.round(rect.y + rect.height / 2)
                };
            }
        }
    }
    return null;
})()
"""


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
        print("📐 坐标点击成功")
        return True
    except Exception as e:
        print(f"⚠️ xdotool点击失败：{e}")
        return False


def get_turnstile_coords(sb):
    try:
        return sb.execute_script(TURNSTILE_LOCATOR_JS)
    except Exception:
        return None


def turnstile_exists(sb) -> bool:
    return get_turnstile_coords(sb) is not None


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
                "(function(){ return { outer: window.outerHeight, inner: window.innerHeight }; })()"
            )
            toolbar = info['outer'] - info['inner']
            if not (30 <= toolbar <= 200):
                toolbar = 87
            return win_x, win_y, toolbar
    except Exception:
        pass
    return 0, 0, 87


def get_token_value(sb) -> str:
    try:
        token = sb.execute_script("""
            (function(){
                var inputs = document.querySelectorAll('input[name="cf-turnstile-response"]');
                for (var i = 0; i < inputs.length; i++) {
                    if (inputs[i].value && inputs[i].value.length > 20) {
                        return inputs[i].value;
                    }
                }
                return '';
            })()
        """)
        return token or ''
    except Exception:
        return ''


def check_token(sb) -> bool:
    return len(get_token_value(sb)) > 20


def solve_turnstile(sb, max_attempts=3) -> bool:
    time.sleep(2)
    for attempt in range(1, max_attempts + 1):
        if check_token(sb):
            print("✅ Token已存在")
            return True

        coords = get_turnstile_coords(sb)
        if not coords:
            print(f"⚠️ 第{attempt}次未找到可见Turnstile框，等待重试...")
            time.sleep(2)
            continue

        win_x, win_y, toolbar = get_window_offset(sb)
        abs_x = coords['click_x'] + win_x + (attempt - 1) * 6
        abs_y = coords['click_y'] + win_y + toolbar
        print(f"🖱️ 第{attempt}/{max_attempts}次点击Turnstile: ({abs_x}, {abs_y})")
        xdotool_click(abs_x, abs_y)

        for _ in range(24):
            time.sleep(0.5)
            if check_token(sb):
                print("✅ Cloudflare Token通过")
                return True

        print(f"⚠️ 第{attempt}次点击后未通过，准备重试...")
        time.sleep(2)

    print("❌ Cloudflare Token超时")
    sb.save_screenshot("turnstile_fail.png")
    return False


def extract_remaining_days(sb) -> int:
    try:
        return sb.execute_script("""
            (function(){
                var el = document.getElementById('expiry-display');
                return el ? parseInt(el.innerText || "0") : 0;
            })()
        """) or 0
    except Exception:
        return 0


# ============================================================
# 续期流程
# ============================================================

def do_renew(sb, ip_info=None, email=None):
    print("🔄 跳转续期页...")
    sb.open(FREE_PANEL_URL)
    time.sleep(4)
    sb.save_screenshot("free_panel.png")
    print(f"📍 续期页 URL: {sb.get_current_url()}")

    server_id = sb.execute_script(
        "(function(){ return typeof serverData !== 'undefined' ? serverData.id : null; })()"
    )
    if not server_id:
        print("❌ serverData.id缺失（后台页面结构可能已改版）")
        try:
            title = sb.get_title()
            body_preview = sb.get_text("body")[:300].replace("\n", " | ")
            print(f"📄 页面标题: {title}")
            print(f"📄 页面内容摘要: {body_preview}")
        except Exception:
            pass
        sb.save_screenshot("no_server_id.png")
        send_tg("❌ serverData.id缺失，请查看 free_panel.png 截图", ip_info=ip_info, email=email)
        return

    print(f"🆔 服务器ID: {server_id}")

    initial_count = sb.execute_script("""
        (function(){
            var el = document.getElementById('renewal-count');
            return el ? parseInt(el.innerText || "0") : 0;
        })()
    """)
    initial_remaining = extract_remaining_days(sb)
    need = 7 - initial_count
    print(f"📊 当前进度: {initial_count}/7，剩余天数: {initial_remaining}天，本次需续期: {need}次")

    if initial_remaining >= 7:
        print("✅ 剩余天数已满7天，无需续期")
        sb.save_screenshot("renew_skip.png")
        send_tg("✅ 无需续期（剩余天数已满）", server_id, initial_remaining, ip_info=ip_info, email=email)
        return

    if need <= 0:
        print("🎉 已达上限7/7，无需续期")
        sb.save_screenshot("renew_full.png")
        send_tg("✅ 无需续期（已达上限 7/7）", server_id, initial_remaining, ip_info=ip_info, email=email)
        return

    for attempt in range(need):
        count = sb.execute_script("""
            (function(){
                var el = document.getElementById('renewal-count');
                return el ? parseInt(el.innerText || "0") : 0;
            })()
        """)
        print(f"📊 续期进度: {count}/7")

        if count >= 7:
            print("🎉 已达上限7/7，提前结束")
            sb.save_screenshot("renew_full.png")
            remaining = extract_remaining_days(sb)
            send_tg("✅ 续期完成", server_id, remaining, ip_info=ip_info, email=email)
            return

        print(f"🔁 第{attempt + 1}/{need}次续期...")
        renew_clicked = False
        for _ in range(10):
            try:
                btn = sb.execute_script("""
                    return Array.from(document.querySelectorAll('a, button')).find(function(b) {
                        var r = b.getBoundingClientRect();
                        return r.width > 0 && r.height > 0 && (b.innerText || '').indexOf('Renew Server') !== -1;
                    }) || null;
                """)
                if btn:
                    btn.click()
                    renew_clicked = True
                    print("✅ 已点击「Renew Server」")
                    break
            except Exception:
                pass
            time.sleep(1)

        if not renew_clicked:
            print("❌ 续期按钮缺失")
            sb.save_screenshot("no_renew_btn.png")
            send_tg(f"❌ 续期按钮缺失，第{attempt + 1}次失败", server_id, ip_info=ip_info, email=email)
            return

        time.sleep(2)
        print("⏳ 等待Turnstile...")
        for _ in range(20):
            if turnstile_exists(sb) or check_token(sb):
                print("🛡️ 检测到Turnstile")
                break
            time.sleep(1)
        else:
            print("❌ Turnstile未出现")
            sb.save_screenshot(f"no_turnstile_{attempt}.png")
            send_tg(f"❌ Turnstile未出现，第{attempt + 1}次失败", server_id, ip_info=ip_info, email=email)
            return

        if not solve_turnstile(sb):
            sb.save_screenshot(f"turnstile_fail_{attempt}.png")
            send_tg(f"❌ Turnstile验证失败，第{attempt + 1}次", server_id, ip_info=ip_info, email=email)
            return

        token = get_token_value(sb)
        if not token:
            print("❌ Token获取失败")
            send_tg(f"❌ Token获取失败，第{attempt + 1}次", server_id, ip_info=ip_info, email=email)
            return

        print("🎯 提交续期...")
        result = sb.execute_script(f"""
            (async function() {{
                const res = await fetch('/api/renew', {{
                    method: 'POST',
                    headers: {{ 'Content-Type': 'application/json' }},
                    credentials: 'include',
                    body: JSON.stringify({{ id: '{server_id}', captcha: '{token}' }})
                }});
                const data = await res.json();
                return JSON.stringify(data);
            }})()
        """)
        try:
            res_obj = json.loads(result)
            if res_obj.get('success') or res_obj == {}:
                print("✅ 续期成功")
            else:
                print(f"❌ 续期失败: {result}")
        except Exception:
            print(f"ℹ️ 续期响应: {result}")

        try:
            sb.execute_script("document.querySelector('[data-bs-dismiss=\"modal\"]')?.click();")
        except Exception:
            pass

        time.sleep(3)
        sb.execute_script("window.location.reload();")
        time.sleep(3)

    sb.save_screenshot("renew_done.png")
    final_count = sb.execute_script("""
        (function(){
            var el = document.getElementById('renewal-count');
            return el ? parseInt(el.innerText || "0") : 0;
        })()
    """)
    final_remaining = extract_remaining_days(sb)
    print(f"📊 最终进度: {final_count}/7")
    if final_count >= 7:
        print("🎉 已达上限7/7")
        send_tg("✅ 续期完成", server_id, final_remaining, ip_info=ip_info, email=email)
    else:
        print(f"⚠️ 续期未达上限，当前{final_count}/7")
        send_tg(f"⚠️ 续期未达上限（{final_count}/7）", server_id, final_remaining, ip_info=ip_info, email=email)


# ============================================================
# 主流程
# ============================================================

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

        # ── 打开登录页并定位表单 ─────────────────────────────
        print("🔑 打开登录页面...")
        sb.uc_open_with_reconnect(LOGIN_URL, reconnect_time=4)
        time.sleep(3)

        form = {}
        for _ in range(15):
            form = locate_login_form(sb)
            if form.get("email") and form.get("password"):
                break
            time.sleep(1)

        if not (form.get("email") and form.get("password")):
            print("🛡️ 未直接看到登录表单，检查是否存在前置 Turnstile...")
            if turnstile_exists(sb):
                if not solve_turnstile(sb):
                    sb.save_screenshot("kerit_cf_fail.png")
                    send_tg("❌ 登录页Turnstile验证失败", ip_info=ip_info, email=MASKED_EMAIL)
                    return
                time.sleep(2)
                form = locate_login_form(sb)

        if not (form.get("email") and form.get("password")):
            print("❌ 登录表单加载失败")
            dump_page_debug(sb)
            sb.save_screenshot("kerit_no_login_form.png")
            send_tg("❌ 登录表单加载失败", ip_info=ip_info, email=MASKED_EMAIL)
            return

        # ── 填写邮箱与密码 ───────────────────────────────────
        safe_fill(sb, form["email"], KERIT_EMAIL)
        print(f"✅ 已填入邮箱：{MASKED_EMAIL}")

        safe_fill(sb, form["password"], KERIT_PASSWORD)
        print("✅ 已填入密码")
        time.sleep(1)

        # ── 点击 Sign in ─────────────────────────────────────
        if not form.get("signin"):
            print("❌ Sign in 按钮缺失")
            dump_page_debug(sb)
            sb.save_screenshot("kerit_no_signin_btn.png")
            send_tg("❌ Sign in 按钮缺失", ip_info=ip_info, email=MASKED_EMAIL)
            return

        print("🚀 点击 Sign in...")
        try:
            form["signin"].click()
        except Exception:
            sb.execute_script("arguments[0].click();", form["signin"])

        print("⏳ 等待登录响应...")
        time.sleep(5)
        sb.driver.switch_to.default_content()
        sb.save_screenshot("after_signin.png")

        # 若提交后弹出可见 Turnstile
        if turnstile_exists(sb):
            print("🛡️ 提交后检测到可见 Turnstile，尝试通过...")
            if not solve_turnstile(sb):
                sb.save_screenshot("kerit_cf_after_signin_fail.png")
                send_tg("❌ 提交后Turnstile验证失败", ip_info=ip_info, email=MASKED_EMAIL)
                return
            time.sleep(2)

        # 若提交后要求输入邮箱 OTP 验证码
        otp_form = locate_otp_form(sb)
        otp_inputs = otp_form.get("inputs") or []
        if otp_inputs:
            print("📨 检测到二次验证码界面...")
            if not GMAIL_PASSWORD:
                print("❌ 需要邮箱验证码，但 KERIT_ACCOUNT 未提供第 3 段 Gmail 应用密码")
                sb.save_screenshot("kerit_need_otp.png")
                send_tg("❌ 需要邮箱验证码，请补充 Gmail 应用密码", ip_info=ip_info, email=MASKED_EMAIL)
                return

            try:
                code = fetch_otp_from_gmail(wait_seconds=60)
            except TimeoutError as e:
                print(e)
                sb.save_screenshot("kerit_otp_timeout.png")
                send_tg("❌ Gmail OTP获取超时", ip_info=ip_info, email=MASKED_EMAIL)
                return

            if len(otp_inputs) >= 4:
                for i, char in enumerate(code[:len(otp_inputs)]):
                    safe_fill(sb, otp_inputs[i], char)
                    time.sleep(0.1)
            else:
                safe_fill(sb, otp_inputs[0], code)

            if otp_form.get("button"):
                otp_form["button"].click()
            time.sleep(5)

        # 确认是否已离开登录表单
        logged_in = False
        for _ in range(20):
            check = locate_login_form(sb)
            if not check.get("password"):
                logged_in = True
                break
            time.sleep(0.5)

        sb.driver.switch_to.default_content()
        cur_url = sb.get_current_url()
        if not logged_in:
            print(f"❌ 登录未成功，当前 URL：{cur_url}")
            try:
                err_text = sb.get_text("body")[:300].replace("\n", " | ")
                print(f"📄 页面提示摘要：{err_text}")
            except Exception:
                pass
            sb.save_screenshot("kerit_login_timeout.png")
            send_tg("❌ 登录失败，请查看 after_signin.png", ip_info=ip_info, email=MASKED_EMAIL)
            return

        print(f"✅ 登录成功！当前 URL：{cur_url}")
        sb.save_screenshot("dashboard.png")
        do_renew(sb, ip_info, MASKED_EMAIL)


if __name__ == "__main__":
    run_script()
