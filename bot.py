import logging
import asyncio
import json
import os
from datetime import datetime
from typing import List, Optional, Dict, Any

import aiosqlite
import aiofiles
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter

# --- CONFIGURATION ---
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN")
ADMIN_IDS = [int(admin_id) for admin_id in os.getenv("ADMIN_IDS", "123456789").split(",") if admin_id]
DB_PATH = "bot.db"
CREATIVES_FILE = "creatives.json"

# --- LOGGING ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# --- GLOBAL DATABASE CONNECTION ---
_db: Optional[aiosqlite.Connection] = None

async def get_db() -> aiosqlite.Connection:
    global _db
    if _db is None:
        _db = await aiosqlite.connect(DB_PATH)
    return _db

async def close_db():
    global _db
    if _db:
        await _db.close()
        _db = None

# --- DATABASE LOGIC ---
async def init_db():
    db = await get_db()
    await db.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS daily_stats (
            date TEXT PRIMARY KEY,
            received INTEGER DEFAULT 0
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS processed_users (
            user_id INTEGER PRIMARY KEY,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)
    await db.execute("""
        CREATE TABLE IF NOT EXISTS global_stats (
            key TEXT PRIMARY KEY,
            value INTEGER DEFAULT 0
        )
    """)
    await db.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", ("active", "True"))
    await db.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", ("delay_seconds", "5"))
    await db.execute("INSERT OR IGNORE INTO global_stats (key, value) VALUES (?, ?)", ("total_received", 0))
    await db.execute("INSERT OR IGNORE INTO global_stats (key, value) VALUES (?, ?)", ("total_blocked", 0))
    await db.commit()

async def get_setting(key, default=None):
    db = await get_db()
    async with db.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cursor:
        row = await cursor.fetchone()
        return row[0] if row else default

async def set_setting(key, value):
    db = await get_db()
    await db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
    await db.commit()

async def is_user_processed(user_id):
    db = await get_db()
    async with db.execute("SELECT 1 FROM processed_users WHERE user_id = ?", (user_id,)) as cursor:
        return await cursor.fetchone() is not None

async def mark_user_processed(user_id):
    db = await get_db()
    await db.execute("INSERT OR IGNORE INTO processed_users (user_id) VALUES (?)", (user_id,))
    await db.commit()

async def increment_received():
    today = datetime.now().strftime("%Y-%m-%d")
    db = await get_db()
    await db.execute("INSERT OR IGNORE INTO daily_stats (date, received) VALUES (?, 0)", (today,))
    await db.execute("UPDATE daily_stats SET received = received + 1 WHERE date = ?", (today,))
    await db.execute("UPDATE global_stats SET value = value + 1 WHERE key = ?", ("total_received",))
    await db.commit()

async def increment_blocked():
    db = await get_db()
    await db.execute("UPDATE global_stats SET value = value + 1 WHERE key = ?", ("total_blocked",))
    await db.commit()

async def get_stats():
    today = datetime.now().strftime("%Y-%m-%d")
    db = await get_db()
    async with db.execute("SELECT received FROM daily_stats WHERE date = ?", (today,)) as cursor:
        row = await cursor.fetchone()
        today_received = row[0] if row else 0
    async with db.execute("SELECT key, value FROM global_stats") as cursor:
        rows = await cursor.fetchall()
        stats = {row[0]: row[1] for row in rows}
    return {
        "today_received": today_received,
        "total_received": stats.get("total_received", 0),
        "total_blocked": stats.get("total_blocked", 0)
    }

# --- CREATIVES LOGIC ---
async def load_creatives():
    if not os.path.exists(CREATIVES_FILE):
        return {"delay_seconds": 5, "active": True, "creatives": []}
    async with aiofiles.open(CREATIVES_FILE, mode='r') as f:
        content = await f.read()
        return json.loads(content)

async def save_creatives(data):
    async with aiofiles.open(CREATIVES_FILE, mode='w') as f:
        content = json.dumps(data, indent=2)
        await f.write(content)

# --- BOT SETUP ---
bot = Bot(token=BOT_TOKEN) if "YOUR_BOT_TOKEN" not in BOT_TOKEN else None
dp = Dispatcher()

# --- FUNNEL LOGIC ---
user_locks = {}

async def run_funnel(user_id: int, test_mode: bool = False):
    if not test_mode:
        if await is_user_processed(user_id):
            return
        await mark_user_processed(user_id)

    if user_id in user_locks:
        return
    user_locks[user_id] = True

    try:
        logger.info(f"Starting funnel for user {user_id}")
        config = await load_creatives()
        is_active = await get_setting("active", "True") == "True"
        if not is_active and not test_mode:
            logger.info("Campaign is inactive, skipping funnel.")
            return

        creatives = config.get("creatives", [])
        delay = int(await get_setting("delay_seconds", config.get("delay_seconds", 5)))

        for creative in creatives:
            try:
                kb = InlineKeyboardBuilder()
                for btn in creative.get("buttons", []):
                    kb.button(text=btn["text"], url=btn["url"])
                kb.adjust(1)

                if creative.get("photo"):
                    await bot.send_photo(
                        chat_id=user_id,
                        photo=creative["photo"],
                        caption=creative["text"],
                        reply_markup=kb.as_markup()
                    )
                else:
                    await bot.send_message(
                        chat_id=user_id,
                        text=creative["text"],
                        reply_markup=kb.as_markup()
                    )

                if not test_mode:
                    await increment_received()
                logger.info(f"Message sent to {user_id}")
                await asyncio.sleep(delay)

            except TelegramForbiddenError:
                logger.warning(f"User {user_id} blocked the bot.")
                await increment_blocked()
                break
            except TelegramRetryAfter as e:
                logger.warning(f"Flood limit reached. Waiting {e.retry_after}s")
                await asyncio.sleep(e.retry_after)
            except Exception as e:
                logger.error(f"Error sending message to {user_id}: {e}")
                if "user is deactivated" in str(e).lower():
                    break
    finally:
        user_locks.pop(user_id, None)

# --- ADMIN STATES ---
class AdminStates(StatesGroup):
    waiting_for_creative_text = State()
    waiting_for_creative_photo = State()
    waiting_for_creative_buttons = State()
    waiting_for_delay = State()

# --- ADMIN KEYBOARDS ---
async def get_admin_main_kb():
    is_active = await get_setting("active", "True") == "True"
    status_text = "🟢 Active" if is_active else "🔴 Inactive"

    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text=f"Campaign: {status_text}", callback_data="toggle_campaign"))
    builder.row(InlineKeyboardButton(text="📝 Manage Creatives", callback_data="manage_creatives"))
    builder.row(InlineKeyboardButton(text="⏳ Adjust Delay", callback_data="adjust_delay"))
    builder.row(InlineKeyboardButton(text="📊 View Statistics", callback_data="view_stats"))
    builder.row(InlineKeyboardButton(text="🧪 Test Funnel", callback_data="test_funnel"))
    return builder.as_markup()

# --- HANDLERS ---
@dp.message(Command("admin"), F.from_user.id.in_(ADMIN_IDS))
async def admin_panel(message: types.Message):
    await message.answer("Welcome to the Admin Panel. Select an option:", reply_markup=await get_admin_main_kb())

@dp.callback_query(F.data == "toggle_campaign", F.from_user.id.in_(ADMIN_IDS))
async def toggle_campaign(callback: types.CallbackQuery):
    current = await get_setting("active", "True") == "True"
    new_status = not current
    await set_setting("active", str(new_status))
    await callback.answer(f"Campaign is now {'Active' if new_status else 'Inactive'}")
    await callback.message.edit_reply_markup(reply_markup=await get_admin_main_kb())

@dp.callback_query(F.data == "back_to_main", F.from_user.id.in_(ADMIN_IDS))
async def back_to_main(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("Welcome to the Admin Panel. Select an option:", reply_markup=await get_admin_main_kb())

# --- CREATIVES MANAGEMENT ---
async def get_creatives_kb():
    config = await load_creatives()
    builder = InlineKeyboardBuilder()
    for i, c in enumerate(config["creatives"]):
        builder.row(InlineKeyboardButton(text=f"Creative {i+1}: {c['text'][:20]}...", callback_data=f"edit_creative_{i}"))

    builder.row(InlineKeyboardButton(text="➕ Add Creative", callback_data="add_creative"))
    builder.row(InlineKeyboardButton(text="⬅️ Back", callback_data="back_to_main"))
    return builder.as_markup()

@dp.callback_query(F.data == "manage_creatives", F.from_user.id.in_(ADMIN_IDS))
async def manage_creatives(callback: types.CallbackQuery):
    await callback.message.edit_text("Manage your message funnel creatives:", reply_markup=await get_creatives_kb())

@dp.callback_query(F.data.startswith("edit_creative_"), F.from_user.id.in_(ADMIN_IDS))
async def edit_creative_menu(callback: types.CallbackQuery):
    idx = int(callback.data.split("_")[-1])
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="🗑 Delete", callback_data=f"delete_creative_{idx}"))
    builder.row(InlineKeyboardButton(text="⬆️ Move Up", callback_data=f"move_up_{idx}"))
    builder.row(InlineKeyboardButton(text="⬇️ Move Down", callback_data=f"move_down_{idx}"))
    builder.row(InlineKeyboardButton(text="⬅️ Back", callback_data="manage_creatives"))
    await callback.message.edit_text(f"Editing Creative {idx+1}. Select an action:", reply_markup=builder.as_markup())

@dp.callback_query(F.data.startswith("delete_creative_"), F.from_user.id.in_(ADMIN_IDS))
async def delete_creative(callback: types.CallbackQuery):
    idx = int(callback.data.split("_")[-1])
    config = await load_creatives()
    if 0 <= idx < len(config["creatives"]):
        config["creatives"].pop(idx)
        await save_creatives(config)
        await callback.answer("Creative deleted.")
    await manage_creatives(callback)

@dp.callback_query(F.data.startswith("move_up_"), F.from_user.id.in_(ADMIN_IDS))
async def move_up(callback: types.CallbackQuery):
    idx = int(callback.data.split("_")[-1])
    if idx > 0:
        config = await load_creatives()
        config["creatives"][idx], config["creatives"][idx-1] = config["creatives"][idx-1], config["creatives"][idx]
        await save_creatives(config)
        await callback.answer("Moved up.")
    await manage_creatives(callback)

@dp.callback_query(F.data.startswith("move_down_"), F.from_user.id.in_(ADMIN_IDS))
async def move_down(callback: types.CallbackQuery):
    idx = int(callback.data.split("_")[-1])
    config = await load_creatives()
    if idx < len(config["creatives"]) - 1:
        config["creatives"][idx], config["creatives"][idx+1] = config["creatives"][idx+1], config["creatives"][idx]
        await save_creatives(config)
        await callback.answer("Moved down.")
    await manage_creatives(callback)

@dp.callback_query(F.data == "add_creative", F.from_user.id.in_(ADMIN_IDS))
async def add_creative_start(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text("Enter creative text:")
    await state.set_state(AdminStates.waiting_for_creative_text)

@dp.message(AdminStates.waiting_for_creative_text, F.from_user.id.in_(ADMIN_IDS))
async def add_creative_text(message: types.Message, state: FSMContext):
    await state.update_data(text=message.text)
    await message.answer("Enter photo URL (or send a photo, or type 'none'):")
    await state.set_state(AdminStates.waiting_for_creative_photo)

@dp.message(AdminStates.waiting_for_creative_photo, F.from_user.id.in_(ADMIN_IDS))
async def add_creative_photo(message: types.Message, state: FSMContext):
    if message.photo:
        photo = message.photo[-1].file_id
    elif message.text:
        photo = None if message.text.lower() == 'none' else message.text
    else:
        await message.answer("Please send a photo or a URL/text 'none'.")
        return
    await state.update_data(photo=photo)
    await message.answer("Enter buttons in format: 'Text - URL' (one per line, or 'none'):")
    await state.set_state(AdminStates.waiting_for_creative_buttons)

@dp.message(AdminStates.waiting_for_creative_buttons, F.from_user.id.in_(ADMIN_IDS))
async def add_creative_finish(message: types.Message, state: FSMContext):
    buttons_raw = message.text
    buttons = []
    if buttons_raw.lower() != 'none':
        for line in buttons_raw.split('\n'):
            if ' - ' in line:
                text, url = line.split(' - ', 1)
                buttons.append({"text": text.strip(), "url": url.strip()})

    data = await state.get_data()
    config = await load_creatives()
    new_creative = {
        "id": len(config["creatives"]) + 1,
        "text": data["text"],
        "photo": data["photo"],
        "buttons": buttons
    }
    config["creatives"].append(new_creative)
    await save_creatives(config)

    await state.clear()
    await message.answer("Creative added successfully!", reply_markup=await get_creatives_kb())

# --- DELAY ADJUSTMENT ---
@dp.callback_query(F.data == "adjust_delay", F.from_user.id.in_(ADMIN_IDS))
async def adjust_delay_start(callback: types.CallbackQuery, state: FSMContext):
    current_delay = await get_setting("delay_seconds", "5")
    await callback.message.edit_text(f"Current delay is {current_delay}s. Enter new delay (seconds):")
    await state.set_state(AdminStates.waiting_for_delay)

@dp.message(AdminStates.waiting_for_delay, F.from_user.id.in_(ADMIN_IDS))
async def adjust_delay_finish(message: types.Message, state: FSMContext):
    if message.text.isdigit():
        new_delay = int(message.text)
        await set_setting("delay_seconds", str(new_delay))
        await message.answer(f"Delay updated to {new_delay}s.", reply_markup=await get_admin_main_kb())
        await state.clear()
    else:
        await message.answer("Please enter a valid number.")

# --- STATISTICS ---
@dp.callback_query(F.data == "view_stats", F.from_user.id.in_(ADMIN_IDS))
async def view_stats(callback: types.CallbackQuery):
    stats = await get_stats()
    text = (
        f"📊 **Statistics**\n\n"
        f"Today Received: {stats['today_received']}\n"
        f"Total Received: {stats['total_received']}\n"
        f"Total Blocked: {stats['total_blocked']}"
    )
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="⬅️ Back", callback_data="back_to_main"))
    await callback.message.edit_text(text, reply_markup=builder.as_markup(), parse_mode="Markdown")

# --- TEST FUNNEL ---
@dp.callback_query(F.data == "test_funnel", F.from_user.id.in_(ADMIN_IDS))
async def test_funnel(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    await callback.answer("Starting test funnel...")
    asyncio.create_task(run_funnel(user_id, test_mode=True))

@dp.chat_join_request()
async def handle_join_request(event: types.ChatJoinRequest):
    user_id = event.from_user.id
    logger.info(f"Join request received from user_id: {user_id}")
    asyncio.create_task(run_funnel(user_id))

# --- MAIN ---
async def main():
    try:
        await init_db()
        if not bot:
            logger.error("Bot not initialized. Please set BOT_TOKEN environment variable.")
            return
        logger.info("Starting bot in POLLING mode...")
        await dp.start_polling(bot)
    finally:
        await close_db()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped.")
