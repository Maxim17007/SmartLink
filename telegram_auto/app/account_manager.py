from telethon import TelegramClient
import socks
import os

def get_client(account_config, settings):
    proxy_config = account_config.get('proxy', {})

    proxy = None
    if proxy_config.get('enabled'):
        proxy_type = socks.SOCKS5
        if proxy_config.get('type') == 'http':
            proxy_type = socks.HTTP

        proxy = (
            proxy_type,
            proxy_config['addr'],
            proxy_config['port'],
            True, # RDNS
            proxy_config.get('username'),
            proxy_config.get('password')
        )

    session_path = os.path.join(
        settings['session_dir'],
        f"session_{account_config['phone'].replace('+', '')}"
    )

    client = TelegramClient(
        session_path,
        account_config['api_id'],
        account_config['api_hash'],
        proxy=proxy
    )

    return client
