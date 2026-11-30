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
    parts = email_str.split("@")
    local = parts[0]
    domain = parts[1]

    if len(local) > 2:
        return local[0] + "*" * (len(local) - 2) + local[-1] + "@" + domain
    else:
        return local[0] + "*" * max(0, len(local) - 1) + ("" if len(local) == 1 else local[-1]) + "@" + domain


# ============================================================
# 配置（从环境变量读取）
# ============================================================

_parts = [p.strip() for p in os.environ["KERIT_ACCOUNT"].split(",")]
KERIT_EMAIL    = _parts[0]
KERIT_PASSWORD = _parts[1] if len(_parts) >= 2 else ""
GMAIL_PASSWORD = _parts[2].replace(" ", "") if len(_parts) >= 3 else ""

GOST_PROXY = (os.getenv("PROXY_NODE") or os.getenv("GOST_PROXY") or "").strip()
GOST_HOST  = "127.0.0.1"
GOST_PORT  = int(os.getenv("GOST_PORT", "8080"))

# 邮箱掩码
MASKED_EMAIL = mask_email(KERIT_EMAIL)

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
# GOST 本地代理检测与 IP 查询
# ============================================================

def get_gost_proxy(max_retries=5):
    """
    检查工作流启动的 GOST 本地 HTTP 代理端口是否就绪。
    返回 (requests_proxy, sb_proxy)：
      - requests_proxy: "http://127.0.0.1:8080"
      - sb_proxy: "127.0.0.1:8080"
    """
    if not GOST_PROXY:
        print("⚠️ 未配置 GOST_PROXY，使用直连模式")
        return None, None

    for attempt in range(1, max_retries + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            if s.connect_ex((GOST_HOST, GOST_PORT)) == 0:
                req_proxy = f"http://{GOST_HOST}:{GOST_PORT}"
                sb_proxy = f"{GOST_HOST}:{GOST_PORT}"
                print(f"✅ 检测到 GOST 本地代理已就绪：{req_proxy}")
                return req_proxy, sb_proxy
        print(f"⏳ 等待 GOST 代理端口 {GOST_HOST}:{GOST_PORT} 就绪 ({attempt}/{max_retries})...")
        time.sleep(2)

    print("⚠️ GOST 本地代理未响应，将回退为直连模式")
    return None, None


def mask_ip(ip: str) -> str:
    """脱敏 IP 地址"""
    return ip.rsplit(".", 1)[0] + ".***"


def check_ip(proxy: str = None) -> str:
    """检查落地 IP，明确指出是否使用了代理"""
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
        print("💡 请检查:")
        print("   1. KERIT_ACCOUNT 环境变量是否正确（邮箱,16位应用专用密码）")
        print("   2. Gmail 是否启用了 IMAP 访问")
        print("   3. 是否使用了应用专用密码而非 Google 账户登录密码")
        raise TimeoutError(f"Gmail 认证失败: {e}")

    spam_folder = None
    _, folder_list = mail.list()
    for f in folder_list:
        decoded = f.decode("utf-8", errors="ignore")
        if any(k in decoded for k in ["Spam", "Junk", "垃圾", "spam", "junk"]):
            match = re.search(r'"([^"]+)"\s*$', decoded)
            if not match:
                match = re.search(r'(\S+)\s*$', decoded)
            if match:
                spam_folder = match.group(1).strip('"')
                print("🗑️ 检查Gmail垃圾邮箱")
                break

    folders_to_check = ["INBOX"]
    if spam_folder:
        folders_to_check.append(spam_folder)
    else:
        print("⚠️ 未找到垃圾邮箱")

    seen_uids = {}
    for folder in folders_to_check:
        try:
            status, _ = mail.select(folder)
            if status != "OK":
                raise Exception(f"select失败: {status}")
            _, data = mail.uid("search", None, "ALL")
            seen_uids[folder] = set(data[0].split())
        except Exception as e:
            print(f"⚠️ 文件夹异常 {folder}: {e}")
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

                    otp = re.search(r'\b(\d{4})\b', body)
                    if otp:
                        code = otp.group(1)
                        print(f"✅ Gmail OTP: {code}")
                        mail.logout()
                        return code

            except Exception as e:
                print(f"⚠️ 检查{folder}出错: {e}")
                continue

    mail.logout()
    raise TimeoutError("❌ Gmail超时")


# ============================================================
# Turnstile 工具函数
# ============================================================

EXPAND_POPUP_JS = """
(function() {
    var turnstileInput = document.querySelector('input[name="cf-turnstile-response"]');
    if (!turnstileInput) return;
    var el = turnstileInput;
    for (var i = 0; i < 20; i++) {
        el = el.parentElement;
        if (!el) break;
        var style = window.getComputedStyle(el);
        if (style.overflow === 'hidden' || style.overflowX === 'hidden' || style.overflowY === 'hidden') {
            el.style.overflow = 'visible';
        }
        el.style.minWidth = 'max-content';
    }
    var iframes = document.querySelectorAll('iframe');
    iframes.forEach(function(iframe) {
        if (iframe.src && iframe.src.includes('challenges.cloudflare.com')) {
            iframe.style.width = '300px';
            iframe.style.height = '65px';
            iframe.style.minWidth = '300px';
            iframe.style.visibility = 'visible';
            iframe.style.opacity = '1';
        }
    });
})();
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
            subprocess.run(
                ["xdotool", "windowactivate", wids[-1]],
                timeout=2, stderr=subprocess.DEVNULL
            )
            time.sleep(0.2)
        subprocess.run(["xdotool", "mousemove", str(x), str(y)], timeout=2, check=True)
        time.sleep(0.15)
        subprocess.run(["xdotool", "click", "1"], timeout=2, check=True)
        print("📐 坐标点击成功")
        return True
    except Exception as e:
        print(f"⚠️ xdotool点击失败：{e}")
        return False

def turnstile_exists(sb) -> bool:
    """仅当页面存在真正可见的 Cloudflare Turnstile iframe 时返回 True"""
    try:
        return bool(sb.execute_script("""
            (function(){
                var iframes = document.querySelectorAll('iframe');
                for (var i = 0; i < iframes.length; i++) {
                    var src = iframes[i].src || '';
                    if (src.includes('cloudflare') || src.includes('turnstile')) {
                        var style = window.getComputedStyle(iframes[i]);
                        var rect = iframes[i].getBoundingClientRect();
                        if (style.display !== 'none' &&
                            style.visibility !== 'hidden' &&
                            parseFloat(style.opacity || '1') > 0 &&
                            rect.width > 50 && rect.height > 30) {
                            return true;
                        }
                    }
                }
                return false;
            })()
        """))
    except Exception:
        return False


def get_turnstile_coords(sb):
    """仅从可见的 Turnstile iframe 计算坐标，不再回退点击父容器"""
    try:
        return sb.execute_script("""
            (function(){
                var iframes = document.querySelectorAll('iframe');
                for (var i = 0; i < iframes.length; i++) {
                    var src = iframes[i].src || '';
                    if (src.includes('cloudflare') || src.includes('turnstile')) {
                        var style = window.getComputedStyle(iframes[i]);
                        var rect = iframes[i].getBoundingClientRect();
                        if (style.display !== 'none' &&
                            style.visibility !== 'hidden' &&
                            rect.width > 50 && rect.height > 30) {
                            return {
                                click_x: Math.round(rect.x + 30),
                                click_y: Math.round(rect.y + rect.height / 2)
                            };
                        }
                    }
                }
                return null;
            })()
        """)
    except Exception:
        return None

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
    try:
        info = sb.execute_script("""
            (function(){
                return {
                    screenX: window.screenX || 0,
                    screenY: window.screenY || 0,
                    outer: window.outerHeight,
                    inner: window.innerHeight
                };
            })()
        """)
        toolbar = info['outer'] - info['inner']
        if not (30 <= toolbar <= 200):
            toolbar = 87
        return info['screenX'], info['screenY'], toolbar
    except Exception:
        return 0, 0, 87


def check_token(sb) -> bool:
    try:
        return sb.execute_script("""
            (function(){
                var input = document.querySelector('input[name="cf-turnstile-response"]');
                return input && input.value && input.value.length > 20;
            })()
        """)
    except Exception:
        return False


def get_token_value(sb) -> str:
    try:
        token = sb.execute_script("""
            (function(){
                var input = document.querySelector('input[name="cf-turnstile-response"]');
                return (input && input.value) ? input.value : '';
            })()
        """)
        if token and len(token) > 20:
            return token
    except Exception:
        pass
    return ''


def turnstile_exists(sb) -> bool:
    try:
        return sb.execute_script(
            "(function(){ return document.querySelector('input[name=\"cf-turnstile-response\"]') !== null; })()"
        )
    except Exception:
        return False


def solve_turnstile(sb, max_attempts=3) -> bool:
    # 等待 Turnstile iframe 在代理网络下充分渲染
    time.sleep(3)

    for attempt in range(1, max_attempts + 1):
        for _ in range(2):
            sb.execute_script(EXPAND_POPUP_JS)
            sb.execute_script("""
                (function() {
                    var el = document.querySelector('input[name="cf-turnstile-response"]');
                    if (el && el.parentElement) {
                        el.parentElement.scrollIntoView({block: 'center', inline: 'center'});
                    }
                })();
            """)
            time.sleep(0.5)

        if check_token(sb):
            print("✅ Token已存在")
            return True

        coords = get_turnstile_coords(sb)
        if not coords:
            print(f"⚠️ 第{attempt}次未获取到Turnstile坐标，等待重试...")
            time.sleep(2)
            continue

        # 保存点击前截图，方便排查是否渲染完整
        if attempt == 1:
            sb.save_screenshot("turnstile_before.png")

        win_x, win_y, toolbar = get_window_offset(sb)
        # 重试时微调横向偏移，防止复选框位置偏差
        offset_x = (attempt - 1) * 6
        abs_x = coords['click_x'] + win_x + offset_x
        abs_y = coords['click_y'] + win_y + toolbar
        print(f"🖱️ 第{attempt}/{max_attempts}次点击Token: ({abs_x}, {abs_y})")
        xdotool_click(abs_x, abs_y)

        # 每次点击后等待最多 12 秒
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
    """从 expiry-display 元素读取剩余天数"""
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

    server_id = sb.execute_script(
        "(function(){ return typeof serverData !== 'undefined' ? serverData.id : null; })()"
    )
    if not server_id:
        print("❌ serverData.id缺失")
        sb.save_screenshot("no_server_id.png")
        send_tg("❌ serverData.id缺失，续期失败", ip_info=ip_info, email=email)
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
        remaining = extract_remaining_days(sb)
        send_tg("✅ 无需续期（已达上限 7/7）", server_id, remaining, ip_info=ip_info, email=email)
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
                btns = sb.find_elements("a, button")
                btn = next((b for b in btns if "Renew Server" in (b.text or "")), None)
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
            if turnstile_exists(sb):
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
            print("✅ 续期成功")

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

    req_proxy, sb_proxy = get_gost_proxy(max_retries=5)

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

        # ── 打开登录页 ───────────────────────────────────────
        print("🔑 打开登录页面...")
        sb.uc_open_with_reconnect(LOGIN_URL, reconnect_time=4)
        time.sleep(3)

        # 仅当出现可见 Turnstile 时才处理
        print("🛡️ 检查可见 Cloudflare Turnstile...")
        if turnstile_exists(sb):
            print("🛡️ 检测到可见 Turnstile，尝试通过...")
            if not solve_turnstile(sb):
                sb.save_screenshot("kerit_cf_fail.png")
                send_tg("❌ 登录页Turnstile验证失败", ip_info=ip_info, email=MASKED_EMAIL)
                return
            time.sleep(2)
        else:
            print("✅ 无可见 Turnstile，继续登录")

        # ── 填写邮箱与密码 ───────────────────────────────────
        email_sel = 'input[type="email"], input[name="email"], #email-input, input[placeholder*="@"]'
        pwd_sel   = 'input[type="password"], input[name="password"], #password-input'

        print("📭 等待登录表单...")
        try:
            sb.wait_for_element_visible(email_sel, timeout=20)
            sb.wait_for_element_visible(pwd_sel, timeout=20)
        except Exception:
            print("❌ 登录表单加载失败")
            sb.save_screenshot("kerit_no_login_form.png")
            send_tg("❌ 登录表单加载失败", ip_info=ip_info, email=MASKED_EMAIL)
            return

        sb.type(email_sel, KERIT_EMAIL)
        print(f"✅ 已填入邮箱：{MASKED_EMAIL}")

        if not KERIT_PASSWORD:
            print("❌ KERIT_ACCOUNT 未提供登录密码（格式应为: 邮箱,Kerit密码[,Gmail应用密码]）")
            send_tg("❌ 未配置 Kerit 登录密码", ip_info=ip_info, email=MASKED_EMAIL)
            return

        sb.type(pwd_sel, KERIT_PASSWORD)
        print("✅ 已填入密码")

        # ── 点击 Sign in ─────────────────────────────────────
        print("🚀 点击 Sign in...")
        login_clicked = False
        for sel in [
            '//button[normalize-space(.)="Sign in"]',
            '//button[contains(., "Sign in")]',
            'button[type="submit"]',
        ]:
            try:
                if sb.is_element_visible(sel):
                    sb.click(sel)
                    login_clicked = True
                    break
            except Exception:
                continue

        if not login_clicked:
            print("❌ Sign in 按钮缺失")
            sb.save_screenshot("kerit_no_signin_btn.png")
            send_tg("❌ Sign in 按钮缺失", ip_info=ip_info, email=MASKED_EMAIL)
            return

        # ── 等待登录结果（兼容直登或二次 OTP 验证） ──────────
        print("⏳ 等待登录响应...")
        time.sleep(4)
        sb.save_screenshot("after_signin.png")

        # 如果点击 Sign in 后才弹出可见 Turnstile
        if turnstile_exists(sb):
            print("🛡️ 提交后检测到可见 Turnstile...")
            if not solve_turnstile(sb):
                sb.save_screenshot("kerit_cf_after_signin_fail.png")
                send_tg("❌ 提交后Turnstile验证失败", ip_info=ip_info, email=MASKED_EMAIL)
                return
            time.sleep(2)

        # 检查是否需要邮箱 OTP 二次验证
        otp_visible = False
        for otp_sel in ['.otp-input', 'input[autocomplete="one-time-code"]', 'input[name*="otp"]', 'input[name*="code"]']:
            try:
                if sb.is_element_visible(otp_sel):
                    otp_visible = True
                    break
            except Exception:
                continue

        if otp_visible:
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

            otp_inputs = sb.find_elements('.otp-input')
            if len(otp_inputs) >= 4:
                for i, char in enumerate(code[:len(otp_inputs)]):
                    sb.execute_script(f"""
                        (function() {{
                            var inputs = document.querySelectorAll('.otp-input');
                            var inp = inputs[{i}];
                            if (!inp) return;
                            var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                            setter.call(inp, '{char}');
                            inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
                            inp.dispatchEvent(new Event('change', {{ bubbles: true }}));
                        }})();
                    """)
                    time.sleep(0.1)
            else:
                sb.type('input[autocomplete="one-time-code"], input[name*="otp"], input[name*="code"]', code)

            for sel in ['//button[contains(., "Verify")]', '//button[contains(., "Continue")]', 'button[type="submit"]']:
                try:
                    if sb.is_element_visible(sel):
                        sb.click(sel)
                        break
                except Exception:
                    continue
            time.sleep(4)

        # 确认是否已离开登录表单
        logged_in = False
        for _ in range(30):
            try:
                cur_url = sb.get_current_url()
                still_has_pwd = sb.is_element_visible(pwd_sel)
                if not still_has_pwd:
                    print(f"✅ 登录成功！当前页面：{cur_url}")
                    logged_in = True
                    break
            except Exception:
                pass
            time.sleep(0.5)

        if not logged_in:
            print(f"❌ 登录未成功，当前 URL：{sb.get_current_url()}")
            sb.save_screenshot("kerit_login_timeout.png")
            send_tg("❌ 登录失败（请检查密码或查看截图）", ip_info=ip_info, email=MASKED_EMAIL)
            return

        do_renew(sb, ip_info, MASKED_EMAIL)


if __name__ == "__main__":
    run_script()
