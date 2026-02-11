import asyncio
import random
import logging
from datetime import datetime, UTC
from sqlalchemy import or_
from telethon import errors
from .database import UserProgress, Account

logger = logging.getLogger(__name__)

async def process_user_messages(client, user_entry, messages, settings, session, start_from_reply=False):
    """Processes message sequence for a single user."""
    while user_entry.step < len(messages):
        msg_cfg = messages[user_entry.step]

        # Determine delay
        if user_entry.step == 0:
            delay = 0
        elif start_from_reply:
            delay = msg_cfg.get('delay', 0)
            start_from_reply = False
        else:
            # Delay between messages in sequence
            delay = random.uniform(settings['min_message_delay'], settings['max_message_delay'])

        if delay > 0:
            logger.info(f"[{user_entry.account_phone}] Waiting {delay:.2f}s before message {user_entry.step + 1} to {user_entry.username}")
            await asyncio.sleep(delay)

        try:
            logger.info(f"[{user_entry.account_phone}] Sending message {user_entry.step + 1} to {user_entry.username}")
            await client.send_message(user_entry.username, msg_cfg['text'])
            user_entry.step += 1
            user_entry.last_updated = datetime.now(UTC)
            session.commit()

            if msg_cfg.get('wait_for_reply'):
                logger.info(f"[{user_entry.account_phone}] Waiting for reply from {user_entry.username}")
                user_entry.status = 'in_progress' # Still in progress but waiting
                session.commit()
                return True # Paused for reply

        except errors.FloodWaitError as e:
            logger.warning(f"[{user_entry.account_phone}] FloodWait for {e.seconds} seconds.")
            raise e
        except Exception as e:
            logger.error(f"[{user_entry.account_phone}] Error sending message to {user_entry.username}: {e}")
            user_entry.status = 'failed'
            session.commit()
            return False

    user_entry.status = 'completed'
    session.commit()
    return False

async def dispatch_initial_messages(client, session_factory, config, phone):
    """Main loop for an account to pick and process users."""
    settings = config['settings']
    messages = config['messages']

    while True:
        session = session_factory()
        try:
            # Check account status
            acc = session.query(Account).filter_by(phone=phone).first()
            if not acc or acc.status != 'active':
                logger.warning(f"Account {phone} is not active. Stopping dispatcher.")
                break

            # Find a user to process
            user_entry = session.query(UserProgress).filter(
                UserProgress.status == 'pending'
            ).first()

            if not user_entry:
                logger.info(f"[{phone}] No more pending users. Waiting...")
                session.close()
                await asyncio.sleep(60)
                continue

            # Assign user to this account
            user_entry.account_phone = phone
            user_entry.status = 'in_progress'
            user_entry.last_updated = datetime.now(UTC)
            session.commit()

            username = user_entry.username
            logger.info(f"[{phone}] Started processing user {username}")

            try:
                # Resolve user and store user_id
                try:
                    tg_user = await client.get_entity(username)
                    user_entry.user_id = str(tg_user.id)
                    session.commit()
                except Exception as e:
                    logger.error(f"[{phone}] Could not resolve user {username}: {e}")
                    user_entry.status = 'failed'
                    session.commit()
                    continue

                paused = await process_user_messages(client, user_entry, messages, settings, session)

                if not paused:
                    # If finished with this user, wait before next user
                    delay = random.uniform(settings['min_user_delay'], settings['max_user_delay'])
                    logger.info(f"[{phone}] Finished with {username}. Waiting {delay:.2f}s before next user.")
                    await asyncio.sleep(delay)
                else:
                    # If paused for reply, we can immediately pick another user?
                    # The requirement says "коли акаунт відпрацював одного юзера він має певну кількість часу почекати"
                    # Does "відпрацював" mean finished all messages or just the initial ones?
                    # Usually it means the initial contact.
                    delay = random.uniform(settings['min_user_delay'], settings['max_user_delay'])
                    logger.info(f"[{phone}] Paused for {username} reply. Waiting {delay:.2f}s before next user.")
                    await asyncio.sleep(delay)

            except (errors.FloodWaitError, errors.PeerFloodError) as e:
                # Mark account as restricted for now
                acc.status = 'restricted'
                acc.error_message = str(e)
                session.commit()
                logger.error(f"[{phone}] Account restricted: {e}")
                break
            except (errors.UserDeactivatedError, errors.AuthKeyDuplicatedError) as e:
                acc.status = 'banned'
                acc.error_message = str(e)
                session.commit()
                logger.error(f"[{phone}] Account banned: {e}")
                break
            except Exception as e:
                logger.error(f"[{phone}] Unexpected error: {e}")
                # Optional: break or continue
                await asyncio.sleep(30)

        finally:
            session.close()
