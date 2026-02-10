import click
import yaml
import logging
import asyncio
import os
from telegram_auto.app.database import init_db
from telegram_auto.app.account_manager import get_client
from telegram_auto.app.message_dispatcher import dispatch_initial_messages
from telegram_auto.app.reply_listener import setup_reply_listener

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

def load_config(config_path):
    with open(config_path, 'r') as f:
        return yaml.safe_load(f)

def ensure_dirs(cfg):
    db_dir = os.path.dirname(cfg['settings']['db_path'])
    session_dir = os.path.dirname(cfg['settings']['session_path'])
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    if session_dir:
        os.makedirs(session_dir, exist_ok=True)

@click.group()
def cli():
    pass

@cli.command()
@click.option('--config', default='config.yaml', help='Path to config file')
def init(config):
    """Initialize the database."""
    cfg = load_config(config)
    ensure_dirs(cfg)
    db_path = cfg['settings']['db_path']
    init_db(db_path)
    click.echo(f"Database initialized at {db_path}")

@cli.command()
@click.option('--config', default='config.yaml', help='Path to config file')
@click.option('--users', default='users.txt', help='Path to users list file')
def run(config, users):
    """Run the automation bot."""
    cfg = load_config(config)
    ensure_dirs(cfg)
    session_factory = init_db(cfg['settings']['db_path'])

    client = get_client(cfg)

    async def main_logic():
        # Start the client
        await client.start(phone=cfg['telegram']['phone'])

        if not await client.is_user_authorized():
            logger.error("Client not authorized. Please check your credentials.")
            return

        # Setup reply listener
        setup_reply_listener(client, session_factory, cfg)

        # Run dispatcher in the background
        asyncio.create_task(
            dispatch_initial_messages(client, session_factory, cfg, users)
        )

        logger.info("Bot is running...")

        # Wait for client to be disconnected
        await client.run_until_disconnected()

    try:
        asyncio.run(main_logic())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user.")

if __name__ == '__main__':
    cli()
