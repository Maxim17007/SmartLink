import asyncio
import random
import logging
from .database import UserProgress

logger = logging.getLogger(__name__)

async def dispatch_initial_messages(client, session_factory, config, user_list_path):
    messages = config['messages']
    min_delay = config['settings']['min_delay']
    max_delay = config['settings']['max_delay']

    with open(user_list_path, 'r') as f:
        usernames = [line.strip() for line in f if line.strip()]

    session = session_factory()
    try:
        for username in usernames:
            # Check if user already in DB
            user_entry = session.query(UserProgress).filter_by(username=username).first()
            if user_entry and user_entry.step >= 2:
                continue

            try:
                # Use get_entity directly to resolve username
                user = await client.get_entity(username)
                user_id = str(user.id)

                if not user_entry:
                    user_entry = UserProgress(user_id=user_id, username=username, step=0)
                    session.add(user_entry)
                    session.commit()

                if user_entry.step == 0:
                    logger.info(f"Sending Step 1 to {username}")
                    await client.send_message(user, messages['step1'])
                    user_entry.step = 1
                    session.commit()

                    # Small delay between msg 1 and 2
                    await asyncio.sleep(random.uniform(2, 5))

                if user_entry.step == 1:
                    logger.info(f"Sending Step 2 to {username}")
                    await client.send_message(user, messages['step2'])
                    user_entry.step = 2
                    session.commit()

                # Delay before next user
                delay = random.uniform(min_delay, max_delay)
                logger.info(f"Waiting {delay:.2f}s before next user...")
                await asyncio.sleep(delay)

            except Exception as e:
                logger.error(f"Error processing {username}: {e}")
                continue
    finally:
        session.close()
