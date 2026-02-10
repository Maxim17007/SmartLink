from telethon import TelegramClient
import socks

def get_client(config):
    tg_config = config['telegram']
    proxy_config = config['proxy']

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

    client = TelegramClient(
        config['settings']['session_path'],
        tg_config['api_id'],
        tg_config['api_hash'],
        proxy=proxy
    )

    return client
