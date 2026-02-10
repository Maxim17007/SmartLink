from telethon import events
import logging
from .database import UserProgress

logger = logging.getLogger(__name__)

def setup_reply_listener(client, session_factory, config):
    messages = config['messages']

    @client.on(events.NewMessage(incoming=True))
    async def handler(event):
        if not event.is_private:
            return

        sender_id = str(event.sender_id)

        session = session_factory()
        try:
            user_entry = session.query(UserProgress).filter_by(user_id=sender_id).first()

            if user_entry and user_entry.step == 2:
                logger.info(f"Received reply from {user_entry.username} ({sender_id}). Sending Step 3.")

                await event.respond(messages['step3'])

                user_entry.step = 3
                session.commit()
                logger.info(f"Step 3 sent to {user_entry.username}.")
        except Exception as e:
            logger.error(f"Error in reply listener for sender {sender_id}: {e}")
        finally:
            session.close()
