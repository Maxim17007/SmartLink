import asyncio
import json
import logging
import os
from typing import List, Dict, Any

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter

# --- Configuration ---
BOT_TOKEN = "YOUR_BOT_TOKEN_HERE"
ADMIN_IDS = [123456789]  # Replace with actual admin Telegram IDs
DATA_FILE = "data.json"
DELAY_BETWEEN_MESSAGES = 5  # seconds

# --- Logging ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# --- Data Persistence ---
def load_data() -> Dict[str, Any]:
    """Load data from JSON file."""
    if not os.path.exists(DATA_FILE):
        return {"creatives": [], "is_active": True}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"Error loading data: {e}")
        return {"creatives": [], "is_active": True}

def save_data(data: Dict[str, Any]):
    """Save data to JSON file."""
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
    except Exception as e:
        logger.error(f"Error saving data: {e}")

# --- Bot Initialization ---
if BOT_TOKEN != "YOUR_BOT_TOKEN_HERE":
    bot = Bot(token=BOT_TOKEN)
else:
    bot = None
dp = Dispatcher()

# --- FSM States ---
class CreativeForm(StatesGroup):
    text = State()
    btn_text = State()
    link = State()

# --- User Handlers ---
@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    """Handle /start command. Sends sequential messages to the user."""
    user_id = message.from_user.id
    logger.info(f"User {user_id} started the bot.")

    data = load_data()
    if not data.get("is_active", True):
        logger.info(f"Broadcast is inactive. User {user_id} will not receive messages.")
        return

    creatives = data.get("creatives", [])
    if not creatives:
        logger.info(f"No creatives available for user {user_id}.")
        return

    for index, creative in enumerate(creatives):
        text = creative.get("text")
        btn_text = creative.get("btn_text")
        link = creative.get("link")

        if not text or not btn_text or not link:
            continue

        builder = InlineKeyboardBuilder()
        builder.row(InlineKeyboardButton(text=btn_text, url=link))

        try:
            await message.answer(text, reply_markup=builder.as_markup())
            logger.info(f"Sent creative {index + 1} to user {user_id}.")

            # Delay between messages, except for the last one
            if index < len(creatives) - 1:
                await asyncio.sleep(DELAY_BETWEEN_MESSAGES)
        except TelegramForbiddenError:
            logger.warning(f"User {user_id} blocked the bot.")
            break
        except TelegramRetryAfter as e:
            logger.warning(f"Flood limit reached. Waiting for {e.retry_after} seconds.")
            await asyncio.sleep(e.retry_after)
            # Optionally retry or continue
        except Exception as e:
            logger.error(f"Error sending message to user {user_id}: {e}")
            break

# --- Admin Handlers ---
def get_admin_keyboard(is_active: bool):
    """Generate admin keyboard."""
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="➕ Add Creative", callback_data="admin_add"))
    builder.row(InlineKeyboardButton(text="🗑 Delete Creative", callback_data="admin_delete"))
    status_text = "🔴 Stop Broadcast" if is_active else "🟢 Start Broadcast"
    builder.row(InlineKeyboardButton(text=status_text, callback_data="admin_toggle"))
    return builder.as_markup()

@dp.message(Command("admin"))
async def cmd_admin(message: types.Message):
    """Handle /admin command."""
    if message.from_user.id not in ADMIN_IDS:
        return

    data = load_data()
    await message.answer("Admin Panel:", reply_markup=get_admin_keyboard(data.get("is_active", True)))

@dp.callback_query(F.data == "admin_toggle")
async def process_toggle(callback: types.CallbackQuery):
    """Toggle broadcast status."""
    if callback.from_user.id not in ADMIN_IDS:
        return

    data = load_data()
    data["is_active"] = not data.get("is_active", True)
    save_data(data)

    await callback.message.edit_text("Admin Panel:", reply_markup=get_admin_keyboard(data["is_active"]))
    await callback.answer(f"Broadcast {'started' if data['is_active'] else 'stopped'}.")

@dp.callback_query(F.data == "admin_add")
async def process_add_start(callback: types.CallbackQuery, state: FSMContext):
    """Start FSM for adding a new creative."""
    if callback.from_user.id not in ADMIN_IDS:
        return

    await state.set_state(CreativeForm.text)
    await callback.message.answer("Enter the creative text:")
    await callback.answer()

@dp.message(CreativeForm.text)
async def process_text(message: types.Message, state: FSMContext):
    """Receive creative text."""
    await state.update_data(text=message.text)
    await state.set_state(CreativeForm.btn_text)
    await message.answer("Enter the button text:")

@dp.message(CreativeForm.btn_text)
async def process_btn_text(message: types.Message, state: FSMContext):
    """Receive button text."""
    await state.update_data(btn_text=message.text)
    await state.set_state(CreativeForm.link)
    await message.answer("Enter the channel link (e.g., https://t.me/...):")

@dp.message(CreativeForm.link)
async def process_link(message: types.Message, state: FSMContext):
    """Receive link and save creative."""
    if not message.text.startswith("https://t.me/"):
        await message.answer("Invalid link. Please send a valid Telegram link.")
        return

    user_data = await state.get_data()
    new_creative = {
        "text": user_data["text"],
        "btn_text": user_data["btn_text"],
        "link": message.text
    }

    data = load_data()
    data["creatives"].append(new_creative)
    save_data(data)

    await state.clear()
    await message.answer("Creative added successfully!")
    await cmd_admin(message)

@dp.callback_query(F.data == "admin_delete")
async def process_delete_list(callback: types.CallbackQuery):
    """Show list of creatives to delete."""
    if callback.from_user.id not in ADMIN_IDS:
        return

    data = load_data()
    creatives = data.get("creatives", [])

    if not creatives:
        await callback.answer("No creatives to delete.")
        return

    builder = InlineKeyboardBuilder()
    for index, creative in enumerate(creatives):
        builder.row(InlineKeyboardButton(text=f"{index + 1}. {creative['text'][:20]}...", callback_data=f"del_{index}"))

    builder.row(InlineKeyboardButton(text="⬅️ Back", callback_data="admin_back"))
    await callback.message.edit_text("Select creative to delete:", reply_markup=builder.as_markup())

@dp.callback_query(F.data.startswith("del_"))
async def process_delete_confirm(callback: types.CallbackQuery):
    """Delete the selected creative."""
    if callback.from_user.id not in ADMIN_IDS:
        return

    index = int(callback.data.split("_")[1])
    data = load_data()

    if 0 <= index < len(data["creatives"]):
        removed = data["creatives"].pop(index)
        save_data(data)
        await callback.answer(f"Deleted creative: {removed['text'][:20]}...")

    await process_delete_list(callback)

@dp.callback_query(F.data == "admin_back")
async def process_back(callback: types.CallbackQuery):
    """Back to admin panel."""
    if callback.from_user.id not in ADMIN_IDS:
        return

    data = load_data()
    await callback.message.edit_text("Admin Panel:", reply_markup=get_admin_keyboard(data.get("is_active", True)))

async def main():
    """Main entry point."""
    logger.info("Starting bot...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")
