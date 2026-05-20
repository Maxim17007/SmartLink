import asyncio
import os
import json
from bot import init_db, increment_received, increment_blocked, get_stats, load_creatives, save_creatives

async def test_db():
    if os.path.exists("bot.db"):
        os.remove("bot.db")

    await init_db()

    await increment_received()
    await increment_received()
    await increment_blocked()

    today, total, blocked = await get_stats()
    print(f"Stats: Today={today}, Total={total}, Blocked={blocked}")
    assert today == 2
    assert total == 2
    assert blocked == 1
    print("DB test passed!")

def test_creatives():
    data = load_creatives()
    data['creatives'].append({"id": 1, "text": "Test"})
    save_creatives(data)

    data2 = load_creatives()
    assert len(data2['creatives']) == 1
    assert data2['creatives'][0]['text'] == "Test"
    print("Creatives test passed!")

async def main():
    await test_db()
    test_creatives()

if __name__ == "__main__":
    asyncio.run(main())
