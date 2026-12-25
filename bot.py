#!/usr/bin/env python3
"""
Telegram front-end for the Netflix cookie checker.

- Upload a .txt / .json cookie file or a .zip archive -> bot extracts, checks,
  and returns hit files + zipped result folders.
- Live hit notifications (with NFToken PC/Phone/TV links) come straight from
  the checker core via its own Telegram notifier.
- One job runs at a time (the core relies on cwd), queue is bounded.

The checker core (nf_checker.py) is untouched; only check_cookies() is called.
"""

import asyncio
import copy
import logging
import os
import queue
import re
import shutil
import threading
import time
import uuid
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

from dotenv import load_dotenv
from telegram import BotCommand, LinkPreviewOptions, Update
from telegram.constants import ParseMode
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

import nf_checker as nf

load_dotenv()

# ----------------------------------------------------------------------
# Environment
# ----------------------------------------------------------------------
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
_raw_admins = os.getenv("ALLOWED_USER_IDS", "").strip()
ALLOWED_USER_IDS = {int(x) for x in re.findall(r"-?\d+", _raw_admins)}
THREADS = max(1, min(300, int(os.getenv("THREADS", "30") or 30)))
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "20") or 20)
MAX_UNZIP_MB = int(os.getenv("MAX_UNZIP_MB", "200") or 200)
MAX_ARCHIVE_FILES = int(os.getenv("MAX_ARCHIVE_FILES", "3000") or 3000)
MAX_QUEUE = int(os.getenv("MAX_QUEUE", "25") or 25)
MAX_HIT_FILES = int(os.getenv("MAX_HIT_FILES", "8") or 8)
JOB_TTL_HOURS = float(os.getenv("JOB_TTL_HOURS", "6") or 6)
DISPLAY_MODE = os.getenv("DISPLAY_MODE", "log").strip().lower()
NFT_MODE = os.getenv("NFTOKEN_MODE", "both").strip().lower()
JOBS_DIR = os.getenv("JOBS_DIR", "jobs").strip() or "jobs"
PORT = os.getenv("PORT")

COOKIE_EXTS = (".txt", ".json")
PROXY_NAMES = {"proxy.txt", "proxies.txt", "proxy_list.txt"}

COMMANDS = [
    ("start", "Welcome message"),
    ("help", "How to use this bot"),
    ("status", "Queue and job status"),
    ("cancel", "Drop your queued job"),
    ("id", "Show your Telegram user ID"),
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s | %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("nfbot")

APP = None
LOOP = None
BASE_CONFIG = None
WORKER = None
JOB_QUEUE: "queue.Queue[dict]" = queue.Queue()
JOBS: dict = {}
JOBS_LOCK = threading.Lock()


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------
def esc(text) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def authorized(update: Update) -> bool:
    if not ALLOWED_USER_IDS:
        return True
    user = update.effective_user
    return bool(user and user.id in ALLOWED_USER_IDS)


def _run(coro):
    return asyncio.run_coroutine_threadsafe(coro, LOOP)


def send_text(chat_id: int, text: str) -> None:
    try:
        _run(
            APP.bot.send_message(
                chat_id,
                text,
                parse_mode=ParseMode.HTML,
                link_preview_options=LinkPreviewOptions(is_disabled=True),
            )
        ).result(timeout=90)
    except Exception as exc:  # noqa: BLE001
        log.warning("send_text failed: %s", exc)


def send_document(chat_id: int, path: str, caption: str = "") -> bool:
    try:
        with open(path, "rb") as handle:
            _run(
                APP.bot.send_document(
                    chat_id,
                    document=handle,
                    filename=os.path.basename(path),
                    caption=caption[:1000],
                    parse_mode=ParseMode.HTML,
                )
            ).result(timeout=300)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("send_document failed for %s: %s", path, exc)
        return False


def safe_extract(zip_path: str, dest: str) -> int:
    """Extract with zip-slip + size/count guards. Returns file count."""
    dest_real = os.path.realpath(dest)
    written = 0
    budget = MAX_UNZIP_MB * 1024 * 1024
    with zipfile.ZipFile(zip_path) as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if len(members) > MAX_ARCHIVE_FILES:
            raise ValueError(f"archive has {len(members)} files, limit {MAX_ARCHIVE_FILES}")
        for member in members:
            target = os.path.realpath(os.path.join(dest, member.filename))
            if not (target == dest_real or target.startswith(dest_real + os.sep)):
                continue
            budget -= member.file_size
            if budget < 0:
                raise ValueError(f"archive exceeds {MAX_UNZIP_MB} MB uncompressed")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(member) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            written += 1
    return written


def hoist_proxies(root: str, job_dir: str) -> None:
    """Pull any proxy.txt found anywhere in the tree up to the job root."""
    for cur, _dirs, files in os.walk(root):
        for name in files:
            if name.lower() in PROXY_NAMES:
                src = os.path.join(cur, name)
                dst = os.path.join(job_dir, "proxy.txt")
                if not os.path.exists(dst):
                    shutil.move(src, dst)
                else:
                    with open(src, "r", encoding="utf-8", errors="ignore") as a, \
                         open(dst, "a", encoding="utf-8") as b:
                        b.write("\n" + a.read())
                    os.remove(src)


def flatten(root: str) -> None:
    """The core scans a folder non-recursively: flatten the tree."""
    for cur, _dirs, files in os.walk(root):
        for name in files:
            src = os.path.join(cur, name)
            if os.path.dirname(src) == root:
                continue
            dst = os.path.join(root, name)
            base, ext = os.path.splitext(name)
            n = 1
            while os.path.exists(dst):
                dst = os.path.join(root, f"{base}_{n}{ext}")
                n += 1
            shutil.move(src, dst)
    for cur, _dirs, _files in os.walk(root, topdown=False):
        if cur != root and not os.listdir(cur):
            os.rmdir(cur)


def zip_dir(src: str, dest: str) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for cur, _dirs, files in os.walk(src):
            for name in files:
                path = os.path.join(cur, name)
                zf.write(path, os.path.relpath(path, os.path.dirname(src)))


def build_config(chat_id: int) -> dict:
    """Per-job config: core notifier points at this chat, NF links on."""
    cfg = copy.deepcopy(BASE_CONFIG)
    cfg.setdefault("notifications", {}).setdefault("telegram", {})
    tg = cfg["notifications"]["telegram"]
    tg.update(
        {
            "enabled": True,
            "bot_token": BOT_TOKEN,
            "chat_id": str(chat_id),
            "mode": "full",
            "plans": "all",
        }
    )
    cfg["nftoken"] = NFT_MODE if NFT_MODE in {"both", "pc", "mobile", "false"} else "both"
    cfg["add_emojis"] = "both"
    cfg.setdefault("display", {})["mode"] = (
        DISPLAY_MODE if DISPLAY_MODE in {"log", "simple"} else "log"
    )
    cfg.setdefault("performance", {})["nftoken_for_free"] = False
    return cfg


# ----------------------------------------------------------------------
# Job runner
# ----------------------------------------------------------------------
def run_job(job: dict) -> None:
    job_id = job["id"]
    chat_id = job["chat_id"]
    job_dir = os.path.join(JOBS_DIR, job_id)
    input_dir = os.path.join(job_dir, "input")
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
            count = safe_extract(upload, input_dir)
            log.info("job %s extracted %s files", job_id, count)
        else:
            shutil.copy2(upload, os.path.join(input_dir, os.path.basename(upload)))

        hoist_proxies(input_dir, job_dir)
        flatten(input_dir)

        files = sorted(
            f for f in os.listdir(input_dir) if f.lower().endswith(COOKIE_EXTS)
        )
        if not files:
            send_text(
                chat_id,
                "No <code>.txt</code> or <code>.json</code> cookie files found in that upload.",
            )
            job["state"] = "failed"
            return

        has_proxy = os.path.exists(os.path.join(job_dir, "proxy.txt"))
        send_text(
            chat_id,
            f"Checking <b>{len(files)}</b> file(s) • {THREADS} threads • "
            f"proxies: {'yes' if has_proxy else 'no'}\n"
            "Live hits will arrive as they land.",
        )

        cwd = os.getcwd()
        os.chdir(job_dir)
        try:
            nf.check_cookies(input_dir, THREADS, build_config(chat_id))
        finally:
            os.chdir(cwd)

        # ---- collect results ----
        results_root = os.path.join(job_dir, "Results")
        method_dirs = [
            os.path.join(results_root, d)
            for d in (os.listdir(results_root) if os.path.isdir(results_root) else [])
            if d.startswith("Cookies_Method_")
        ]
        active_dirs = [
            os.path.join(results_root, d)
            for d in (os.listdir(results_root) if os.path.isdir(results_root) else [])
            if d.startswith("Active_Subscriptions_")
        ]

        buckets: dict[str, int] = {}
        hit_files: list[str] = []
        for mdir in method_dirs:
            for cur, _dirs, fs in os.walk(mdir):
                label = os.path.relpath(cur, mdir)
                for name in fs:
                    if name.lower().endswith(".txt"):
                        buckets[label] = buckets.get(label, 0) + 1
                        hit_files.append(os.path.join(cur, name))

        failed_dir = os.path.join(job_dir, "failed")
        broken_dir = os.path.join(job_dir, "broken")
        failed_n = len(os.listdir(failed_dir)) if os.path.isdir(failed_dir) else 0
        broken_n = len(os.listdir(broken_dir)) if os.path.isdir(broken_dir) else 0

        total_hits = sum(buckets.values())
        lines = [f"<b>Finished</b> — {len(files)} file(s) processed"]
        if buckets:
            lines.append("")
            for label in sorted(buckets):
                lines.append(f"• {esc(label)}: <b>{buckets[label]}</b>")
        else:
            lines.append("• no valid accounts")
        if failed_n:
            lines.append(f"• failed (no cookies / dead): <b>{failed_n}</b>")
        if broken_n:
            lines.append(f"• broken (proxy / network): <b>{broken_n}</b>")
        send_text(chat_id, "\n".join(lines))

        # ---- deliver hit files ----
        for path in hit_files[:MAX_HIT_FILES]:
            send_document(chat_id, path, caption=f"<code>{esc(os.path.basename(path))}</code>")
        if len(hit_files) > MAX_HIT_FILES:
            send_text(
                chat_id,
                f"{len(hit_files) - MAX_HIT_FILES} more hit file(s) are inside the archive below.",
            )

        # ---- deliver archives ----
        for mdir in method_dirs:
            archive = os.path.join(job_dir, os.path.basename(mdir) + ".zip")
            zip_dir(mdir, archive)
            send_document(chat_id, archive, caption="All hits (by plan)")

        for adir in active_dirs:
            if not any(os.scandir(adir)):
                continue
            archive = os.path.join(job_dir, os.path.basename(adir) + ".zip")
            zip_dir(adir, archive)
            send_document(chat_id, archive, caption="Active subscriptions only")

        if total_hits == 0:
            send_text(chat_id, "No hits this run.")

        job["state"] = "done"
    except Exception as exc:  # noqa: BLE001
        log.exception("job %s crashed", job_id)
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
        except Exception:  # noqa: BLE001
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
            with JOBS_LOCK:
                for jid, job in list(JOBS.items()):
                    if job.get("finished", 0) and job["finished"] < cutoff:
                        JOBS.pop(jid, None)
        except Exception:  # noqa: BLE001
            pass


# ----------------------------------------------------------------------
# Handlers
# ----------------------------------------------------------------------
async def cmd_start(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        await update.message.reply_text("Not authorised. Ask the owner for access.")
        return
    await update.message.reply_text(
        "<b>Netflix Cookie Checker</b>\n\n"
        "Send me one of:\n"
        "• a <code>.txt</code> cookie file\n"
        "• a <code>.json</code> cookie export\n"
        "• a <code>.zip</code> with any number of them (optionally including "
        "<code>proxy.txt</code>)\n\n"
        "I check everything, send hits live with NFToken links, then hand back "
        "the hit files and a zip of the results.\n\n"
        "/help for details.",
        parse_mode=ParseMode.HTML,
    )


async def cmd_help(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    await update.message.reply_text(
        "<b>Usage</b>\n"
        "1. Send a cookie file or zip archive.\n"
        "2. Wait — hits arrive live, each with NFToken login buttons.\n"
        "3. At the end you get every hit file plus zipped result folders.\n\n"
        "Include a <code>proxy.txt</code> in the zip (any level) to route the "
        "checks through proxies. Supported proxy formats are listed at the top "
        "of a generated <code>proxy.txt</code>.\n\n"
        f"Threads per job: <b>{THREADS}</b>\n"
        f"Max upload: <b>{MAX_UPLOAD_MB} MB</b> • max unzipped: <b>{MAX_UNZIP_MB} MB</b>\n"
        f"Queue limit: <b>{MAX_QUEUE}</b>",
        parse_mode=ParseMode.HTML,
    )


async def cmd_status(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    uid = update.effective_user.id
    with JOBS_LOCK:
        mine = [j for j in JOBS.values() if j["user_id"] == uid and j["state"] in {"queued", "running"}]
        queued = sum(1 for j in JOBS.values() if j["state"] == "queued")
        running = sum(1 for j in JOBS.values() if j["state"] == "running")
    body = f"Queue: <b>{queued}</b> waiting • <b>{running}</b> running\nYour active jobs: <b>{len(mine)}</b>"
    if mine:
        body += "\n" + "\n".join(
            f"• <code>{j['id'][:8]}</code> — {j['state']} ({j['files']} file(s))" for j in mine
        )
    await update.message.reply_text(body, parse_mode=ParseMode.HTML)


async def cmd_cancel(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    uid = update.effective_user.id
    dropped = 0
    with JOBS_LOCK:
        for job in JOBS.values():
            if job["user_id"] == uid and job["state"] == "queued":
                job["cancelled"] = True
                job["state"] = "cancelled"
                dropped += 1
    await update.message.reply_text(
        f"Dropped {dropped} queued job(s). Running jobs finish normally."
        if dropped else "Nothing queued."
    )


async def cmd_id(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(f"Your ID: <code>{update.effective_user.id}</code>", parse_mode=ParseMode.HTML)


async def cmd_check(update: Update, _ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        return
    await update.message.reply_text("Send the cookie file or zip now.")


async def on_document(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not authorized(update):
        await update.message.reply_text("Not authorised.")
        return

    doc = update.message.document
    if not doc:
        return
    name = doc.file_name or "upload"
    ext = os.path.splitext(name)[1].lower()
    if ext not in COOKIE_EXTS + (".zip",):
        await update.message.reply_text("Only .txt, .json or .zip are accepted.")
        return
    if doc.file_size and doc.file_size > MAX_UPLOAD_MB * 1024 * 1024:
        await update.message.reply_text(f"Too big — limit is {MAX_UPLOAD_MB} MB.")
        return
    if JOB_QUEUE.qsize() >= MAX_QUEUE:
        await update.message.reply_text("Queue is full, try again shortly.")
        return

    job_id = uuid.uuid4().hex
    job_dir = os.path.join(JOBS_DIR, job_id)
    os.makedirs(job_dir, exist_ok=True)
    dest = os.path.join(job_dir, re.sub(r"[^\w.\-]+", "_", name))

    await update.message.chat.send_action("upload_document")
    tg_file = await doc.get_file()
    await tg_file.download_to_drive(dest)

    job = {
        "id": job_id,
        "user_id": update.effective_user.id,
        "chat_id": update.effective_chat.id,
        "path": dest,
        "ext": ext,
        "files": 1,
        "state": "queued",
        "created": time.time(),
        "cancelled": False,
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
    JOB_QUEUE.put(job)

    pos = JOB_QUEUE.qsize()
    await update.message.reply_text(
        f"Queued <code>{esc(name)}</code> — position <b>{pos}</b>.",
        parse_mode=ParseMode.HTML,
    )


# ----------------------------------------------------------------------
# Boot
# ----------------------------------------------------------------------
async def post_init(app) -> None:
    global APP, LOOP, BASE_CONFIG, WORKER
    APP = app
    LOOP = asyncio.get_running_loop()
    BASE_CONFIG = nf.load_config()[0]
    os.makedirs(JOBS_DIR, exist_ok=True)

    await app.bot.set_my_commands([BotCommand(c, d) for c, d in COMMANDS])
    log.info("commands registered")

    WORKER = threading.Thread(target=worker_loop, name="nf-worker", daemon=True)
    WORKER.start()
    threading.Thread(target=janitor_loop, name="nf-janitor", daemon=True).start()


def start_health_server() -> None:
    if not PORT:
        return

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"ok")

        def log_message(self, *_a):
            pass

    def serve():
        HTTPServer(("0.0.0.0", int(PORT)), Handler).serve_forever()

    threading.Thread(target=serve, name="health", daemon=True).start()
    log.info("health server on :%s", PORT)


def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is not set")
    if not ALLOWED_USER_IDS:
        log.warning("ALLOWED_USER_IDS empty — bot is open to everyone")

    start_health_server()
    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .concurrent_updates(True)
        .build()
    )
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(CommandHandler("check", cmd_check))
    app.add_handler(MessageHandler(filters.Document.ALL, on_document))

    log.info("polling started (threads=%s)", THREADS)
    app.run_polling(allowed_updates=["message"], drop_pending_updates=True)


if __name__ == "__main__":
    main()
