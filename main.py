import click
import yaml
import logging
import asyncio
import os
from telegram_auto.app.database import init_db, UserProgress, Account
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
    session_dir = cfg['settings']['session_dir']
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    if session_dir:
        os.makedirs(session_dir, exist_ok=True)

@click.group()
def cli():
    pass

@cli.command()
@click.option('--config', default='config.yaml', help='Path to config file')
@click.option('--users', default='users.txt', help='Path to users list file')
def init(config, users):
    """Initialize the database and load users."""
    cfg = load_config(config)
    ensure_dirs(cfg)
    db_path = cfg['settings']['db_path']
    session_factory = init_db(db_path)

    session = session_factory()
    try:
        # Sync accounts from config
        for acc_cfg in cfg['accounts']:
            phone = acc_cfg['phone']
            acc = session.query(Account).filter_by(phone=phone).first()
            if not acc:
                acc = Account(phone=phone)
                session.add(acc)

        # Load users
        if os.path.exists(users):
            with open(users, 'r') as f:
                usernames = [line.strip() for line in f if line.strip()]

            count = 0
            for username in usernames:
                existing = session.query(UserProgress).filter_by(username=username).first()
                if not existing:
                    user = UserProgress(username=username, status='pending')
                    session.add(user)
                    count += 1
            session.commit()
            click.echo(f"Loaded {count} new users from {users}")
        else:
            click.echo(f"Users file {users} not found.")

        session.commit()
    finally:
        session.close()

    click.echo(f"Database initialized at {db_path}")

@cli.command()
@click.option('--config', default='config.yaml', help='Path to config file')
def login(config):
    """Log in to all accounts defined in config."""
    cfg = load_config(config)
    ensure_dirs(cfg)

    async def login_all():
        for acc_cfg in cfg['accounts']:
            click.echo(f"Logging in to {acc_cfg['phone']}...")
            client = get_client(acc_cfg, cfg['settings'])
            await client.start(phone=acc_cfg['phone'])
            me = await client.get_me()
            click.echo(f"Successfully logged in as {me.first_name} ({acc_cfg['phone']})")
            await client.disconnect()

    asyncio.run(login_all())

@cli.command()
@click.option('--config', default='config.yaml', help='Path to config file')
def run(config):
    """Run the automation bot for all accounts."""
    cfg = load_config(config)
    ensure_dirs(cfg)
    session_factory = init_db(cfg['settings']['db_path'])

    async def run_account(acc_cfg):
        phone = acc_cfg['phone']
        client = get_client(acc_cfg, cfg['settings'])

        try:
            await client.start(phone=phone)

            if not await client.is_user_authorized():
                logger.error(f"[{phone}] Client not authorized. Run 'login' command first.")
                return

            logger.info(f"[{phone}] Account started.")

            # Setup reply listener
            setup_reply_listener(client, session_factory, cfg, phone)

            # Run dispatcher
            await dispatch_initial_messages(client, session_factory, cfg, phone)

        except Exception as e:
            logger.error(f"[{phone}] Error in account task: {e}")
        finally:
            await client.disconnect()

    async def main_logic():
        tasks = []
        for acc_cfg in cfg['accounts']:
            tasks.append(run_account(acc_cfg))

        if not tasks:
            logger.error("No accounts found in config.")
            return

        logger.info(f"Starting {len(tasks)} account tasks...")
        await asyncio.gather(*tasks)

    try:
        asyncio.run(main_logic())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user.")

if __name__ == '__main__':
    cli()
