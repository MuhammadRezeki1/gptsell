"""Passive read-only supplier identity/menu check. Does not click or send."""
import asyncio

from telethon import TelegramClient
from telethon.sessions import StringSession

from app.collector.config import FORBIDDEN_MENU, TelegramConfig, active_dashboard_session, view_only_menu_match
from app.parser import eligible_name


async def pilot():
    config = TelegramConfig.from_env()
    if config.supplier_peer_id is None:
        raise SystemExit("TELEGRAM_SUPPLIER_PEER_ID is required")
    if not config.permission_confirmed:
        raise SystemExit("Confirm supplier owner permission before reading the bot")
    dashboard_session = active_dashboard_session()
    if not dashboard_session and not config.session_path.exists():
        raise SystemExit("Pair the Telegram session locally first")
    session = StringSession(dashboard_session.read_text(encoding="utf-8")) if dashboard_session else str(config.session_path)
    client = TelegramClient(session, config.api_id, config.api_hash,
                            flood_sleep_threshold=0)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise SystemExit("Telegram session is not authorized")
        me = await client.get_me()
        if config.expected_owner_id is not None and me.id != config.expected_owner_id:
            raise SystemExit("Telegram account ID mismatch")
        if not config.supplier_username:
            raise SystemExit("TELEGRAM_SUPPLIER_USERNAME is required to resolve the bot safely")
        entity = await client.get_entity("@" + config.supplier_username)
        if entity.id != config.supplier_peer_id or not getattr(entity, "bot", False):
            raise SystemExit("Supplier peer ID does not resolve to the expected bot")
        print(f"Verified bot ID: {entity.id}")
        print(f"Verified username: @{getattr(entity, 'username', None) or '(none)'}")
        print("Configured supplier label:", config.supplier_name or "(none)")
        messages = await client.get_messages(entity, limit=5)
        labels = []
        for message in messages:
            if message.out or not message.buttons:
                continue
            labels.extend(button.text for row in message.buttons for button in row)
        print("Configured catalog labels seen:", ", ".join(s for s in labels if any(view_only_menu_match(s, item) for item in config.allowed_menu_labels)) or "none")
        print("GPT candidate detail labels:", ", ".join(s for s in labels if eligible_name(s) and not FORBIDDEN_MENU.search(s)) or "none")
        print("Pilot complete: no messages sent and no buttons clicked.")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(pilot())
