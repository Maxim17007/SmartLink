import logging
import asyncio
import json
import os
from datetime import datetime
from typing import List, Optional, Dict, Any

import aiosqlite
from fastapi import FastAPI, Request
from aiogram import Bot, Dispatcher, types, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, ReplyKeyboardMarkup, KeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter, TelegramBadRequest

# --- CONFIGURATION ---
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN")
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "https://your-domain.com/webhook")
ADMIN_IDS = [int(admin_id) for admin_id in os.getenv("ADMIN_IDS", "123456789").split(",") if admin_id]
DB_PATH = "bot.db"
CREATIVES_FILE = "creatives.json"

# --- LOGGING ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# --- DATABASE LOGIC ---
async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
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
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cursor:
            row = await cursor.fetchone()
            return row[0] if row else default

async def set_setting(key, value):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, str(value)))
        await db.commit()

async def is_user_processed(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT 1 FROM processed_users WHERE user_id = ?", (user_id,)) as cursor:
            return await cursor.fetchone() is not None

async def mark_user_processed(user_id):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR IGNORE INTO processed_users (user_id) VALUES (?)", (user_id,))
        await db.commit()

async def increment_received():
    today = datetime.now().strftime("%Y-%m-%d")
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR IGNORE INTO daily_stats (date, received) VALUES (?, 0)", (today,))
        await db.execute("UPDATE daily_stats SET received = received + 1 WHERE date = ?", (today,))
        await db.execute("UPDATE global_stats SET value = value + 1 WHERE key = ?", ("total_received",))
        await db.commit()

async def increment_blocked():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE global_stats SET value = value + 1 WHERE key = ?", ("total_blocked",))
        await db.commit()

async def get_stats():
    today = datetime.now().strftime("%Y-%m-%d")
    async with aiosqlite.connect(DB_PATH) as db:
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
def load_creatives():
    if not os.path.exists(CREATIVES_FILE):
        return {"delay_seconds": 5, "active": True, "creatives": []}
    with open(CREATIVES_FILE, 'r') as f:
        return json.load(f)

def save_creatives(data):
    with open(CREATIVES_FILE, 'w') as f:
        json.dump(data, f, indent=2)

# --- BOT SETUP ---
bot = Bot(token=BOT_TOKEN) if "YOUR_BOT_TOKEN" not in BOT_TOKEN else None
dp = Dispatcher()
app = FastAPI()

# --- FUNNEL LOGIC ---
user_locks = {}

async def run_funnel(user_id: int, test_mode: bool = False):
    if not test_mode:
        if await is_user_processed(user_id):
            return
        await mark_user_processed(user_id)

    # Per-user lock to prevent duplicate funnels
    if user_id in user_locks:
        return
    user_locks[user_id] = True

    try:
        logger.info(f"Starting funnel for user {user_id}")
        config = load_creatives()

        # Check global active state from DB
        is_active = await get_setting("active", "True") == "True"
        if not is_active and not test_mode:
            logger.info("Campaign is inactive, skipping funnel.")
            return

        creatives = config.get("creatives", [])
        delay = int(await get_setting("delay_seconds", config.get("delay_seconds", 5)))

        for creative in creatives:
            try:
                # Prepare keyboard
                kb = InlineKeyboardBuilder()
                for btn in creative.get("buttons", []):
                    kb.button(text=btn["text"], url=btn["url"])
                kb.adjust(1)

                # Send message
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

                # Wait before next message
                await asyncio.sleep(delay)

            except TelegramForbiddenError:
                logger.warning(f"User {user_id} blocked the bot.")
                await increment_blocked()
                break
            except TelegramRetryAfter as e:
                logger.warning(f"Flood limit reached. Waiting {e.retry_after}s")
                await asyncio.sleep(e.retry_after)
                # Re-try this creative could be implemented here
            except Exception as e:
                logger.error(f"Error sending message to {user_id}: {e}")
                # Continue to next creative or break based on error?
                # Prompt says "continue processing other users even if one fails"
                # For a single user, if it's a deactivated user, we should probably stop.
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
def get_creatives_kb():
    config = load_creatives()
    builder = InlineKeyboardBuilder()
    for i, c in enumerate(config["creatives"]):
        builder.row(InlineKeyboardButton(text=f"Creative {i+1}: {c['text'][:20]}...", callback_data=f"edit_creative_{i}"))

    builder.row(InlineKeyboardButton(text="➕ Add Creative", callback_data="add_creative"))
    builder.row(InlineKeyboardButton(text="⬅️ Back", callback_data="back_to_main"))
    return builder.as_markup()

@dp.callback_query(F.data == "manage_creatives", F.from_user.id.in_(ADMIN_IDS))
async def manage_creatives(callback: types.CallbackQuery):
    await callback.message.edit_text("Manage your message funnel creatives:", reply_markup=get_creatives_kb())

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
    config = load_creatives()
    if 0 <= idx < len(config["creatives"]):
        config["creatives"].pop(idx)
        save_creatives(config)
        await callback.answer("Creative deleted.")
    await manage_creatives(callback)

@dp.callback_query(F.data.startswith("move_up_"), F.from_user.id.in_(ADMIN_IDS))
async def move_up(callback: types.CallbackQuery):
    idx = int(callback.data.split("_")[-1])
    if idx > 0:
        config = load_creatives()
        config["creatives"][idx], config["creatives"][idx-1] = config["creatives"][idx-1], config["creatives"][idx]
        save_creatives(config)
        await callback.answer("Moved up.")
    await manage_creatives(callback)

@dp.callback_query(F.data.startswith("move_down_"), F.from_user.id.in_(ADMIN_IDS))
async def move_down(callback: types.CallbackQuery):
    idx = int(callback.data.split("_")[-1])
    config = load_creatives()
    if idx < len(config["creatives"]) - 1:
        config["creatives"][idx], config["creatives"][idx+1] = config["creatives"][idx+1], config["creatives"][idx]
        save_creatives(config)
        await callback.answer("Moved down.")
    await manage_creatives(callback)

@dp.callback_query(F.data == "add_creative", F.from_user.id.in_(ADMIN_IDS))
async def add_creative_start(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.edit_text("Enter creative text:")
    await state.set_state(AdminStates.waiting_for_creative_text)

@dp.message(AdminStates.waiting_for_creative_text, F.from_user.id.in_(ADMIN_IDS))
async def add_creative_text(message: types.Message, state: FSMContext):
    await state.update_data(text=message.text)
    await message.answer("Enter photo URL (or type 'none'):")
    await state.set_state(AdminStates.waiting_for_creative_photo)

@dp.message(AdminStates.waiting_for_creative_photo, F.from_user.id.in_(ADMIN_IDS))
async def add_creative_photo(message: types.Message, state: FSMContext):
    if message.photo:
        # Use file_id for photo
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
    config = load_creatives()
    new_creative = {
        "id": len(config["creatives"]) + 1,
        "text": data["text"],
        "photo": data["photo"],
        "buttons": buttons
    }
    config["creatives"].append(new_creative)
    save_creatives(config)

    await state.clear()
    await message.answer("Creative added successfully!", reply_markup=get_creatives_kb())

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
    # Trigger funnel in background
    asyncio.create_task(run_funnel(user_id))

# --- FASTAPI WEBHOOK ---
@app.post("/webhook")
async def webhook(request: Request):
    if not bot:
        return {"ok": True, "error": "Bot not initialized"}
    update = types.Update.model_validate(await request.json(), context={"bot": bot})
    await dp.feed_update(bot, update)
    return {"ok": True}

@app.on_event("startup")
async def on_startup():
    await init_db()
    if bot:
        await bot.set_webhook(WEBHOOK_URL)
        logger.info(f"Webhook set to {WEBHOOK_URL}")
    else:
        logger.warning("Bot not initialized, skipping webhook setup.")

@app.on_event("shutdown")
async def on_shutdown():
    if bot:
        await bot.delete_webhook()
        await bot.session.close()

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
