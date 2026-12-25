#!/usr/bin/env python3
"""
VT-PR Telegram control bot.

- cbgram (MTPROTO, Rust core via cbcrypto) bot token client
- cookie .txt upload -> vinetrimmer/Cookies/<Service>/<profile>.txt
- /dl passthrough -> `python vt.py dl ...` (VT-PR source untouched)
- live download speed / ETA from aria2c + N_m3u8DL-RE + mkvmerge output
  and from Temp/ byte growth, plus real upload speed / ETA from cbgram
- bot commands auto-registered on startup
"""

from __future__ import annotations

import asyncio
import contextlib
import html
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


def _env(name: str, default: str | None = None, required: bool = False) -> str:
    val = os.environ.get(name, default)
    if required and not val:
        sys.exit(f"missing required env var: {name}")
    return val or ""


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
VT_HOME = Path(_env("VT_HOME", str(APP_HOME / "vt")))
VT_ENTRY = VT_HOME / "vt.py"
VT_BIN = VT_HOME / "binaries"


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
COOKIE_ROOT = DATA_DIR / "Cookies"
DOWNLOAD_DIR = DATA_DIR / "Downloads"
TEMP_DIR = DATA_DIR / "Temp"
CACHE_DIR = DATA_DIR / "Cache"
LOG_DIR = DATA_DIR / "Logs"
INBOX_DIR = DATA_DIR / "inbox"
USER_CONFIG = DATA_DIR / "vinetrimmer.yml"
KEY_DB = DATA_DIR / "key_store.db"

ALLOWED = {int(x) for x in re.split(r"[,\s]+", _env("ALLOWED_USERS")) if x.isdigit()}

UPLOAD_LIMIT = 1900 * 1024 * 1024
EDIT_EVERY = 2.5
SPEED_WINDOW = 15.0
TAIL_LINES = 7
MAX_CHAT = 3800

VT_PY = Path(_env("VT_PY", str(VT_HOME / ".venv" / "bin" / "python")))

app = Client(
    "vtpr",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=BOT_TOKEN,
    workdir=str(SESSION_DIR),
)

# --------------------------------------------------------------------------- #
# services
# --------------------------------------------------------------------------- #

CANONICAL = [
    "Amazon", "AppleTVPlus", "BBCiPlayer", "DisneyPlus", "F1tv", "Globoplay",
    "GooglePlay", "Hotstar", "Hulu", "iTunes", "Jio", "Max", "MoviesAnywhere",
    "Mubi", "Netflix", "ParamountPlus", "Peacock", "RakutenTV", "SonyLiv",
    "Sunnxt", "Viu",
]
ALIASES = {
    "amzn": "Amazon", "atvp": "AppleTVPlus", "ip": "BBCiPlayer", "dsnp": "DisneyPlus",
    "glb": "Globoplay", "play": "GooglePlay", "hs": "Hotstar", "it": "iTunes",
    "ma": "MoviesAnywhere", "nf": "Netflix", "pmp": "ParamountPlus",
    "pmtp": "ParamountPlus", "pcok": "Peacock", "rktn": "RakutenTV",
    "sl": "SonyLiv", "snxt": "Sunnxt",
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
    for d in (SESSION_DIR, COOKIE_ROOT, DOWNLOAD_DIR, TEMP_DIR, CACHE_DIR, LOG_DIR, INBOX_DIR):
        d.mkdir(parents=True, exist_ok=True)

    if not VT_ENTRY.is_file():
        _warn(f"VT-PR entry not found at {VT_ENTRY}; downloads will fail")
        return
    if not VT_PY.is_file():
        _warn(f"VT venv python not found at {VT_PY}; downloads will fail")

    repo_cfg = VT_HOME / "vinetrimmer" / "vinetrimmer.yml"
    if not USER_CONFIG.exists() and repo_cfg.is_file() and not repo_cfg.is_symlink():
        shutil.copy2(repo_cfg, USER_CONFIG)

    links = [
        (VT_HOME / "Downloads", DOWNLOAD_DIR, True),
        (VT_HOME / "Temp", TEMP_DIR, True),
        (VT_HOME / "vinetrimmer" / "Cookies", COOKIE_ROOT, True),
        (VT_HOME / "vinetrimmer" / "Cache", CACHE_DIR, True),
        (VT_HOME / "vinetrimmer" / "Logs", LOG_DIR, True),
        (VT_HOME / "vinetrimmer" / "key_store.db", KEY_DB, False),
        (VT_HOME / "vinetrimmer" / "vinetrimmer.yml", USER_CONFIG, False),
    ]
    for link, target, is_dir in links:
        try:
            _relink(link, target, is_dir)
        except OSError as exc:
            _warn(f"could not link {link} -> {target}: {exc}")


def load_config() -> dict:
    try:
        with USER_CONFIG.open(encoding="utf-8") as fh:
            return yaml.safe_load(fh) or {}
    except (OSError, yaml.YAMLError):
        return {}


def save_config(cfg: dict) -> None:
    tmp = USER_CONFIG.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        yaml.safe_dump(cfg, fh, sort_keys=False, allow_unicode=True)
    tmp.replace(USER_CONFIG)


# --------------------------------------------------------------------------- #
# job model
# --------------------------------------------------------------------------- #

@dataclass
class Job:
    chat_id: int
    args: list[str]
    title: str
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
PENDING: dict[int, tuple[str, str]] = {}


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
        f"<code>{job.id}</code> · phase: <b>{job.phase}</b>",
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
    while job.proc is not None and job.proc.returncode is None:
        for path in TEMP_DIR.rglob("*"):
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

    if "Downloading:" in clean:
        job.phase = "download"
    elif clean.startswith("Muxing tracks"):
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


async def run_job(job: Job) -> None:
    job.phase = "starting"
    job.status_id = await notify(
        job.chat_id, f"🚀 starting <code>{job.id}</code>\n<code>{html.escape(' '.join(job.args))}</code>"
    )
    asyncio.create_task(pump_status(job))

    if not VT_ENTRY.is_file() or not VT_PY.is_file():
        job.phase = "failed"
        job.tail.append(f"VT missing: {VT_ENTRY} / {VT_PY}")
        await finish(job)
        return

    env = os.environ.copy()
    env.update(HOME=str(DATA_DIR), PYTHONUNBUFFERED="1", TERM="dumb", CBGRAM_RUST_CORE="1")
    env["PATH"] = f"{VT_BIN}:{env.get('PATH', '/usr/local/bin:/usr/bin:/bin')}"

    try:
        job.proc = await asyncio.create_subprocess_exec(
            str(VT_PY), str(VT_ENTRY), "dl", *job.args,
            cwd=str(VT_HOME), env=env,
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
        await finish(job)
        return

    job.files = sorted(
        (p for p in DOWNLOAD_DIR.rglob("*") if p.is_file() and p.stat().st_mtime >= job.started - 5),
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
    mkvmerge = VT_BIN / "mkvmerge"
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

        caption = f"{path.name}\n{fmt_size(size)}"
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

def cookie_path(service: str, profile: str) -> Path:
    return COOKIE_ROOT / service.lower() / f"{profile}.txt"


def validate_cookie(blob: bytes) -> tuple[bool, str]:
    if not blob:
        return False, "file is empty"
    if len(blob) > 2 * 1024 * 1024:
        return False, "file larger than 2 MiB"
    text = blob.decode("utf-8", "replace")
    if "Netscape HTTP Cookie File" not in text and "\t" not in text:
        return False, "not a Netscape cookies.txt export (use 'Get cookies.txt LOCALLY')"
    rows = [r for r in text.splitlines() if r.count("\t") >= 6 and not r.startswith("#")]
    if not rows:
        return False, "no cookie rows found"
    return True, f"{len(rows)} cookies"


def store_cookie(service: str, profile: str, blob: bytes) -> Path:
    path = cookie_path(service, profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(blob)
    mirror = COOKIE_ROOT / service / f"{profile}.txt"
    if mirror.parent != path.parent:
        mirror.parent.mkdir(parents=True, exist_ok=True)
        mirror.write_bytes(blob)
    return path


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
    ("dl", "download: /dl <vt args> <SERVICE> <id>"),
    ("list", "list tracks only"),
    ("keys", "fetch keys only"),
    ("cookie", "upload cookies for a service"),
    ("cookies", "show stored cookie sets"),
    ("delcookie", "delete stored cookies"),
    ("cfg", "show VT config"),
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


@app.on_message(filters.command("start") & filters.private)
@guard
async def cmd_start(client, message):
    cfg = load_config()
    cookies = sum(1 for _ in COOKIE_ROOT.rglob("*.txt"))
    await message.reply_text(
        "VT-PR bot online.\n\n"
        f"tag <code>{html.escape(str(cfg.get('tag')))}</code> · decrypter "
        f"<code>{html.escape(str(cfg.get('decrypter')))}</code> · cookie sets <b>{cookies}</b>\n"
        f"queue {QUEUE.qsize()} · running {len(JOBS)}\n\n"
        "1. /cookie — upload a cookies.txt for the service\n"
        "2. /dl -q 1080 AMZN <title id>\n\n"
        "/help for the full flag list",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("cookies", callback_data="ui:cookies"),
            InlineKeyboardButton("jobs", callback_data="ui:jobs"),
            InlineKeyboardButton("config", callback_data="ui:cfg"),
        ]]),
    )


@app.on_message(filters.command("help") & filters.private)
@guard
async def cmd_help(client, message):
    await message.reply_text(
        "<b>Download</b>\n"
        "<code>/dl [-q 1080] [-r HDR] [-al en] [-sl all] [-w S01E01] [--proxy xx] SERVICE ID</code>\n"
        "<code>/list ...</code> lists tracks, <code>/keys ...</code> only fetches keys.\n\n"
        "<b>Cookies</b>\n"
        "<code>/cookie</code> then pick a service and send the .txt.\n"
        "<code>/cookie AMZN profile2</code> targets a profile directly.\n"
        "Export from the service homepage with <i>Get cookies.txt LOCALLY</i>.\n\n"
        "<b>Config</b>\n"
        "<code>/cfg</code> shows the file, <code>/set decrypter mp4decrypt</code> changes a key.\n\n"
        "Speed and ETA update live while downloading and uploading."
    )


@app.on_message(filters.command("id") & filters.private)
async def cmd_id(client, message):
    await message.reply_text(f"<code>{message.from_user.id}</code>")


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
    PENDING[message.from_user.id] = (service, profile)
    await message.reply_text(
        f"send the <code>cookies.txt</code> for <b>{service}</b> profile <code>{html.escape(profile)}</code>"
    )


@app.on_message(filters.command("cookies") & filters.private)
@guard
async def cmd_cookies(client, message):
    rows = [
        f"<code>{html.escape(p.parent.name)}/{html.escape(p.stem)}</code> · {fmt_size(p.stat().st_size)}"
        for p in sorted(COOKIE_ROOT.rglob("*.txt"))
    ]
    await message.reply_text("\n".join(rows) if rows else "no cookies stored yet — /cookie")


@app.on_message(filters.command("delcookie") & filters.private)
@guard
async def cmd_delcookie(client, message):
    parts = message.text.split()[1:]
    if not parts:
        await message.reply_text("usage: /delcookie SERVICE [profile]")
        return
    service = resolve_service(parts[0])
    if not service:
        await message.reply_text("unknown service")
        return
    target = COOKIE_ROOT / service.lower()
    paths = (target / f"{parts[1]}.txt",) if len(parts) > 1 else tuple(target.glob("*.txt"))
    removed = 0
    for path in paths:
        if path.is_file():
            path.unlink()
            removed += 1
    with contextlib.suppress(OSError):
        target.rmdir()
    await message.reply_text(f"removed {removed} file(s)")


@app.on_message(filters.document & filters.private)
@guard
async def on_document(client, message):
    pending = PENDING.pop(message.from_user.id, None)
    service, profile = pending if pending else (None, "default")

    caption = (message.caption or "").split()
    if caption and caption[0].lstrip("/!").lower() == "cookie":
        if len(caption) > 1:
            service = resolve_service(caption[1])
        profile = caption[2] if len(caption) > 2 else profile
    if not service:
        await message.reply_text("which service is this for?", reply_markup=service_keyboard())
        PENDING[message.from_user.id] = ("", profile)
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

    ok, detail = validate_cookie(blob)
    if not ok:
        PENDING[message.from_user.id] = (service, profile)
        await message.reply_text(f"rejected: {detail}")
        return

    path = store_cookie(service, profile, blob)
    await message.reply_text(
        f"saved <b>{service}</b> / <code>{html.escape(profile)}</code> — {detail}\n"
        f"<code>{html.escape(str(path))}</code>"
    )


@app.on_message(filters.command(["dl", "list", "keys"]) & filters.private)
@guard
async def cmd_download(client, message):
    command = message.command[0].lower()
    split = message.text.split(None, 1)
    raw = split[1] if len(split) > 1 else ""
    if not raw.strip():
        await message.reply_text("usage: /dl [-q 1080] SERVICE ID")
        return
    try:
        args = shlex.split(raw)
    except ValueError as exc:
        await message.reply_text(f"bad quoting: {exc}")
        return
    if command == "list":
        args.append("--list")
    elif command == "keys":
        args.append("--keys")

    service = next((resolve_service(a) for a in args if resolve_service(a)), None)
    job = Job(
        chat_id=message.chat.id,
        args=args,
        title=f"{command.upper()} {service or '?'} · {' '.join(args)}",
    )
    await QUEUE.put(job)
    await message.reply_text(
        f"queued <code>{job.id}</code> (position {QUEUE.qsize()})\n<code>{html.escape(' '.join(args))}</code>"
    )


@app.on_message(filters.command("jobs") & filters.private)
@guard
async def cmd_jobs(client, message):
    if not JOBS:
        await message.reply_text(f"queue {QUEUE.qsize()} · nothing running")
        return
    lines = [
        f"<code>{j.id}</code> {j.phase} {j.done * 100 // (j.total or 1)}% · {html.escape(j.title)}"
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


def recent_files(limit: int = 15) -> list[Path]:
    files = sorted(DOWNLOAD_DIR.rglob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
    return [p for p in files if p.is_file()][:limit]


@app.on_message(filters.command("files") & filters.private)
@guard
async def cmd_files(client, message):
    files = recent_files()
    if not files:
        await message.reply_text("downloads are empty")
        return
    lines = [f"<code>{i}</code> {html.escape(p.name)} · {fmt_size(p.stat().st_size)}" for i, p in enumerate(files, 1)]
    await message.reply_text("\n".join(lines) + "\n\n/send <code>&lt;n&gt;</code>")


@app.on_message(filters.command("send") & filters.private)
@guard
async def cmd_send(client, message):
    parts = message.text.split()[1:]
    files = recent_files()
    if not parts or not parts[0].isdigit() or not 1 <= int(parts[0]) <= len(files):
        await message.reply_text("usage: /send <n> from /files")
        return
    path = files[int(parts[0]) - 1]
    job = Job(chat_id=message.chat.id, args=[], title=f"resend {path.name}", files=[path])
    JOBS[job.id] = job
    job.status_id = await notify(message.chat.id, f"uploading {html.escape(path.name)}")
    asyncio.create_task(pump_status(job))
    await deliver(job)
    job.phase = "done"
    await finish(job)


@app.on_message(filters.command("cfg") & filters.private)
@guard
async def cmd_cfg(client, message):
    cfg = load_config()
    subset = {k: cfg.get(k) for k in ("decrypter", "tag", "profiles", "cdm", "default_proxy_service")}
    await message.reply_text(f"<code>{html.escape(yaml.safe_dump(subset, sort_keys=False))}</code>")


@app.on_message(filters.command("set") & filters.private)
@guard
async def cmd_set(client, message):
    parts = message.text.split(None, 2)
    if len(parts) < 3:
        await message.reply_text("usage: /set <key> <value>  (e.g. /set tag MINE)")
        return
    cfg = load_config()
    cfg[parts[1]] = yaml.safe_load(parts[2])
    save_config(cfg)
    await message.reply_text(f"<code>{html.escape(parts[1])}</code> = <code>{html.escape(parts[2])}</code>")


@app.on_callback_query()
async def on_callback(client, query):
    data = query.data or ""
    if data.startswith("ck:"):
        PENDING[query.from_user.id] = (data[3:], "default")
        with contextlib.suppress(Exception):
            await query.message.edit_text(f"send the <code>cookies.txt</code> for <b>{data[3:]}</b>")
    elif data == "ui:cookies":
        await query.message.reply_text("pick the service:", reply_markup=service_keyboard())
    elif data == "ui:jobs":
        await query.message.reply_text(f"queue {QUEUE.qsize()} · running {len(JOBS)}")
    elif data == "ui:cfg":
        await cmd_cfg(client, query.message)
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
        f"config: data={DATA_DIR} vt={VT_HOME} py={VT_PY} "
        f"allowed={'all' if not ALLOWED else len(ALLOWED)}",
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
