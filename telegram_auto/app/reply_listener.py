from telethon import events
import logging
from datetime import datetime
from .database import UserProgress
from .message_dispatcher import process_user_messages

logger = logging.getLogger(__name__)

def setup_reply_listener(client, session_factory, config, phone):
    messages = config['messages']
    settings = config['settings']

    @client.on(events.NewMessage(incoming=True))
    async def handler(event):
        if not event.is_private:
            return

        sender_id = str(event.sender_id)

        session = session_factory()
        try:
            # Find user assigned to this account
            user_entry = session.query(UserProgress).filter_by(
                user_id=sender_id,
                account_phone=phone
            ).first()

            # Also try by username if user_id is not set yet (unlikely but possible)
            if not user_entry:
                sender = await event.get_sender()
                if sender and hasattr(sender, 'username') and sender.username:
                    user_entry = session.query(UserProgress).filter_by(
                        username=sender.username,
                        account_phone=phone
                    ).first()

            if user_entry and user_entry.status == 'in_progress' and user_entry.step > 0:
                # Check if we were waiting for a reply to the previous message
                prev_msg = messages[user_entry.step - 1]
                if prev_msg.get('wait_for_reply'):
                    # Immediately change status to prevent multiple triggers for the same user
                    user_entry.status = 'processing_reply'
                    logger.info(f"[{phone}] Received expected reply from {user_entry.username} ({sender_id}).")

                    # Store user_id if we didn't have it
                    if not user_entry.user_id:
                        user_entry.user_id = sender_id

                    user_db_id = user_entry.id
                    username_to_log = user_entry.username
                    session.commit()

                    # Continue message sequence in a separate task
                    # We create a new session for the task to avoid sharing with the handler
                    async def continue_sequence():
                        task_session = session_factory()
                        try:
                            # Re-fetch user entry in the new session
                            u = task_session.query(UserProgress).filter_by(id=user_db_id).first()
                            if u:
                                u.status = 'in_progress'
                                await process_user_messages(client, u, messages, settings, task_session, start_from_reply=True)
                        except Exception as e:
                            logger.error(f"[{phone}] Error continuing sequence for {username_to_log}: {e}")
                        finally:
                            task_session.close()

                    import asyncio
                    asyncio.create_task(continue_sequence())

        except Exception as e:
            logger.error(f"[{phone}] Error in reply listener: {e}")
        finally:
            session.close()
