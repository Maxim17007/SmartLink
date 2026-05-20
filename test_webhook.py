import pytest
from httpx import ASGITransport, AsyncClient
from bot import app, init_db, DB_PATH
import os
import asyncio

@pytest.mark.asyncio
async def test_webhook_endpoint():
    # Ensure DB is initialized
    await init_db()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Mock a Telegram update
        payload = {
            "update_id": 12345,
            "chat_join_request": {
                "chat": {"id": -100123456789, "title": "Test Chat", "type": "channel"},
                "from": {"id": 987654321, "is_bot": False, "first_name": "Test", "username": "testuser"},
                "date": 1612345678,
                "invite_link": {"invite_link": "https://t.me/joinchat/XXXXX", "creator": {"id": 12345, "is_bot": True, "first_name": "Bot"}}
            }
        }
        response = await ac.post("/webhook", json=payload)

    assert response.status_code == 200
    assert response.json()["ok"] is True

    # Clean up DB
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

@pytest.mark.asyncio
async def test_admin_panel_unauthorized():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Command /admin from unauthorized user
        payload = {
            "update_id": 12346,
            "message": {
                "message_id": 1,
                "from": {"id": 11111, "is_bot": False, "first_name": "Regular User"},
                "chat": {"id": 11111, "type": "private"},
                "date": 1612345679,
                "text": "/admin"
            }
        }
        response = await ac.post("/webhook", json=payload)

    assert response.status_code == 200
    assert response.json()["ok"] is True
