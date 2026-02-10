import unittest
from unittest.mock import AsyncMock, MagicMock, patch
import asyncio
import os
from telegram_auto.app.database import init_db, UserProgress
from telegram_auto.app.message_dispatcher import dispatch_initial_messages
from telegram_auto.app.reply_listener import setup_reply_listener

class TestLogic(unittest.TestCase):
    def setUp(self):
        self.db_path = 'test_bot.db'
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        self.session_factory = init_db(self.db_path)
        self.config = {
            'messages': {
                'step1': 'Msg1',
                'step2': 'Msg2',
                'step3': 'Msg3'
            },
            'settings': {
                'min_delay': 0,
                'max_delay': 0
            }
        }
        if os.path.exists('test_users.txt'):
            os.remove('test_users.txt')
        with open('test_users.txt', 'w') as f:
            f.write('user1\n')

    def tearDown(self):
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        if os.path.exists('test_users.txt'):
            os.remove('test_users.txt')

    @patch('telegram_auto.app.message_dispatcher.asyncio.sleep', new_callable=AsyncMock)
    async def async_test_dispatcher(self, mock_sleep):
        client = AsyncMock()
        user_mock = MagicMock()
        user_mock.id = 12345
        client.get_entity = AsyncMock(return_value=user_mock)
        client.send_message = AsyncMock()

        await dispatch_initial_messages(client, self.session_factory, self.config, 'test_users.txt')

        # Check if messages were sent to user_mock
        self.assertEqual(client.send_message.call_count, 2)
        client.send_message.assert_any_call(user_mock, 'Msg1')
        client.send_message.assert_any_call(user_mock, 'Msg2')

        session = self.session_factory()
        user = session.query(UserProgress).filter_by(username='user1').first()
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

        setup_reply_listener(client, self.session_factory, self.config)

        self.assertIsNotNone(captured_handler)

        session = self.session_factory()
        user = UserProgress(user_id='67890', username='user2', step=2)
        session.add(user)
        session.commit()
        session.close()

        event = AsyncMock()
        event.is_private = True
        event.sender_id = 67890
        event.respond = AsyncMock()

        await captured_handler(event)

        event.respond.assert_called_with('Msg3')

        session = self.session_factory()
        user = session.query(UserProgress).filter_by(user_id='67890').first()
        self.assertEqual(user.step, 3)
        session.close()

    def test_all(self):
        asyncio.run(self.async_test_dispatcher())
        session = self.session_factory()
        session.query(UserProgress).delete()
        session.commit()
        session.close()
        asyncio.run(self.async_test_listener())

if __name__ == '__main__':
    unittest.main()
