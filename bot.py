#!/usr/bin/env python3
import os
from dotenv import load_dotenv
from telethon import Button, TelegramClient, events
from telethon.tl.functions.bots import SetBotCommandsRequest
from telethon.tl.types import BotCommand, BotCommandScopeDefault

from nf_generator import (
    HITS_FILE,
    OUTPUT_FILE,
    PROXIES_FILE,
    ensure_hits_file,
    load_hit_entries,
    load_proxies,
    process_hits,
)

load_dotenv()

API_ID = int(os.environ["API_ID"])
API_HASH = os.environ["API_HASH"]
BOT_TOKEN = os.environ["BOT_TOKEN"]

client = TelegramClient("nf_bot_session", API_ID, API_HASH)


def main_menu_buttons():
    return [
        [Button.inline("Convert Hits -> NF Links", data=b"convert_hits")],
        [
            Button.inline("Load Hits Status", data=b"hits_status"),
            Button.inline("Proxies Status", data=b"proxies_status"),
        ],
        [Button.inline("Download nf_links.txt", data=b"get_links_file")],
    ]


async def register_bot_commands():
    commands = [
        BotCommand(command="start", description="Open NF Token Generator menu"),
        BotCommand(command="convert", description="Load netflix_hits.txt & generate NF links"),
        BotCommand(command="hits", description="Show loaded accounts from netflix_hits.txt"),
        BotCommand(command="proxies", description="Show loaded proxies from proxies.txt"),
        BotCommand(command="links", description="Send generated nf_links.txt file"),
    ]
    await client(
        SetBotCommandsRequest(
            scope=BotCommandScopeDefault(),
            lang_code="",
            commands=commands,
        )
    )


async def run_conversion_text() -> str:
    if not ensure_hits_file(HITS_FILE):
        return f"`{HITS_FILE}` was missing, so a template was created. Add your hits and try again."

    entries = load_hit_entries(HITS_FILE)
    if not entries:
        return f"No valid `NetflixId` entries found in `{HITS_FILE}`."

    results = process_hits(HITS_FILE, PROXIES_FILE, OUTPUT_FILE)
    lines = [f"**Processed {len(results)} hit(s):**\n"]
    for idx, r in enumerate(results, 1):
        if r["status"] == "ok":
            lines.append(
                f"{idx}. **OK** (`{r['label']}`)\n"
                f"   `{r['link']}`\n"
                f"   Expires: `{r['expires']}`"
            )
        else:
            lines.append(f"{idx}. **FAIL** (`{r['label']}`): `{r['error']}`")

    text = "\n\n".join(lines)
    return text[:4000]


@client.on(events.NewMessage(pattern=r"^/start$"))
async def handle_start(event):
    await event.respond(
        "**Netflix Hit -> NF Token Link Generator**\n\n"
        "Use the buttons below or send a `.txt` hits/proxies file to update them.",
        buttons=main_menu_buttons(),
    )


@client.on(events.NewMessage(pattern=r"^/convert$"))
async def handle_convert(event):
    msg = await event.respond("Loading `netflix_hits.txt` and generating NF links...")
    summary = await run_conversion_text()
    await msg.edit(summary, buttons=main_menu_buttons(), link_preview=False)


@client.on(events.NewMessage(pattern=r"^/hits$"))
async def handle_hits(event):
    ensure_hits_file(HITS_FILE)
    entries = load_hit_entries(HITS_FILE)
    await event.respond(
        f"**Loaded Hits (`{HITS_FILE}`):** `{len(entries)}` valid account(s) with `NetflixId`.",
        buttons=main_menu_buttons(),
    )


@client.on(events.NewMessage(pattern=r"^/proxies$"))
async def handle_proxies(event):
    proxies = load_proxies(PROXIES_FILE)
    await event.respond(
        f"**Loaded Proxies (`{PROXIES_FILE}`):** `{len(proxies)}` active proxy(ies).",
        buttons=main_menu_buttons(),
    )


@client.on(events.NewMessage(pattern=r"^/links$"))
async def handle_links(event):
    if not os.path.exists(OUTPUT_FILE):
        await event.respond(f"`{OUTPUT_FILE}` does not exist yet.", buttons=main_menu_buttons())
        return
    await event.respond(file=OUTPUT_FILE, message="Here are your generated NF links:", buttons=main_menu_buttons())


@client.on(events.NewMessage(func=lambda e: bool(e.file and e.file.name)))
async def handle_file_upload(event):
    filename = (event.file.name or "").lower()
    if filename == HITS_FILE:
        await event.download_media(file=HITS_FILE)
        entries = load_hit_entries(HITS_FILE)
        await event.respond(
            f"Updated `{HITS_FILE}` (`{len(entries)}` valid hit(s) detected).",
            buttons=main_menu_buttons(),
        )
    elif filename == PROXIES_FILE:
        await event.download_media(file=PROXIES_FILE)
        proxies = load_proxies(PROXIES_FILE)
        await event.respond(
            f"Updated `{PROXIES_FILE}` (`{len(proxies)}` proxy(ies) loaded).",
            buttons=main_menu_buttons(),
        )


@client.on(events.CallbackQuery)
async def handle_callback(event):
    data = event.data
    if data == b"convert_hits":
        await event.answer("Converting hits...")
        summary = await run_conversion_text()
        await event.edit(summary, buttons=main_menu_buttons(), link_preview=False)
    elif data == b"hits_status":
        ensure_hits_file(HITS_FILE)
        entries = load_hit_entries(HITS_FILE)
        await event.edit(
            f"**Loaded Hits (`{HITS_FILE}`):** `{len(entries)}` valid account(s).",
            buttons=main_menu_buttons(),
        )
    elif data == b"proxies_status":
        proxies = load_proxies(PROXIES_FILE)
        await event.edit(
            f"**Loaded Proxies (`{PROXIES_FILE}`):** `{len(proxies)}` active proxy(ies).",
            buttons=main_menu_buttons(),
        )
    elif data == b"get_links_file":
        if os.path.exists(OUTPUT_FILE):
            await event.answer("Sending nf_links.txt...")
            await event.respond(file=OUTPUT_FILE, buttons=main_menu_buttons())
        else:
            await event.answer("No nf_links.txt found yet.", alert=True)


async def start_bot():
    await client.start(bot_token=BOT_TOKEN)
    await register_bot_commands()
    print("Bot is running and commands are registered.")
    await client.run_until_disconnected()


if __name__ == "__main__":
    client.loop.run_until_complete(start_bot())
