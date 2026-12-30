"""Interactive QR pairing in the operator's local terminal only."""
import asyncio
import getpass
import os

import qrcode
from telethon import TelegramClient, errors

from app.collector.config import TelegramConfig


async def pair():
    config = TelegramConfig.from_env()
    config.session_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(config.session_path.parent, 0o700)
    client = TelegramClient(str(config.session_path), config.api_id, config.api_hash,
                            flood_sleep_threshold=0)
    await client.connect()
    new_pairing = not await client.is_user_authorized()
    confirmed = False
    try:
        if new_pairing:
            qr = await client.qr_login()
            print("Scan this QR code using Telegram on your own device. Keep this terminal private.")
            image = qrcode.QRCode(border=1)
            image.add_data(qr.url)
            image.make(fit=True)
            image.print_ascii(invert=True)
            try:
                await qr.wait()
            except errors.SessionPasswordNeededError:
                password = getpass.getpass("Telegram 2FA password: ")
                await client.sign_in(password=password)
        me = await client.get_me()
        if not me:
            raise RuntimeError("Telegram account identity unavailable")
        print(f"Authorized account ID: {me.id}")
        if config.expected_owner_id is not None and me.id != config.expected_owner_id:
            raise RuntimeError("Account ID does not match TELEGRAM_EXPECTED_OWNER_ID")
        if config.expected_owner_id is None:
            typed = input("Type the same numeric account ID to confirm this is your account: ").strip()
            if typed != str(me.id):
                raise RuntimeError("Account identity not confirmed")
        if config.session_path.exists():
            os.chmod(config.session_path, 0o600)
        confirmed = True
        print("Pairing complete. Keep the session volume private.")
    finally:
        if new_pairing and not confirmed:
            try:
                await client.log_out()
            except Exception:
                pass
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(pair())
