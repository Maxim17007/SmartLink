import asyncio
import json
import logging
import sqlite3
from datetime import datetime, date
from typing import List, Optional, Dict, Any

import aiosqlite
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import ChatJoinRequest, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery, InputMediaPhoto
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter, TelegramBadRequest
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext

# --- CONFIGURATION ---
# IMPORTANT: Replace these with your actual token and admin IDs
BOT_TOKEN = "BOT_TOKEN_PLACEHOLDER"
ADMIN_IDS = [] # [12345678, 87654321]

DB_NAME = "bot.db"
CREATIVES_FILE = "creatives.json"

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler("bot.log"),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# --- DATABASE LOGIC ---
async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        # Table for general statistics
        await db.execute("""
            CREATE TABLE IF NOT EXISTS stats (
                date TEXT PRIMARY KEY,
                received_today INTEGER DEFAULT 0
            )
        """)
        # Table for overall statistics
        await db.execute("""
            CREATE TABLE IF NOT EXISTS overall_stats (
                key TEXT PRIMARY KEY,
                value INTEGER DEFAULT 0
            )
        """)
        # Initialize overall stats if not present
        await db.execute("INSERT OR IGNORE INTO overall_stats (key, value) VALUES ('total_received', 0)")
        await db.execute("INSERT OR IGNORE INTO overall_stats (key, value) VALUES ('total_blocked', 0)")

        # Table for processed users (to avoid duplicate funnels)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS processed_users (
                user_id INTEGER PRIMARY KEY,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # System settings
        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        await db.commit()

async def increment_received():
    today = date.today().isoformat()
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT OR IGNORE INTO stats (date, received_today) VALUES (?, 0)", (today,))
        await db.execute("UPDATE stats SET received_today = received_today + 1 WHERE date = ?", (today,))
        await db.execute("UPDATE overall_stats SET value = value + 1 WHERE key = 'total_received'")
        await db.commit()

async def increment_blocked():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("UPDATE overall_stats SET value = value + 1 WHERE key = 'total_blocked'")
        await db.commit()

async def get_stats():
    today = date.today().isoformat()
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT received_today FROM stats WHERE date = ?", (today,)) as cursor:
            row = await cursor.fetchone()
            today_count = row[0] if row else 0

        async with db.execute("SELECT value FROM overall_stats WHERE key = 'total_received'") as cursor:
            row = await cursor.fetchone()
            total_received = row[0] if row else 0

        async with db.execute("SELECT value FROM overall_stats WHERE key = 'total_blocked'") as cursor:
            row = await cursor.fetchone()
            total_blocked = row[0] if row else 0

    return today_count, total_received, total_blocked

async def is_user_processed(user_id: int) -> bool:
    async with aiosqlite.connect(DB_NAME) as db:
        async with db.execute("SELECT 1 FROM processed_users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            return row is not None

async def mark_user_processed(user_id: int):
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("INSERT OR IGNORE INTO processed_users (user_id) VALUES (?)", (user_id,))
        await db.commit()

# --- CACHE ---
_creatives_cache = None

# --- CREATIVE MANAGEMENT ---
def load_creatives() -> Dict[str, Any]:
    global _creatives_cache
    if _creatives_cache is not None:
        return _creatives_cache
    try:
        with open(CREATIVES_FILE, 'r') as f:
            _creatives_cache = json.load(f)
            return _creatives_cache
    except (FileNotFoundError, json.JSONDecodeError):
        _creatives_cache = {"delay_seconds": 5, "active": True, "creatives": []}
        return _creatives_cache

def save_creatives(data: Dict[str, Any]):
    global _creatives_cache
    _creatives_cache = data
    with open(CREATIVES_FILE, 'w') as f:
        json.dump(data, f, indent=2)

# Global lock for users
user_locks: Dict[int, asyncio.Lock] = {}

def get_user_lock(user_id: int) -> asyncio.Lock:
    if user_id not in user_locks:
        user_locks[user_id] = asyncio.Lock()
    return user_locks[user_id]

# --- FUNNEL LOGIC ---
async def run_funnel(bot: Bot, user_id: int):
    lock = get_user_lock(user_id)
    if lock.locked():
        logger.info(f"Funnel already running for user {user_id}. Skipping.")
        return

    async with lock:
        if await is_user_processed(user_id):
            logger.info(f"User {user_id} already processed. Skipping.")
            return

        await mark_user_processed(user_id)

        data = load_creatives()
        if not data.get("active", True):
            logger.info(f"Campaign is inactive. Skipping funnel for user {user_id}.")
            return

        creatives = data.get("creatives", [])
        delay = data.get("delay_seconds", 5)

        logger.info(f"Starting funnel for user {user_id} with {len(creatives)} creatives.")

        for creative in creatives:
            try:
                text = creative.get("text", "")
                photo = creative.get("photo")
                buttons = creative.get("buttons", [])

                kb_builder = InlineKeyboardBuilder()
                for btn in buttons:
                    kb_builder.row(InlineKeyboardButton(text=btn["text"], url=btn["url"]))

                if photo:
                    await bot.send_photo(
                        chat_id=user_id,
                        photo=photo,
                        caption=text,
                        reply_markup=kb_builder.as_markup()
                    )
                else:
                    await bot.send_message(
                        chat_id=user_id,
                        text=text,
                        reply_markup=kb_builder.as_markup()
                    )

                await increment_received()
                logger.info(f"Sent creative {creative.get('id')} to user {user_id}")

                # Wait before next creative
                await asyncio.sleep(delay)

            except TelegramForbiddenError:
                logger.warning(f"User {user_id} blocked the bot.")
                await increment_blocked()
                break # Stop funnel if blocked
            except TelegramRetryAfter as e:
                logger.warning(f"Flood limit hit. Waiting for {e.retry_after} seconds.")
                await asyncio.sleep(e.retry_after)
                # We could retry sending the current creative here, but for simplicity we continue or break
                # Let's try to send the same creative again after the wait
                continue
            except Exception as e:
                logger.error(f"Error sending creative to {user_id}: {e}")
                # Continue to next creative or break? For production stability, we usually break if it's a persistent error
                # but for transient network errors, maybe continue.
                continue

        logger.info(f"Finished funnel for user {user_id}")

# --- ADMIN STATES ---
class AdminStates(StatesGroup):
    waiting_for_creative_text = State()
    waiting_for_creative_photo = State()
    waiting_for_creative_buttons = State()
    waiting_for_delay = State()

# --- HANDLERS ---

async def cmd_admin(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return

    await show_admin_panel(message)

async def show_admin_panel(message: types.Message | CallbackQuery):
    data = load_creatives()
    active_str = "✅ ON" if data.get("active", True) else "❌ OFF"
    delay = data.get("delay_seconds", 5)

    today, total, blocked = await get_stats()

    text = (
        f"<b>Admin Panel</b>\n\n"
        f"Campaign Status: {active_str}\n"
        f"Message Delay: {delay}s\n\n"
        f"<b>Statistics:</b>\n"
        f"Received Today: {today}\n"
        f"Total Received: {total}\n"
        f"Total Blocked: {blocked}\n"
    )

    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="Toggle Campaign", callback_data="admin_toggle"))
    builder.row(
        InlineKeyboardButton(text="Delay -1s", callback_data="admin_delay_minus"),
        InlineKeyboardButton(text="Delay +1s", callback_data="admin_delay_plus")
    )
    builder.row(InlineKeyboardButton(text="Manage Creatives", callback_data="admin_creatives"))
    builder.row(InlineKeyboardButton(text="Test Funnel", callback_data="admin_test"))
    builder.row(InlineKeyboardButton(text="Refresh Stats", callback_data="admin_refresh"))

    if isinstance(message, types.Message):
        await message.answer(text, reply_markup=builder.as_markup(), parse_mode="HTML")
    else:
        # Try to edit text, if it fails because it was a photo, delete and send new
        try:
            await message.message.edit_text(text, reply_markup=builder.as_markup(), parse_mode="HTML")
        except TelegramBadRequest:
            await message.message.answer(text, reply_markup=builder.as_markup(), parse_mode="HTML")
            await message.message.delete()

# --- CALLBACK HANDLERS ---

async def handle_admin_callbacks(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        return

    data = load_creatives()

    if callback.data == "admin_toggle":
        data["active"] = not data.get("active", True)
        save_creatives(data)
        await show_admin_panel(callback)

    elif callback.data == "admin_delay_minus":
        data["delay_seconds"] = max(1, data.get("delay_seconds", 5) - 1)
        save_creatives(data)
        await show_admin_panel(callback)

    elif callback.data == "admin_delay_plus":
        data["delay_seconds"] = data.get("delay_seconds", 5) + 1
        save_creatives(data)
        await show_admin_panel(callback)

    elif callback.data == "admin_creatives":
        await show_creatives_list(callback)

    elif callback.data == "admin_test":
        await callback.answer("Starting test funnel...")
        asyncio.create_task(run_funnel(callback.bot, callback.from_user.id))

    elif callback.data == "admin_refresh":
        await show_admin_panel(callback)

    elif callback.data == "admin_add_creative":
        await callback.message.answer("Enter creative text:")
        await state.set_state(AdminStates.waiting_for_creative_text)
        await callback.answer()

    elif callback.data.startswith("admin_del_"):
        c_id = int(callback.data.split("_")[2])
        data["creatives"] = [c for c in data["creatives"] if c["id"] != c_id]
        save_creatives(data)
        await show_creatives_list(callback)

    elif callback.data.startswith("admin_up_"):
        c_id = int(callback.data.split("_")[2])
        creatives = data["creatives"]
        for i, c in enumerate(creatives):
            if c["id"] == c_id and i > 0:
                creatives[i], creatives[i-1] = creatives[i-1], creatives[i]
                break
        save_creatives(data)
        await show_creatives_list(callback)

    elif callback.data.startswith("admin_down_"):
        c_id = int(callback.data.split("_")[2])
        creatives = data["creatives"]
        for i, c in enumerate(creatives):
            if c["id"] == c_id and i < len(creatives) - 1:
                creatives[i], creatives[i+1] = creatives[i+1], creatives[i]
                break
        save_creatives(data)
        await show_creatives_list(callback)

    elif callback.data.startswith("admin_view_"):
        c_id = int(callback.data.split("_")[2])
        creative = next((c for c in data["creatives"] if c["id"] == c_id), None)
        if creative:
            text = f"<b>Creative #{c_id}</b>\n\n{creative['text']}"
            if creative['buttons']:
                text += "\n\n<b>Buttons:</b>\n"
                for b in creative['buttons']:
                    text += f"- {b['text']} ({b['url']})\n"

            builder = InlineKeyboardBuilder()
            builder.row(InlineKeyboardButton(text="⬅️ Back", callback_data="admin_creatives"))

            if creative['photo']:
                await callback.message.answer_photo(
                    creative['photo'],
                    caption=text,
                    reply_markup=builder.as_markup(),
                    parse_mode="HTML"
                )
                await callback.message.delete()
            else:
                await callback.message.edit_text(
                    text,
                    reply_markup=builder.as_markup(),
                    parse_mode="HTML"
                )

    elif callback.data == "admin_main":
        await show_admin_panel(callback)

async def show_creatives_list(callback: CallbackQuery):
    data = load_creatives()
    creatives = data.get("creatives", [])

    text = "<b>Manage Creatives</b>\n\n"
    if not creatives:
        text += "No creatives added yet."

    builder = InlineKeyboardBuilder()
    for i, c in enumerate(creatives):
        short_text = (c['text'][:30] + '..') if len(c['text']) > 30 else c['text']
        builder.row(InlineKeyboardButton(text=f"{i+1}. {short_text}", callback_data=f"admin_view_{c['id']}"))
        builder.row(
            InlineKeyboardButton(text="⬆️", callback_data=f"admin_up_{c['id']}"),
            InlineKeyboardButton(text="⬇️", callback_data=f"admin_down_{c['id']}"),
            InlineKeyboardButton(text="🗑️", callback_data=f"admin_del_{c['id']}")
        )

    builder.row(InlineKeyboardButton(text="➕ Add Creative", callback_data="admin_add_creative"))
    builder.row(InlineKeyboardButton(text="⬅️ Back", callback_data="admin_main"))

    try:
        await callback.message.edit_text(text, reply_markup=builder.as_markup(), parse_mode="HTML")
    except TelegramBadRequest:
        await callback.message.answer(text, reply_markup=builder.as_markup(), parse_mode="HTML")
        await callback.message.delete()

# --- FSM HANDLERS FOR ADDING CREATIVE ---

async def process_creative_text(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    await state.update_data(text=message.text)
    await message.answer("Send photo for creative or send /skip")
    await state.set_state(AdminStates.waiting_for_creative_photo)

async def process_creative_photo(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    photo = None
    if message.photo:
        photo = message.photo[-1].file_id
    elif message.text == "/skip":
        photo = None
    else:
        await message.answer("Please send a photo or /skip")
        return

    await state.update_data(photo=photo)
    await message.answer(
        "Enter buttons in format: `Text - URL` (one per line) or send /skip",
        parse_mode="Markdown"
    )
    await state.set_state(AdminStates.waiting_for_creative_buttons)

async def process_creative_buttons(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return

    buttons = []
    if message.text != "/skip":
        lines = message.text.split("\n")
        for line in lines:
            if " - " in line:
                btn_text, url = line.split(" - ", 1)
                buttons.append({"text": btn_text.strip(), "url": url.strip()})

    user_data = await state.get_data()
    data = load_creatives()

    new_id = 1
    if data["creatives"]:
        new_id = max(c["id"] for c in data["creatives"]) + 1

    new_creative = {
        "id": new_id,
        "text": user_data["text"],
        "photo": user_data["photo"],
        "buttons": buttons
    }

    data["creatives"].append(new_creative)
    save_creatives(data)

    await message.answer("Creative added successfully!")
    await state.clear()
    # Triggering back to admin panel or creatives list
    # Since we don't have a message here, we can just send the command again or a simple message
    await message.answer("Use /admin to go back to the panel.")

# --- JOIN REQUEST HANDLER ---

async def on_join_request(request: ChatJoinRequest):
    logger.info(f"Join request received from user {request.from_user.id} in chat {request.chat.id}")
    # We DO NOT approve or reject as per requirements.
    # Start the funnel
    asyncio.create_task(run_funnel(request.bot, request.from_user.id))

# --- MAIN ---

async def main():
    await init_db()

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()

    # Register handlers
    dp.chat_join_request.register(on_join_request)
    dp.message.register(cmd_admin, Command("admin"))

    # Callback handlers
    dp.callback_query.register(handle_admin_callbacks)

    # FSM handlers
    dp.message.register(process_creative_text, AdminStates.waiting_for_creative_text)
    dp.message.register(process_creative_photo, AdminStates.waiting_for_creative_photo)
    dp.message.register(process_creative_photo, AdminStates.waiting_for_creative_photo, F.photo)
    dp.message.register(process_creative_buttons, AdminStates.waiting_for_creative_buttons)

    logger.info("Bot started polling...")
    try:
        await dp.start_polling(bot)
    finally:
        await bot.session.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")
