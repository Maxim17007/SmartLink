import asyncio
import json
import logging
import os
from typing import List, Dict, Any

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.exceptions import TelegramForbiddenError

# --- Configuration ---
BOT_TOKEN = "YOUR_BOT_TOKEN_HERE"
ADMIN_IDS = [123456789]  # Replace with actual admin IDs
DATA_FILE = "creatives.json"

# --- Logging ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# --- Data Persistence ---
def load_data() -> Dict[str, Any]:
    """Loads data from the JSON file."""
    if not os.path.exists(DATA_FILE):
        return {"creatives": [], "is_active": True, "delay": 5}
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        return json.load(f)

def save_data(data: Dict[str, Any]):
    """Saves data to the JSON file."""
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4, ensure_ascii=False)

# --- FSM States ---
class CreativeForm(StatesGroup):
    waiting_for_text = State()
    waiting_for_btn_text = State()
    waiting_for_url = State()

# --- Bot Initialization ---
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# --- Admin Check ---
def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS

# --- Handlers ---

@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    """Handles the /start command. Sends sequential creatives to the user."""
    user_id = message.from_user.id
    logger.info(f"User {user_id} started the bot")

    data = load_data()
    if not data.get("is_active", True):
        return

    creatives = data.get("creatives", [])
    delay = data.get("delay", 5)

    for creative in creatives:
        try:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text=creative['btn_text'], url=creative['url'])]
            ])
            await message.answer(creative['text'], reply_markup=kb)
            logger.info(f"Sent creative to user {user_id}")
            await asyncio.sleep(delay)
        except TelegramForbiddenError:
            logger.warning(f"User {user_id} blocked the bot")
            break
        except Exception as e:
            logger.error(f"Error sending message to {user_id}: {e}")
            break

@dp.message(Command("admin"))
async def cmd_admin(message: types.Message):
    """Handles the /admin command. Shows the admin panel."""
    if not is_admin(message.from_user.id):
        return

    await show_admin_panel(message)

async def show_admin_panel(message: types.Message):
    data = load_data()
    status = "Active" if data.get("is_active") else "Inactive"

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Status: {status} (Toggle)", callback_data="admin_toggle_status")],
        [InlineKeyboardButton(text="Add Creative", callback_data="admin_add_creative")],
        [InlineKeyboardButton(text="Delete Creative", callback_data="admin_delete_list")],
        [InlineKeyboardButton(text="List Creatives", callback_data="admin_list_creatives")]
    ])

    if isinstance(message, types.CallbackQuery):
        await message.message.edit_text("Admin Panel:", reply_markup=kb)
    else:
        await message.answer("Admin Panel:", reply_markup=kb)

@dp.callback_query(F.data == "admin_toggle_status")
async def process_toggle_status(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id): return

    data = load_data()
    data["is_active"] = not data.get("is_active", True)
    save_data(data)

    await callback.answer(f"Status toggled to: {'Active' if data['is_active'] else 'Inactive'}")
    await show_admin_panel(callback)

@dp.callback_query(F.data == "admin_list_creatives")
async def process_list_creatives(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id): return
    await callback.answer()

    data = load_data()
    creatives = data.get("creatives", [])

    if not creatives:
        await callback.answer("No creatives found.")
        return

    msg = "Current Creatives:\n"
    for i, c in enumerate(creatives):
        msg += f"{i+1}. {c['text'][:30]}... ({c['url']})\n"

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="Back", callback_data="admin_back")]])
    await callback.message.edit_text(msg, reply_markup=kb)

@dp.callback_query(F.data == "admin_back")
async def process_back(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id): return
    await callback.answer()
    await show_admin_panel(callback)

@dp.callback_query(F.data == "admin_add_creative")
async def process_add_creative(callback: types.CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id): return
    await callback.answer()

    await state.set_state(CreativeForm.waiting_for_text)
    await callback.message.edit_text("Enter the text for the creative:")

@dp.message(CreativeForm.waiting_for_text)
async def process_text(message: types.Message, state: FSMContext):
    await state.update_data(text=message.text)
    await state.set_state(CreativeForm.waiting_for_btn_text)
    await message.answer("Enter the button text:")

@dp.message(CreativeForm.waiting_for_btn_text)
async def process_btn_text(message: types.Message, state: FSMContext):
    await state.update_data(btn_text=message.text)
    await state.set_state(CreativeForm.waiting_for_url)
    await message.answer("Enter the URL for the button:")

@dp.message(CreativeForm.waiting_for_url)
async def process_url(message: types.Message, state: FSMContext):
    if not message.text.startswith("http"):
        await message.answer("Please enter a valid URL starting with http:// or https://")
        return

    data = await state.get_data()
    new_creative = {
        "text": data['text'],
        "btn_text": data['btn_text'],
        "url": message.text
    }

    db_data = load_data()
    db_data['creatives'].append(new_creative)
    save_data(db_data)

    await state.clear()
    await message.answer("Creative added successfully!")
    await show_admin_panel(message)

@dp.callback_query(F.data == "admin_delete_list")
async def process_delete_list(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id): return
    await callback.answer()

    data = load_data()
    creatives = data.get("creatives", [])

    if not creatives:
        await callback.answer("No creatives to delete.")
        return

    buttons = []
    for i, c in enumerate(creatives):
        buttons.append([InlineKeyboardButton(text=f"Delete {i+1}", callback_data=f"admin_del_{i}")])

    buttons.append([InlineKeyboardButton(text="Back", callback_data="admin_back")])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)

    await callback.message.edit_text("Choose a creative to delete:", reply_markup=kb)

@dp.callback_query(F.data.startswith("admin_del_"))
async def process_delete_confirm(callback: types.CallbackQuery):
    if not is_admin(callback.from_user.id): return

    index = int(callback.data.split("_")[2])
    data = load_data()

    if 0 <= index < len(data['creatives']):
        del data['creatives'][index]
        save_data(data)
        await callback.answer("Creative deleted.")

    await process_delete_list(callback)

async def main():
    logger.info("Starting bot...")
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped.")
