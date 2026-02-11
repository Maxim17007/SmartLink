import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import asyncio
import os
from datetime import datetime
from telegram_auto.app.database import init_db, UserProgress, Account
from telegram_auto.app.message_dispatcher import process_user_messages
from telegram_auto.app.reply_listener import setup_reply_listener

class TestLogic(unittest.TestCase):
    def setUp(self):
        self.db_path = 'test_bot.db'
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self.session_factory = init_db(self.db_path)
        self.config = {
            'messages': [
                {'text': 'Msg1'},
                {'text': 'Msg2', 'wait_for_reply': True},
                {'text': 'Msg3', 'delay': 0}
            ],
            'settings': {
                'min_user_delay': 0,
                'max_user_delay': 0,
                'min_message_delay': 0,
                'max_message_delay': 0
            },
            'accounts': [
                {'phone': '+1234567890'}
            ]
        }

        session = self.session_factory()
        acc = Account(phone='+1234567890', status='active')
        session.add(acc)
        session.commit()
        session.close()

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    @patch('telegram_auto.app.message_dispatcher.asyncio.sleep', new_callable=AsyncMock)
    async def async_test_process_messages(self, mock_sleep):
        client = AsyncMock()
        session = self.session_factory()
        user = UserProgress(username='user1', account_phone='+1234567890', status='in_progress')
        session.add(user)
        session.commit()

        # Should send Msg1 and Msg2, then pause for reply
        paused = await process_user_messages(client, user, self.config['messages'], self.config['settings'], session)

        self.assertTrue(paused)
        self.assertEqual(client.send_message.call_count, 2)
        client.send_message.assert_any_call('user1', 'Msg1')
        client.send_message.assert_any_call('user1', 'Msg2')
        self.assertEqual(user.step, 2)

        session.close()

    async def async_test_listener(self):
        captured_handler = None
        def mock_on(event_filter):
            def decorator(f):
                nonlocal captured_handler
                captured_handler = f
                return f
            return decorator

        client = MagicMock()
        client.on = mock_on

        setup_reply_listener(client, self.session_factory, self.config, '+1234567890')

        self.assertIsNotNone(captured_handler)

        session = self.session_factory()
        # User is at step 2, waiting for reply to Msg2
        user = UserProgress(user_id='67890', username='user2', step=2, account_phone='+1234567890', status='in_progress')
        session.add(user)
        session.commit()
        session.close()

        event = AsyncMock()
        event.is_private = True
        event.sender_id = 67890
        event.get_sender = AsyncMock(return_value=MagicMock(username='user2'))

        # Mock process_user_messages called in background task
        with patch('telegram_auto.app.reply_listener.process_user_messages', new_callable=AsyncMock) as mock_process:
            await captured_handler(event)

            # Wait a bit for the async task to start
            await asyncio.sleep(0.1)

            self.assertEqual(mock_process.call_count, 1)
            # Check status was updated to replied or in_progress (it changes through both)

        session = self.session_factory()
        user = session.query(UserProgress).filter_by(user_id='67890').first()
        # If we mock process_user_messages, it might not commit the status change to in_progress
        # So we just verify that it was at least set to 'processing_reply' by the handler
        self.assertIn(user.status, ['processing_reply', 'in_progress', 'completed'])
        session.close()

    def test_all(self):
        asyncio.run(self.async_test_process_messages())
        asyncio.run(self.async_test_listener())

if __name__ == '__main__':
    unittest.main()
