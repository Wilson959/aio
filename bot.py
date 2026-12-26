#!/usr/bin/env python3
"""
Multi-engine Telegram control bot for VT-PR, Fuckdl and PlayVine.

- cbgram (MTPROTO, Rust core via cbcrypto) bot token client
- per-engine cookie upload (Netscape, normalized + parser-verified)
- auth pre-flight per service, so a missing cookie is reported before queueing
- engine-aware /dl passthrough to each repo's own CLI, sources untouched
- crashed runs retry once on the next engine; Amazon manifest errors retry with --ism
- /retry and /clearcache for stale cookie and cache situations
- live download speed / ETA from aria2c + N_m3u8DL-RE + mkvmerge + tqdm output
  and from each engine's temp byte growth, plus real upload speed / ETA
- bot commands auto-registered on startup
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import json
import os
import re
import shlex
import shutil
import signal
import sys
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from http.cookiejar import MozillaCookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

from cbgram import Client, filters

try:
    from cbgram import idle as _idle
except ImportError:  # pragma: no cover
    _idle = None

try:
    from cbgram.types import BotCommand
except ImportError:  # pragma: no cover
    BotCommand = None

from cbgram.types import InlineKeyboardButton, InlineKeyboardMarkup

# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #

WARNINGS: list[str] = []


def _warn(msg: str) -> None:
    WARNINGS.append(msg)
    print(f"warning: {msg}", file=sys.stderr, flush=True)


def _load_dotenv() -> None:
    """Optional .env next to bot.py or on the persistent disk; real env wins."""
    for path in (Path(__file__).resolve().parent / ".env", Path("/data/.env")):
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip("'\""))


_load_dotenv()


def _env(name: str, default: str | None = None) -> str:
    return (os.environ.get(name) or default or "").strip()


def _pick(*names: str) -> str:
    for name in names:
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    return ""


API_ID_RAW = _pick("API_ID", "TELEGRAM_API_ID")
API_HASH = _pick("API_HASH", "TELEGRAM_API_HASH")
BOT_TOKEN = _pick("BOT_TOKEN", "TELEGRAM_BOT_TOKEN", "TG_BOT_TOKEN")

_MISSING = [
    label
    for label, value in (("API_ID", API_ID_RAW), ("API_HASH", API_HASH), ("BOT_TOKEN", BOT_TOKEN))
    if not value
]
if _MISSING:
    sys.exit(
        "missing required env var(s): "
        + ", ".join(_MISSING)
        + "\n"
        "  API_ID / API_HASH -> https://my.telegram.org/apps (API development tools)\n"
        "  BOT_TOKEN         -> @BotFather -> /newbot or /token\n"
        "  set them on the host: Render dashboard -> Environment, or /data/.env"
    )

try:
    API_ID = int(API_ID_RAW)
except ValueError:
    sys.exit(f"API_ID must be numeric, got {API_ID_RAW!r}")

APP_HOME = Path(__file__).resolve().parent


def _data_dir() -> Path:
    preferred = Path(_env("DATA_DIR", "/data"))
    for candidate in (preferred, Path("/tmp/vtdata")):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".probe"
            probe.write_text("x")
            probe.unlink()
            if candidate != preferred:
                _warn(f"{preferred} is not writable, using {candidate}")
            return candidate
        except OSError:
            continue
    sys.exit("no writable data directory")


DATA_DIR = _data_dir()
SESSION_DIR = DATA_DIR / "sessions"
INBOX_DIR = DATA_DIR / "inbox"
USER_ENGINE_FILE = DATA_DIR / "default_engine.txt"

ALLOWED = {int(x) for x in re.split(r"[,\s]+", _env("ALLOWED_USERS")) if x.isdigit()}

UPLOAD_LIMIT = 1900 * 1024 * 1024
EDIT_EVERY = 2.5
SPEED_WINDOW = 15.0
TAIL_LINES = 9
MAX_CHAT = 3800

app = Client(
    "vtpr",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    workdir=str(SESSION_DIR),
)

# --------------------------------------------------------------------------- #
# engines
# --------------------------------------------------------------------------- #

ENGINE_ORDER = ["vt", "fk", "pv"]


@dataclass(frozen=True)
class Engine:
    key: str
    label: str
    home: Path
    pkg: str
    entry: Path
    python: Path
    cookie_root: Path
    downloads: Path
    temp: Path
    cache: Path
    logs: Path
    config: Path
    key_db: Path
    svc_config: Path
    lower_dirs: bool
    binaries: Path
    data_root: Path

    @property
    def argv0(self) -> list[str]:
        return [str(self.python), str(self.entry), "dl"]

    @property
    def installed(self) -> bool:
        return self.entry.is_file() and self.python.is_file()

    def data_dirs(self) -> list[Path]:
        return [
            self.data_root / "Downloads",
            self.data_root / "Temp",
            self.data_root / "Cookies",
            self.data_root / "Cache",
            self.data_root / "Logs",
        ]

    def links(self) -> list[tuple[Path, Path, bool]]:
        d = self.data_root
        return [
            (self.downloads, d / "Downloads", True),
            (self.temp, d / "Temp", True),
            (self.cookie_root, d / "Cookies", True),
            (self.cache, d / "Cache", True),
            (self.logs, d / "Logs", True),
            (self.key_db, d / "key_store.db", False),
            (self.config, d / "config.yml", False),
        ]


def _engine(
    key: str,
    label: str,
    home: str,
    pkg: str,
    entry: str,
    py_env: str,
    default_py: str,
    cookie_rel: str,
    downloads_rel: str,
    temp_rel: str,
    cache_rel: str,
    logs_rel: str,
    config_rel: str,
    key_db_rel: str,
    svc_rel: str,
    lower_dirs: bool,
) -> Engine:
    root = Path(_env(f"{key.upper()}_HOME", home))
    data_root = DATA_DIR / key
    return Engine(
        key=key,
        label=label,
        home=root,
        pkg=pkg,
        entry=root / entry,
        python=Path(_env(py_env, str(root / default_py))),
        cookie_root=root / cookie_rel,
        downloads=root / downloads_rel,
        temp=root / temp_rel,
        cache=root / cache_rel,
        logs=root / logs_rel,
        config=root / config_rel,
        key_db=root / key_db_rel,
        svc_config=root / svc_rel,
        lower_dirs=lower_dirs,
        binaries=root / "binaries",
        data_root=data_root,
    )


ENGINES: dict[str, Engine] = {
    "vt": _engine(
        "vt", "VT-PR", "/app/vt", "vinetrimmer", "vt.py", "VT_PY", ".venv/bin/python",
        "vinetrimmer/Cookies", "Downloads", "Temp", "vinetrimmer/Cache",
        "vinetrimmer/Logs", "vinetrimmer/vinetrimmer.yml", "vinetrimmer/key_store.db",
        "vinetrimmer/config/Services", True,
    ),
    "fk": _engine(
        "fk", "Fuckdl", "/app/fuckdl", "fuckdl", "fuckdl/fuckdl.py", "FK_PY", ".venv/bin/python",
        "fuckdl/cookies", "../downloads", "../temp", "fuckdl/cache",
        "fuckdl/logs", "fuckdl/fuckdl.yml", "fuckdl/key_store.db",
        "fuckdl/config/services", False,
    ),
    "pv": _engine(
        "pv", "PlayVine", "/app/pv", "playvine", "playvine/playvine.py", "PV_PY", ".venv/bin/python",
        "playvine/Cookies", "Downloads", "Temp", "playvine/Cache",
        "playvine/Logs", "playvine/playvine.yml", "playvine/key_store.db",
        "playvine/config/Services", False,
    ),
}

ENGINE_ALIASES = {
    "vt": "vt", "v": "vt", "vtpr": "vt", "vinetrimmer": "vt",
    "fk": "fk", "fuckdl": "fk", "f": "fk",
    "pv": "pv", "p": "pv", "playvine": "pv", "vine": "pv",
}


def resolve_engine(raw: str) -> str | None:
    return ENGINE_ALIASES.get(raw.strip().lower())


def next_engine(current: str) -> Engine | None:
    try:
        start = ENGINE_ORDER.index(current) + 1
    except ValueError:
        start = 0
    for key in ENGINE_ORDER[start:]:
        engine = ENGINES.get(key)
        if engine and engine.installed:
            return engine
    return None


# --------------------------------------------------------------------------- #
# services
# --------------------------------------------------------------------------- #

CANONICAL = [
    "Amazon", "AppleTVPlus", "BBCiPlayer", "DisneyPlus", "F1tv", "Globoplay",
    "GooglePlay", "Hotstar", "Hulu", "iTunes", "Jio", "Max", "MoviesAnywhere",
    "Mubi", "Netflix", "ParamountPlus", "Peacock", "RakutenTV", "SonyLiv",
    "Sunnxt", "Viu",
    "ADN", "Arte", "BritBox", "Canal+", "ClaroVideo", "Crave", "Crunchyroll",
    "CTV", "DiscoveryPlus", "DSCPUS", "Fandango", "Fawesome", "FujiTV", "HBOMax",
    "Hidive", "HuluJP", "iQ", "ITV", "Kocowa", "M6", "MeliPlay", "MGM+",
    "Molotov", "MY5", "NFB", "ParamountPlus4K", "Plex", "PlutoTV", "Skyshowtime",
    "Stan", "Tenk", "TFO", "TouTV", "TUBI", "TV5Unis", "UniversalPlus",
    "UniversCine", "UPLAY", "Viki", "Vix", "WowTV", "Youtube",
]
ALIASES = {
    "amzn": "Amazon", "atvp": "AppleTVPlus", "ip": "BBCiPlayer", "dsnp": "DisneyPlus",
    "glb": "Globoplay", "play": "GooglePlay", "hs": "Hotstar", "it": "iTunes",
    "ma": "MoviesAnywhere", "nf": "Netflix", "pmp": "ParamountPlus",
    "pmtp": "ParamountPlus", "pcok": "Peacock", "rktn": "RakutenTV",
    "sl": "SonyLiv", "snxt": "Sunnxt", "cr": "Crunchyroll", "hbo": "HBOMax",
    "yt": "Youtube", "pluto": "PlutoTV",
}
SERVICES: dict[str, str] = {}
for _c in CANONICAL:
    SERVICES[_c.lower()] = _c
for _a, _c in ALIASES.items():
    SERVICES[_a] = _c


def resolve_service(raw: str) -> str | None:
    key = raw.strip().lower()
    if key in SERVICES:
        return SERVICES[key]
    for name in CANONICAL:
        if key and name.lower().startswith(key):
            return name
    return None


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def fmt_size(n: float) -> str:
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return f"{n:.2f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.2f} TiB"


def fmt_time(sec: float) -> str:
    if sec <= 0 or sec != sec or sec == float("inf"):
        return "--:--"
    sec = int(sec)
    if sec >= 86400:
        return f"{sec // 86400}d {sec % 86400 // 3600:02d}h"
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def bar(pct: float, width: int = 18) -> str:
    filled = max(0, min(width, int(round(pct / 100 * width))))
    return "█" * filled + "░" * (width - filled)


def parse_size(token: str) -> float:
    m = re.match(r"([\d.]+)\s*([KMGT]?i?B)", token.strip(), re.I)
    if not m:
        return 0.0
    mult = {"B": 1, "KB": 1000, "MB": 1000 ** 2, "GB": 1000 ** 3, "TB": 1000 ** 4,
            "KIB": 1024, "MIB": 1024 ** 2, "GIB": 1024 ** 3, "TIB": 1024 ** 4}
    return float(m.group(1)) * mult.get(m.group(2).upper(), 1)


def allowed(user_id: int) -> bool:
    return not ALLOWED or user_id in ALLOWED


def truncate(text: str, limit: int = MAX_CHAT) -> str:
    return text if len(text) <= limit else text[: limit - 20] + "\n… (truncated)"


VALUE_FLAGS = {"-q", "-r", "-v", "-a", "-w", "-al", "-sl", "-vb", "-ab", "-ac", "-p"}
RANGE_MAP = {
    "sdr": "SDR", "hdr": "HDR10", "hdr10": "HDR10", "hlg": "HLG",
    "dv": "DV", "dvhdr": "DV+HDR", "dv+hdr": "DV+HDR", "hdr+dv": "DV+HDR",
}
QUALITY_OK = {"sd", "4k", "uhd", "2160", "1440", "1080", "720", "576", "540", "480", "360", "240"}
CODEC_OK = {"h264", "avc", "h265", "hevc", "vp9", "av1"}
WANTED_RE = re.compile(
    r"(S\d{1,2}(-S?\d{1,2})?(E\d{1,4}(-S\d{1,2}E?\d{1,4})?)?)"
    r"(,(S\d{1,2}(-S?\d{1,2})?(E\d{1,4}(-S\d{1,2}E?\d{1,4})?)?))*"
)
RE_EXC = re.compile(r"^(?:[\w.]+\.)?\w*(?:Error|Exception)\b:")


class ArgError(Exception):
    """Raised when an argument value cannot be salvaged."""


def clean_token(token: str) -> str:
    return token.strip().strip("[]()").strip()


def sanitize_args(raw_args: list[str]) -> list[str]:
    """Strip stray brackets, split glued flags and normalise enum values."""
    tokens: list[str] = []
    for item in raw_args:
        token = clean_token(item)
        if not token:
            continue
        if token.startswith("-") and "=" in token:
            flag, _, value = token.partition("=")
            tokens.extend([flag, clean_token(value)])
            continue
        expanded = False
        for flag in VALUE_FLAGS:
            if token.startswith(flag) and len(token) > len(flag):
                tokens.extend([flag, clean_token(token[len(flag):])])
                expanded = True
                break
        if not expanded:
            tokens.append(token)

    out: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        nxt = tokens[index + 1] if index + 1 < len(tokens) else None

        if token in ("-r", "--range"):
            if not nxt:
                raise ArgError("-r needs a value: SDR, HDR10, HLG, DV, DV+HDR")
            value = RANGE_MAP.get(nxt.lower().replace(" ", "").replace("_", "+"))
            if not value:
                raise ArgError(f"invalid range {nxt!r}; use SDR, HDR10, HLG, DV or DV+HDR")
            out.extend([token, value])
            index += 2
            continue

        if token in ("-q", "--quality"):
            if not nxt or not (nxt.lower() in QUALITY_OK or nxt.isdigit()):
                raise ArgError(f"invalid quality {nxt!r}; use a height such as 1080, or SD/4K")
            out.extend([token, nxt])
            index += 2
            continue

        if token in ("-v", "--vcodec") and nxt and nxt.lower() not in CODEC_OK:
            raise ArgError(f"invalid video codec {nxt!r}; use H264, H265, VP9 or AV1")

        if token in ("-w", "--wanted") and nxt:
            wanted = nxt.upper().replace(" ", "")
            if not WANTED_RE.fullmatch(wanted):
                raise ArgError(f"invalid episode filter {nxt!r}; e.g. S01E01, S01-S03, S01E01-S02E03")
            out.extend([token, wanted])
            index += 2
            continue

        out.append(token)
        index += 1

    return out


def read_default_engine() -> str:
    try:
        key = USER_ENGINE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return "vt"
    return key if key in ENGINES else "vt"


def write_default_engine(key: str) -> None:
    USER_ENGINE_FILE.write_text(key, encoding="utf-8")


# --------------------------------------------------------------------------- #
# bootstrap: persistent layout
# --------------------------------------------------------------------------- #

def _relink(link: Path, target: Path, is_dir: bool) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if is_dir:
        target.mkdir(parents=True, exist_ok=True)
    else:
        target.touch(exist_ok=True)

    if link.is_symlink():
        if Path(os.readlink(link)) == target:
            return
        link.unlink()
    elif link.exists():
        if is_dir and link.is_dir():
            shutil.copytree(link, target, dirs_exist_ok=True)
            shutil.rmtree(link)
        elif link.is_file() and not is_dir:
            if target.stat().st_size == 0:
                shutil.copy2(link, target)
            link.unlink()
        else:
            with contextlib.suppress(OSError):
                link.unlink()

    link.parent.mkdir(parents=True, exist_ok=True)
    if link.exists() or link.is_symlink():
        with contextlib.suppress(OSError):
            link.unlink()
    link.symlink_to(target)


def bootstrap() -> None:
    SESSION_DIR.mkdir(parents=True, exist_ok=True)
    INBOX_DIR.mkdir(parents=True, exist_ok=True)

    vt_bin = ENGINES["vt"].binaries

    for engine in ENGINES.values():
        if not engine.installed:
            _warn(f"{engine.label}: missing {engine.entry} or {engine.python}; engine disabled")
            continue

        for d in engine.data_dirs():
            d.mkdir(parents=True, exist_ok=True)

        default_cfg = engine.home / engine.pkg / engine.config.name
        if not engine.config.exists() and default_cfg.is_file() and not default_cfg.is_symlink():
            shutil.copy2(default_cfg, engine.config)

        if engine.key != "vt" and vt_bin.is_dir():
            try:
                if engine.binaries.is_dir() and not engine.binaries.is_symlink():
                    shutil.rmtree(engine.binaries)
                if not engine.binaries.exists():
                    engine.binaries.symlink_to(vt_bin)
            except OSError as exc:
                _warn(f"{engine.label}: could not share binaries ({exc})")

        for link, target, is_dir in engine.links():
            try:
                _relink(link, target, is_dir)
            except OSError as exc:
                _warn(f"{engine.label}: could not link {link} -> {target}: {exc}")

    fixed = repair_cookies()
    if fixed:
        print(f"repaired {fixed} cookie file(s)", flush=True)


def load_config(engine: Engine) -> dict:
    try:
        with engine.config.open(encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError):
        return {}


def save_config(engine: Engine, cfg: dict) -> None:
    tmp = engine.config.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(cfg, fh, sort_keys=False, allow_unicode=True)
    tmp.replace(engine.config)


# --------------------------------------------------------------------------- #
# auth pre-flight and failure diagnosis
# --------------------------------------------------------------------------- #

def service_config(engine: Engine, service: str) -> dict:
    for name in (service.lower(), service):
        path = engine.svc_config / f"{name}.yml"
        if path.is_file():
            try:
                return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            except (OSError, yaml.YAMLError):
                return {}
    return {}


def has_cookie(engine: Engine, service: str) -> bool:
    directory = cookie_dir(engine, service)
    return directory.is_dir() and any(directory.glob("*.txt"))


def has_credential(engine: Engine, service: str, profile: str = "default") -> bool:
    cred = (load_config(engine).get("credentials") or {}).get(service)
    if isinstance(cred, dict):
        return bool(cred.get(profile) or cred.get("default"))
    return bool(cred)


def auth_gap(engine: Engine, service: str, profile: str = "default") -> str | None:
    """Return a reason when the service needs auth and none is configured."""
    if service_config(engine, service).get("needs_auth") is False:
        return None
    if has_cookie(engine, service) or has_credential(engine, service, profile):
        return None
    return "no cookies or credentials"


def auth_hint(engine: Engine, service: str, profile: str = "default") -> str:
    return (
        f"<b>{service}</b> on {engine.label} has no auth configured.\n\n"
        f"upload it with <code>/cookie {service} {profile} {engine.key}</code>\n"
        f"expected file: <code>{html.escape(str(cookie_path(engine, service, profile)))}</code>\n\n"
        f"or add credentials with <code>/set {engine.key} credentials</code>.\n"
        f"append <code>--force</code> to run without either."
    )


def is_crash(job: Job) -> bool:
    for line in job.tail:
        stripped = line.strip()
        if stripped.startswith("Traceback (most recent call last)"):
            return True
        if RE_EXC.match(stripped):
            return True
    return False


def diagnose(job: Job) -> str | None:
    text = "\n".join(job.tail)
    service = job.service or "SERVICE"
    checks = (
        ("cookies might be outdated",
         f"cookies are stale — re-export and run /cookie {service} default {job.engine.key}"),
        ("reactContext", "Netflix session data missing, cookies are expired"),
        ("Playback Manifest",
         "Amazon rejected the manifest — /clearcache vt Amazon, fresh cookies, then /retry"),
        ("KeyError: 'episodeList'", "page has no episodeList — movie or regional detail page"),
        ("has no cookies or credentials",
         f"auth missing, run /cookie {service} default {job.engine.key}"),
        ("Unable to get title", "the service rejected that title id"),
        ("No content keys", "the CDM returned no keys"),
        ("PRS.NoRights", "CDM needs reprovisioning or the DTID is wrong for this device"),
        ("TooManyDevices", "Amazon device limit, reprovision the CDM"),
        ("Unable to find", "a required binary is missing from binaries/"),
    )
    for needle, hint in checks:
        if needle in text:
            return f"why: {hint}"
    return None


# --------------------------------------------------------------------------- #
# job model
# --------------------------------------------------------------------------- #

@dataclass
class Job:
    chat_id: int
    engine: Engine
    args: list[str]
    title: str
    service: str = ""
    tried: set[str] = field(default_factory=set)
    allow_fallback: bool = True
    ism_retry: bool = False
    id: str = field(default_factory=lambda: format(int(time.time() * 1000) % 10 ** 8, "x"))
    phase: str = "queued"
    total: int = 0
    done: int = 0
    samples: deque = field(default_factory=lambda: deque(maxlen=240))
    tail: deque = field(default_factory=lambda: deque(maxlen=TAIL_LINES))
    proc: asyncio.subprocess.Process | None = None
    cancelled: bool = False
    files: list[Path] = field(default_factory=list)
    sent: int = 0
    upload_speed: float = 0.0
    status_id: int | None = None
    last_text: str = ""
    started: float = field(default_factory=time.time)

    def rate(self) -> float:
        now = time.time()
        self.samples.append((now, self.done))
        while self.samples and now - self.samples[0][0] > SPEED_WINDOW:
            self.samples.popleft()
        if len(self.samples) < 2:
            return 0.0
        dt = self.samples[-1][0] - self.samples[0][0]
        if dt <= 0.05:
            return 0.0
        return max(0.0, (self.samples[-1][1] - self.samples[0][1]) / dt)

    def eta(self) -> float:
        speed = self.rate()
        if not self.total or speed <= 0:
            return 0.0
        return max(0, self.total - self.done) / speed


JOBS: dict[str, Job] = {}
QUEUE: asyncio.Queue[Job] = asyncio.Queue()
PENDING: dict[int, tuple[str, str, str]] = {}
LAST: deque[tuple[str, list[str], str, str]] = deque(maxlen=10)


def render(job: Job) -> str:
    speed = job.rate()
    pct = (job.done / job.total * 100) if job.total else 0.0
    if job.phase == "upload":
        eta = (job.total - job.done) / job.upload_speed if job.upload_speed else 0
        rate_line = f"⚡ up {fmt_size(job.upload_speed)}/s"
    else:
        eta = job.eta()
        rate_line = f"⚡ {fmt_size(speed)}/s"

    lines = [
        f"🎬 <b>{html.escape(job.title)}</b>",
        f"<code>{job.id}</code> · {job.engine.label} · phase: <b>{job.phase}</b>",
        "",
        f"<code>{bar(pct)}</code> {pct:5.1f}%",
        f"{fmt_size(job.done)} / {fmt_size(job.total) if job.total else '?'}",
        rate_line,
        f"⏳ eta {fmt_time(eta)}",
    ]
    if job.files:
        lines.append(f"📦 {job.sent}/{len(job.files)} parts sent")
    if job.tail:
        lines += ["", "<code>" + html.escape("\n".join(job.tail)) + "</code>"]
    return truncate("\n".join(lines))


async def pump_status(job: Job) -> None:
    while job.phase not in ("done", "failed", "cancelled"):
        await asyncio.sleep(EDIT_EVERY)
        if not job.status_id:
            continue
        text = render(job)
        if text == job.last_text:
            continue
        job.last_text = text
        with contextlib.suppress(Exception):
            await app.edit_message_text(job.chat_id, job.status_id, text)


# --------------------------------------------------------------------------- #
# download / upload engine
# --------------------------------------------------------------------------- #

RE_TRACK_SIZE = re.compile(r"\((\d+(?:\.\d+)?)\s*([KMGT]i?B)\)")
RE_ARIA = re.compile(
    r"SIZE:([\d.]+[KMG]?i?B)?/([\d.]+[KMG]?i?B)\((\d+)%\)"
    r"(?:.*?DL:([\d.]+[KMG]?i?B))?(?:.*?ETA:([\dhms]+))?"
)
RE_M3U8 = re.compile(
    r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*([KMG]B)\b.*?([\d.]+)\s*([KMG]B)/s(?:.*?(\d+:\d+:\d+))?"
)
RE_MUX = re.compile(r"Progress:\s*(\d+)%")
RE_TQDM = re.compile(r"(\d+)%\|.*?\|\s*([\d.]+\w+)/([\d.]+\w+).*?([\d.]+\w+/s)")


async def poll_temp(job: Job) -> None:
    seen: dict[Path, int] = {}
    root = job.engine.temp
    while job.proc is not None and job.proc.returncode is None:
        if root.is_dir():
            for path in root.rglob("*"):
                if not path.is_file():
                    continue
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                prev = seen.get(path, 0)
                if size > prev:
                    job.done += size - prev
                    seen[path] = size
        await asyncio.sleep(1.0)


def consume(job: Job, line: str) -> None:
    clean = line.rstrip()
    if not clean:
        return

    if "Downloading:" in clean or "Downloading" in clean[:14]:
        job.phase = "download"
    elif clean.startswith("Muxing tracks") or "Muxing" in clean[:10]:
        job.phase = "mux"
        job.total, job.done = 100, 0
    elif "Decrypting" in clean:
        job.phase = "decrypt"

    if "├─" in clean:
        m = RE_TRACK_SIZE.search(clean)
        if m:
            job.total += int(parse_size(f"{m.group(1)}{m.group(2)}"))

    if m := RE_MUX.search(clean):
        job.phase = "mux"
        job.total, job.done = 100, int(m.group(1))
    elif m := RE_ARIA.search(clean):
        job.phase = "download"
        job.total = int(parse_size(m.group(2))) or job.total
    elif m := RE_M3U8.search(clean):
        job.phase = "download"
        job.total = int(parse_size(f"{m.group(2)}{m.group(3)}")) or job.total
    elif m := RE_TQDM.search(clean):
        job.phase = "download"
        job.total = int(parse_size(m.group(3))) or job.total
        job.done = int(parse_size(m.group(2))) or job.done

    if not clean.startswith(("SIZE:", "[#")):
        job.tail.append(clean[:220])


async def notify(chat_id: int, text: str) -> int | None:
    with contextlib.suppress(Exception):
        msg = await app.send_message(chat_id, text)
        return msg.id
    return None


async def requeue(job: Job, engine: Engine, extra: list[str] | None = None, note: str | None = None) -> None:
    follow = Job(
        chat_id=job.chat_id,
        engine=engine,
        args=list(job.args) + list(extra or []),
        title=job.title,
        service=job.service,
        tried=job.tried | {job.engine.key},
        allow_fallback=job.allow_fallback,
        ism_retry=job.ism_retry,
    )
    await QUEUE.put(follow)
    await notify(
        job.chat_id,
        note or f"↪ {job.engine.label} crashed, retrying on {engine.label} (<code>{follow.id}</code>)",
    )


async def run_job(job: Job) -> None:
    engine = job.engine
    job.phase = "starting"
    job.status_id = await notify(
        job.chat_id,
        f"🚀 starting <code>{job.id}</code> on {engine.label}\n"
        f"<code>{html.escape(' '.join(job.args))}</code>",
    )
    asyncio.create_task(pump_status(job))

    if not engine.installed:
        job.phase = "failed"
        job.tail.append(f"{engine.label} not installed: {engine.entry}")
        await finish(job)
        return

    env = os.environ.copy()
    env.update(HOME=str(DATA_DIR), PYTHONUNBUFFERED="1", TERM="dumb", CBGRAM_RUST_CORE="1")
    env["PATH"] = f"{engine.binaries}:{env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"

    try:
        job.proc = await asyncio.create_subprocess_exec(
            *engine.argv0, *job.args,
            cwd=str(engine.home), env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
    except Exception as exc:  # noqa: BLE001
        job.phase = "failed"
        job.tail.append(f"spawn error: {exc}")
        await finish(job)
        return

    job.phase = "download"
    poller = asyncio.create_task(poll_temp(job))
    assert job.proc.stdout is not None
    async for raw in job.proc.stdout:
        consume(job, raw.decode("utf-8", "replace"))
    await job.proc.wait()
    await poller

    if job.cancelled:
        job.phase = "cancelled"
        await finish(job)
        return

    if job.proc.returncode != 0:
        job.phase = "failed"
        job.tail.append(f"exit code {job.proc.returncode}")
        hint = diagnose(job)
        if hint:
            job.tail.append(hint)

        if (
            job.service == "Amazon"
            and not job.ism_retry
            and "--ism" not in job.args
            and "Playback Manifest" in "\n".join(job.tail)
        ):
            job.ism_retry = True
            await finish(job)
            await requeue(
                job, engine,
                extra=["--ism"],
                note=f"↪ Amazon manifest rejected, retrying with --ism (<code>{job.id}</code>)",
            )
            return

        fallback = next_engine(engine.key) if job.allow_fallback and is_crash(job) else None
        if fallback and fallback.key not in job.tried:
            await finish(job)
            await requeue(job, fallback)
            return

        await finish(job)
        return

    job.files = sorted(
        (p for p in engine.downloads.rglob("*") if p.is_file() and p.stat().st_mtime >= job.started - 5),
        key=lambda p: p.stat().st_mtime,
    )
    if not job.files:
        job.phase = "failed"
        job.tail.append("no output file produced")
        await finish(job)
        return

    await deliver(job)
    job.phase = "done"
    await finish(job)


async def split_for_upload(job: Job, path: Path) -> list[Path]:
    if path.stat().st_size <= UPLOAD_LIMIT:
        return [path]
    mkvmerge = ENGINES["vt"].binaries / "mkvmerge"
    if not mkvmerge.is_file():
        return [path]
    outdir = path.parent / f"{path.stem}__parts"
    outdir.mkdir(exist_ok=True)
    job.tail.append(f"splitting {path.name} for the 2 GiB bot limit")
    proc = await asyncio.create_subprocess_exec(
        str(mkvmerge), "--split", "size:1900M", "-o", str(outdir / f"{path.stem}.mkv"), str(path),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.wait()
    parts = sorted(outdir.glob("*.mkv"))
    return parts or [path]


async def deliver(job: Job) -> None:
    job.phase = "upload"
    parts: list[Path] = []
    for path in job.files:
        parts.extend(await split_for_upload(job, path))
    job.files = parts

    for index, path in enumerate(parts, 1):
        size = path.stat().st_size
        job.done, job.total = 0, size
        mark = time.time()

        async def progress(current: int, total: int, _m=mark) -> None:
            job.done, job.total = current, total
            elapsed = time.time() - _m
            job.upload_speed = current / elapsed if elapsed > 0.4 else 0.0

        caption = f"{path.name}\n{fmt_size(size)} · {job.engine.label}"
        if len(parts) > 1:
            caption = f"part {index}/{len(parts)} · {caption}"
        with contextlib.suppress(Exception):
            await app.send_document(
                job.chat_id, str(path), caption=caption,
                force_document=True, progress=progress,
            )
        job.sent += 1


async def finish(job: Job) -> None:
    if job.status_id:
        with contextlib.suppress(Exception):
            await app.edit_message_text(job.chat_id, job.status_id, render(job))
    JOBS.pop(job.id, None)
    job.proc = None


async def worker() -> None:
    while True:
        job = await QUEUE.get()
        JOBS[job.id] = job
        try:
            await run_job(job)
        except Exception as exc:  # noqa: BLE001
            job.phase = "failed"
            job.tail.append(f"internal error: {exc}")
            with contextlib.suppress(Exception):
                await finish(job)
        finally:
            QUEUE.task_done()


# --------------------------------------------------------------------------- #
# cookie handling
# --------------------------------------------------------------------------- #

def cookie_dir(engine: Engine, service: str) -> Path:
    return engine.cookie_root / (service.lower() if engine.lower_dirs else service)


def cookie_path(engine: Engine, service: str, profile: str) -> Path:
    return cookie_dir(engine, service) / f"{profile}.txt"


def _json_to_netscape(text: str) -> str | None:
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return None
    if isinstance(data, dict):
        data = data.get("cookies") or [data]
    if not isinstance(data, list):
        return None
    rows = []
    for item in data:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        domain = str(item.get("domain") or "")
        if not domain:
            continue
        expiry = item.get("expirationDate") or item.get("expires") or 0
        try:
            expiry = int(float(expiry)) or 2147483647
        except (TypeError, ValueError):
            expiry = 2147483647
        rows.append("\t".join([
            domain,
            "TRUE" if domain.startswith(".") else "FALSE",
            str(item.get("path") or "/"),
            "TRUE" if item.get("secure") else "FALSE",
            str(expiry),
            str(item["name"]),
            str(item.get("value") or ""),
        ]))
    return "\n".join(rows) if rows else None


def normalize_cookie(blob: bytes) -> tuple[str | None, str]:
    """Coerce whatever was uploaded into a file http.cookiejar will accept."""
    text = blob.decode("utf-8", "replace").lstrip("\ufeff")

    if text.lstrip()[:1] in "[{":
        converted = _json_to_netscape(text)
        if converted is None:
            return None, "JSON export could not be read"
        text = converted

    text = text.replace("\r\n", "\n").replace("\r", "\n")

    rows: list[str] = []
    for raw in text.split("\n"):
        line = raw.strip()
        if not line or line.startswith(("# Netscape", "# HTTP Cookie", "# http")):
            continue

        http_only = line.startswith("#HttpOnly_")
        if line.startswith("#") and not http_only:
            continue
        if http_only:
            line = line[len("#HttpOnly_"):]

        fields = line.split("\t") if "\t" in line else line.split()
        if len(fields) < 7:
            continue
        if len(fields) > 7:
            fields = fields[:6] + ["\t".join(fields[6:])]

        domain, flag, path, secure, expiry, name, value = (f.strip() for f in fields)
        if not domain or not name:
            continue

        try:
            expiry = str(int(float(expiry)))
        except (TypeError, ValueError):
            expiry = "2147483647"

        flag = "TRUE" if flag.upper() == "TRUE" else "FALSE"
        secure = "TRUE" if secure.upper() == "TRUE" else "FALSE"
        if not path:
            path = "/"

        prefix = "#HttpOnly_" if http_only else ""
        rows.append("\t".join([prefix + domain, flag, path, secure, expiry, name, value]))

    if not rows:
        return None, "no usable cookie rows"

    return "# Netscape HTTP Cookie File\n" + "\n".join(rows) + "\n", f"{len(rows)} cookies"


def cookiejar_check(text: str) -> tuple[bool, str]:
    """Load through the exact parser the engines use."""
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    probe = INBOX_DIR / f"check_{int(time.time() * 1000)}.txt"
    probe.write_text(text, encoding="utf-8")
    try:
        jar = MozillaCookieJar(str(probe))
        jar.load(ignore_discard=True, ignore_expires=True)
        return True, f"{len(jar)} cookies parsed"
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        probe.unlink(missing_ok=True)


def store_cookie(engine: Engine, service: str, profile: str, text: str) -> Path:
    path = cookie_path(engine, service, profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if engine.lower_dirs:
        mirror = engine.cookie_root / service / f"{profile}.txt"
        if mirror.parent != path.parent:
            mirror.parent.mkdir(parents=True, exist_ok=True)
            mirror.write_text(text, encoding="utf-8")
    return path


def repair_cookies() -> int:
    fixed = 0
    for engine in ENGINES.values():
        if not engine.cookie_root.is_dir():
            continue
        for path in engine.cookie_root.rglob("*.txt"):
            try:
                current = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if cookiejar_check(current)[0]:
                continue
            text, _ = normalize_cookie(current.encode("utf-8"))
            if text and cookiejar_check(text)[0]:
                path.write_text(text, encoding="utf-8")
                fixed += 1
    return fixed


def service_keyboard() -> InlineKeyboardMarkup:
    rows, row = [], []
    for name in CANONICAL:
        row.append(InlineKeyboardButton(name, callback_data=f"ck:{name}"))
        if len(row) == 3:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(rows)


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #

COMMAND_SPECS = [
    ("start", "overview and status"),
    ("help", "full usage"),
    ("dl", "download on VT-PR: /dl <vt args> <SERVICE> <id>"),
    ("fk", "download on Fuckdl"),
    ("pv", "download on PlayVine"),
    ("list", "list tracks on the default engine"),
    ("keys", "fetch keys only on the default engine"),
    ("engine", "show or set the default engine"),
    ("cookie", "upload cookies for a service"),
    ("cookies", "show stored cookie sets"),
    ("delcookie", "delete stored cookies"),
    ("clearcache", "clear an engine service cache"),
    ("retry", "re-run a recent job"),
    ("cfg", "show an engine config"),
    ("set", "set a config value"),
    ("jobs", "running and queued jobs"),
    ("cancel", "cancel a job"),
    ("files", "list finished downloads"),
    ("send", "re-send a finished file"),
    ("id", "your telegram id"),
]


def guard(func):
    async def wrapper(client, message, *a, **kw):
        if not allowed(message.from_user.id):
            await message.reply_text(f"not authorised\nid: <code>{message.from_user.id}</code>")
            return
        return await func(client, message, *a, **kw)

    wrapper.__name__ = func.__name__
    return wrapper


def engine_summary() -> str:
    lines = []
    for engine in ENGINES.values():
        state = "ready" if engine.installed else "missing"
        cookies = sum(1 for _ in engine.cookie_root.rglob("*.txt")) if engine.cookie_root.is_dir() else 0
        lines.append(f"{engine.label}: <b>{state}</b> · {cookies} cookie sets")
    return "\n".join(lines)


@app.on_message(filters.command("start") & filters.private)
@guard
async def cmd_start(client, message):
    cfg = load_config(ENGINES["vt"])
    await message.reply_text(
        "Multi-engine downloader online.\n\n"
        f"{engine_summary()}\n\n"
        f"default engine <code>{read_default_engine()}</code> · queue {QUEUE.qsize()}\n"
        f"tag <code>{html.escape(str(cfg.get('tag')))}</code>\n\n"
        "1. /cookie — upload a cookies.txt for the service\n"
        "2. /dl -q 1080 AMZN <title id>  (or /fk, /pv)\n\n"
        "/help for the full flag list",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("cookies", callback_data="ui:cookies"),
            InlineKeyboardButton("jobs", callback_data="ui:jobs"),
            InlineKeyboardButton("engines", callback_data="ui:engines"),
        ]]),
    )


@app.on_message(filters.command("help") & filters.private)
@guard
async def cmd_help(client, message):
    await message.reply_text(
        "<b>Engines</b>\n"
        "/dl = VT-PR, /fk = Fuckdl, /pv = PlayVine.\n"
        "/list and /keys use the default engine; /engine sets it.\n\n"
        "<b>Download</b>\n"
        "<code>/dl [-q 1080] [-r HDR10] [-al en] [-sl all] [-w S01E01] [--proxy xx] SERVICE ID</code>\n"
        "Flags are passed through untouched, so each engine's own options work.\n"
        "Services that need auth are checked first; add <code>--force</code> to skip that.\n\n"
        "<b>Failures</b>\n"
        "Crashes retry once on the next engine; <code>--no-fallback</code> disables that.\n"
        "Amazon manifest errors retry once with <code>--ism</code>.\n"
        "<code>/retry</code> re-runs the last command, <code>/clearcache vt Amazon</code> drops stale cache.\n\n"
        "<b>Cookies</b>\n"
        "<code>/cookie</code> then pick a service and send the .txt.\n"
        "<code>/cookie AMZN default fk</code> targets one engine.\n"
        "Export from the service homepage with <i>Get cookies.txt LOCALLY</i>.\n\n"
        "<b>Config</b>\n"
        "<code>/cfg vt</code> shows that engine's file, <code>/set vt tag MINE</code> changes a key.\n\n"
        "Speed and ETA update live while downloading and uploading."
    )


@app.on_message(filters.command("id") & filters.private)
async def cmd_id(client, message):
    await message.reply_text(f"<code>{message.from_user.id}</code>")


@app.on_message(filters.command("engine") & filters.private)
@guard
async def cmd_engine(client, message):
    parts = message.text.split()[1:]
    if not parts:
        await message.reply_text(
            f"default: <code>{read_default_engine()}</code>\n\n{engine_summary()}\n\n"
            "set with /engine vt|fk|pv"
        )
        return
    key = resolve_engine(parts[0])
    if not key:
        await message.reply_text("unknown engine, use vt, fk or pv")
        return
    write_default_engine(key)
    await message.reply_text(f"default engine set to <b>{ENGINES[key].label}</b>")


@app.on_message(filters.command("cookie") & filters.private)
@guard
async def cmd_cookie(client, message):
    parts = message.text.split()[1:]
    if not parts:
        PENDING.pop(message.from_user.id, None)
        await message.reply_text("pick the service:", reply_markup=service_keyboard())
        return
    service = resolve_service(parts[0])
    if not service:
        await message.reply_text(f"unknown service <code>{html.escape(parts[0])}</code>")
        return
    profile = parts[1] if len(parts) > 1 else "default"
    target = parts[2].lower() if len(parts) > 2 else "all"
    if target != "all" and not resolve_engine(target):
        await message.reply_text("engine must be all, vt, fk or pv")
        return
    PENDING[message.from_user.id] = (service, profile, target)
    await message.reply_text(
        f"send the <code>cookies.txt</code> for <b>{service}</b> "
        f"profile <code>{html.escape(profile)}</code> → {target}"
    )


@app.on_message(filters.command("cookies") & filters.private)
@guard
async def cmd_cookies(client, message):
    rows = []
    for engine in ENGINES.values():
        if not engine.cookie_root.is_dir():
            continue
        for path in sorted(engine.cookie_root.rglob("*.txt")):
            rows.append(
                f"{engine.label} · <code>{html.escape(path.parent.name)}/{html.escape(path.stem)}</code>"
                f" · {fmt_size(path.stat().st_size)}"
            )
    await message.reply_text("\n".join(rows) if rows else "no cookies stored yet — /cookie")


@app.on_message(filters.command("delcookie") & filters.private)
@guard
async def cmd_delcookie(client, message):
    parts = message.text.split()[1:]
    if not parts:
        await message.reply_text("usage: /delcookie SERVICE [profile] [engine]")
        return
    service = resolve_service(parts[0])
    if not service:
        await message.reply_text("unknown service")
        return
    profile = parts[1] if len(parts) > 1 else None
    chosen = resolve_engine(parts[2]) if len(parts) > 2 else None
    targets = [ENGINES[chosen]] if chosen else list(ENGINES.values())
    removed = 0
    for engine in targets:
        directory = cookie_dir(engine, service)
        paths = (directory / f"{profile}.txt",) if profile else tuple(directory.glob("*.txt"))
        for path in paths:
            if path.is_file():
                path.unlink()
                removed += 1
        with contextlib.suppress(OSError):
            directory.rmdir()
    await message.reply_text(f"removed {removed} file(s)")


@app.on_message(filters.document & filters.private)
@guard
async def on_document(client, message):
    pending = PENDING.pop(message.from_user.id, None)
    service, profile, target = pending if pending else (None, "default", "all")

    caption = (message.caption or "").split()
    if caption and caption[0].lstrip("/!").lower() == "cookie":
        if len(caption) > 1:
            service = resolve_service(caption[1])
        profile = caption[2] if len(caption) > 2 else profile
        target = caption[3].lower() if len(caption) > 3 else target
    if not service:
        await message.reply_text("which service is this for?", reply_markup=service_keyboard())
        PENDING[message.from_user.id] = ("", profile, target)
        return

    name = message.document.file_name or "cookies.txt"
    if not name.lower().endswith((".txt", ".json")):
        await message.reply_text("expected a .txt cookies export")
        return

    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    tmp = INBOX_DIR / f"{message.from_user.id}_{int(time.time())}_{name}"
    await message.download(file_name=str(tmp))
    blob = tmp.read_bytes()
    tmp.unlink(missing_ok=True)

    text, detail = normalize_cookie(blob)
    if text is None:
        PENDING[message.from_user.id] = (service, profile, target)
        await message.reply_text(f"rejected: {detail}")
        return

    ok, check = cookiejar_check(text)
    if not ok:
        PENDING[message.from_user.id] = (service, profile, target)
        await message.reply_text(f"rejected, cookiejar would not load it: {check}")
        return

    chosen = resolve_engine(target)
    engines = [ENGINES[chosen]] if chosen else [e for e in ENGINES.values() if e.installed]
    saved = [f"<code>{html.escape(str(store_cookie(e, service, profile, text)))}</code>" for e in engines]
    await message.reply_text(
        f"saved <b>{service}</b> / <code>{html.escape(profile)}</code> — {detail}, {check}\n"
        + "\n".join(saved)
    )


@app.on_message(filters.command(["dl", "fk", "pv", "list", "keys", "fuckdl", "playvine"]) & filters.private)
@guard
async def cmd_download(client, message):
    command = message.command[0].lower()
    split = message.text.split(None, 1)
    raw = split[1] if len(split) > 1 else ""

    if command in ("dl", "fk", "pv", "fuckdl", "playvine"):
        key = resolve_engine(command) or "vt"
        if raw:
            first = raw.split(None, 1)
            override = resolve_engine(first[0])
            if override:
                key = override
                raw = first[1] if len(first) > 1 else ""
    else:
        key = read_default_engine()

    if not raw.strip():
        await message.reply_text(f"usage: /{command} [-q 1080] SERVICE ID")
        return
    try:
        args = sanitize_args(shlex.split(raw))
    except ValueError as exc:
        await message.reply_text(f"bad quoting: {exc}")
        return
    except ArgError as exc:
        await message.reply_text(html.escape(str(exc)))
        return

    allow_fallback = not any(a in ("--no-fallback", "-nf") for a in args)
    force = any(a in ("--force", "-force") for a in args)
    args = [a for a in args if a not in ("--no-fallback", "-nf", "--force", "-force")]

    if command == "list":
        args.append("--list")
    elif command == "keys":
        args.append("--keys")

    engine = ENGINES[key]
    if not engine.installed:
        await message.reply_text(
            f"{engine.label} is not installed in this image.\n"
            f"expected entry <code>{html.escape(str(engine.entry))}</code>"
        )
        return

    service = next((resolve_service(a) for a in args if resolve_service(a)), None)

    if service and not force:
        reason = auth_gap(engine, service)
        if reason:
            await message.reply_text(auth_hint(engine, service))
            return

    job = Job(
        chat_id=message.chat.id,
        engine=engine,
        args=args,
        title=f"{command.upper()} {service or '?'} · {' '.join(args)}",
        service=service or "",
        allow_fallback=allow_fallback,
    )
    LAST.appendleft((engine.key, list(args), service or "", job.title))
    await QUEUE.put(job)
    await message.reply_text(
        f"queued <code>{job.id}</code> on {engine.label} (position {QUEUE.qsize()})\n"
        f"<code>{html.escape(' '.join(args))}</code>"
    )


@app.on_message(filters.command("jobs") & filters.private)
@guard
async def cmd_jobs(client, message):
    if not JOBS:
        await message.reply_text(f"queue {QUEUE.qsize()} · nothing running")
        return
    lines = [
        f"<code>{j.id}</code> {j.engine.key} {j.phase} {j.done * 100 // (j.total or 1)}% · {html.escape(j.title)}"
        for j in JOBS.values()
    ]
    await message.reply_text("\n".join(lines))


@app.on_message(filters.command("cancel") & filters.private)
@guard
async def cmd_cancel(client, message):
    parts = message.text.split()[1:]
    targets = [JOBS[p] for p in parts if p in JOBS] if parts else list(JOBS.values())
    if not targets:
        await message.reply_text("nothing to cancel")
        return
    for job in targets:
        job.cancelled = True
        if job.proc and job.proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                job.proc.kill()
    await message.reply_text(f"cancelled {len(targets)} job(s)")


@app.on_message(filters.command("retry") & filters.private)
@guard
async def cmd_retry(client, message):
    parts = message.text.split()[1:]
    if not LAST:
        await message.reply_text("nothing recorded to retry yet")
        return
    index = 0
    if parts and parts[0].isdigit() and 1 <= int(parts[0]) <= len(LAST):
        index = int(parts[0]) - 1
    key, args, service, title = LAST[index]
    engine = ENGINES[key]
    if not engine.installed:
        await message.reply_text(f"{engine.label} is not installed")
        return
    job = Job(
        chat_id=message.chat.id,
        engine=engine,
        args=list(args),
        title=f"RETRY {title}",
        service=service,
    )
    await QUEUE.put(job)
    await message.reply_text(
        f"re-queued <code>{job.id}</code> on {engine.label}\n<code>{html.escape(' '.join(args))}</code>"
    )


@app.on_message(filters.command("clearcache") & filters.private)
@guard
async def cmd_clearcache(client, message):
    parts = message.text.split()[1:]
    chosen = resolve_engine(parts[0]) if parts else None
    if parts and not chosen:
        await message.reply_text("engine must be vt, fk or pv")
        return
    service = resolve_service(parts[1]) if len(parts) > 1 else None
    targets = [ENGINES[chosen]] if chosen else list(ENGINES.values())

    removed = 0
    for engine in targets:
        if not engine.cache.is_dir():
            continue
        if service:
            names = {service, service.lower(), service.upper()}
            directories = [engine.cache / n for n in names if (engine.cache / n).is_dir()]
        else:
            directories = [d for d in engine.cache.iterdir() if d.is_dir()]
        for directory in directories:
            shutil.rmtree(directory, ignore_errors=True)
            removed += 1

    await message.reply_text(
        f"cleared {removed} cache director{'y' if removed == 1 else 'ies'}"
        + (f" for {service}" if service else "")
    )


def recent_files(limit: int = 15) -> list[tuple[Engine, Path]]:
    entries: list[tuple[Engine, Path]] = []
    for engine in ENGINES.values():
        if not engine.downloads.is_dir():
            continue
        for path in engine.downloads.rglob("*"):
            if path.is_file():
                entries.append((engine, path))
    entries.sort(key=lambda pair: pair[1].stat().st_mtime, reverse=True)
    return entries[:limit]


@app.on_message(filters.command("files") & filters.private)
@guard
async def cmd_files(client, message):
    files = recent_files()
    if not files:
        await message.reply_text("downloads are empty")
        return
    lines = [
        f"<code>{i}</code> {engine.key} {html.escape(path.name)} · {fmt_size(path.stat().st_size)}"
        for i, (engine, path) in enumerate(files, 1)
    ]
    await message.reply_text("\n".join(lines) + "\n\n/send <code>&lt;n&gt;</code>")


@app.on_message(filters.command("send") & filters.private)
@guard
async def cmd_send(client, message):
    parts = message.text.split()[1:]
    files = recent_files()
    if not parts or not parts[0].isdigit() or not 1 <= int(parts[0]) <= len(files):
        await message.reply_text("usage: /send <n> from /files")
        return
    engine, path = files[int(parts[0]) - 1]
    job = Job(chat_id=message.chat.id, engine=engine, args=[], title=f"resend {path.name}", files=[path])
    JOBS[job.id] = job
    job.status_id = await notify(message.chat.id, f"uploading {html.escape(path.name)}")
    asyncio.create_task(pump_status(job))
    await deliver(job)
    job.phase = "done"
    await finish(job)


@app.on_message(filters.command("cfg") & filters.private)
@guard
async def cmd_cfg(client, message):
    parts = message.text.split()[1:]
    key = resolve_engine(parts[0]) if parts else "vt"
    if not key:
        await message.reply_text("engine must be vt, fk or pv")
        return
    engine = ENGINES[key]
    cfg = load_config(engine)
    subset = {k: cfg.get(k) for k in ("decrypter", "tag", "profiles", "cdm", "default_proxy_service")}
    await message.reply_text(
        f"{engine.label} · <code>{html.escape(str(engine.config))}</code>\n"
        f"<code>{html.escape(yaml.safe_dump(subset, sort_keys=False))}</code>"
    )


@app.on_message(filters.command("set") & filters.private)
@guard
async def cmd_set(client, message):
    parts = message.text.split(None, 3)
    if len(parts) < 4:
        await message.reply_text("usage: /set <engine> <key> <value>  (e.g. /set vt tag MINE)")
        return
    key = resolve_engine(parts[1])
    if not key:
        await message.reply_text("engine must be vt, fk or pv")
        return
    engine = ENGINES[key]
    cfg = load_config(engine)
    cfg[parts[2]] = yaml.safe_load(parts[3])
    save_config(engine, cfg)
    await message.reply_text(
        f"{engine.label} · <code>{html.escape(parts[2])}</code> = <code>{html.escape(parts[3])}</code>"
    )


@app.on_callback_query()
async def on_callback(client, query):
    data = query.data or ""
    if data.startswith("ck:"):
        PENDING[query.from_user.id] = (data[3:], "default", "all")
        with contextlib.suppress(Exception):
            await query.message.edit_text(f"send the <code>cookies.txt</code> for <b>{data[3:]}</b>")
    elif data == "ui:cookies":
        await query.message.reply_text("pick the service:", reply_markup=service_keyboard())
    elif data == "ui:jobs":
        await query.message.reply_text(f"queue {QUEUE.qsize()} · running {len(JOBS)}")
    elif data == "ui:engines":
        await query.message.reply_text(engine_summary())
    with contextlib.suppress(Exception):
        await query.answer()


# --------------------------------------------------------------------------- #
# health endpoint + entrypoint
# --------------------------------------------------------------------------- #

def start_health() -> None:
    port = int(os.environ.get("PORT", "8080"))

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = b"ok\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    try:
        srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    except OSError as exc:
        _warn(f"health server could not bind :{port} ({exc})")
        return
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    print(f"health endpoint on :{port}", flush=True)


async def register_commands() -> None:
    if not BotCommand:
        _warn("BotCommand not exported by cbgram.types, skipping command registration")
        return
    try:
        await app.set_bot_commands([BotCommand(cmd, desc) for cmd, desc in COMMAND_SPECS])
        print("bot commands registered", flush=True)
        return
    except Exception as exc:  # noqa: BLE001
        _warn(f"set_bot_commands failed ({exc}), trying raw")

    try:
        from cbgram import raw

        await app.invoke(
            raw.functions.bots.SetBotCommands(
                scope=raw.types.BotCommandScopeDefault(),
                lang_code="",
                commands=[raw.types.BotCommand(command=c, description=d) for c, d in COMMAND_SPECS],
            )
        )
        print("bot commands registered via raw invoke", flush=True)
    except Exception as exc:  # noqa: BLE001
        _warn(f"raw command registration failed: {exc}")


async def idle_forever() -> None:
    if _idle is not None:
        await _idle()
        return
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError, RuntimeError):
            loop.add_signal_handler(sig, stop.set)
    await stop.wait()


async def main() -> None:
    start_health()
    bootstrap()

    for warning in WARNINGS:
        print(f"startup warning: {warning}", flush=True)
    if not ALLOWED:
        _warn("ALLOWED_USERS is unset, anyone who finds the bot can use it")
    print(
        f"config: data={DATA_DIR} allowed={'all' if not ALLOWED else len(ALLOWED)} "
        f"engines={','.join(k for k, e in ENGINES.items() if e.installed) or 'none'}",
        flush=True,
    )

    asyncio.create_task(worker())
    async with app:
        with contextlib.suppress(Exception):
            me = await app.get_me()
            print(f"bot up as @{me.username}", flush=True)
        await register_commands()
        await idle_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
