"""One-shot, allowlisted supplier menu probe; never touches purchase actions."""

import argparse
import asyncio
import re

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl import types

from app.collector.config import TelegramConfig, active_dashboard_session, view_only_menu_match
from app.collector.config import FORBIDDEN_MENU
from app.parser import eligible_name, parse_detail


SAFE_BUTTON_TYPES = (types.ButtonTypeDefault, types.InlineButtonTypeCallback)


def incoming_buttons(messages):
    for message in messages:
        if message.out or not message.buttons:
            continue
        for row in message.buttons:
            for button in row:
                yield button


def find_allowed_button(messages, label):
    matches = [button for button in incoming_buttons(messages)
               if view_only_menu_match(button.text, label)
               and isinstance(button.button.type, SAFE_BUTTON_TYPES)]
    if not matches:
        raise RuntimeError(f"Allowed menu button {label!r} was not found with a safe button type")
    return matches[0]


def signature(messages):
    return [(message.id, message.edit_date) for message in messages if not message.out]


async def updated_messages(client, entity, before):
    for _ in range(10):
        await asyncio.sleep(1)
        messages = await client.get_messages(entity, limit=10)
        if signature(messages) != before:
            return messages
    raise RuntimeError("Supplier did not return a new or edited message within 10 seconds")


async def run_probe(click: bool, click_cdk: bool):
    config = TelegramConfig.from_env()
    if not config.permission_confirmed or not config.supplier_username or not config.supplier_peer_id:
        raise SystemExit("Supplier permission, username and peer ID are required")
    credential = active_dashboard_session()
    if credential is None:
        raise SystemExit("No active dashboard Telegram session")
    client = TelegramClient(StringSession(credential.read_text(encoding="utf-8")),
                            config.api_id, config.api_hash, flood_sleep_threshold=0)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram session is no longer authorized")
        me = await client.get_me()
        if config.expected_owner_id is not None and me.id != config.expected_owner_id:
            raise RuntimeError("Telegram account ID changed")
        entity = await client.get_entity("@" + config.supplier_username)
        if entity.id != config.supplier_peer_id or not getattr(entity, "bot", False):
            raise RuntimeError("Supplier bot identity does not match configured peer ID")
        messages = await client.get_messages(entity, limit=10)
        products_button = find_allowed_button(messages, "Products")
        print("Verified supplier peer ID:", entity.id)
        print("Products button type:", type(products_button.button.type).__name__)
        if not click:
            prefix = "chatgpt plus official subscriptions legal (cdk)"
            detail_types = [type(button.button.type).__name__ for button in incoming_buttons(messages)
                            if button.text.casefold().startswith(prefix)]
            print("Recent CDK detail button types:", ", ".join(detail_types) or "none")
            for message in messages:
                if message.out:
                    continue
                parsed = parse_detail(message.message or "")
                if parsed.valid and parsed.quantity is not None:
                    print("Recent parsed metadata:", "stock", parsed.quantity, "IDR", parsed.price_idr,
                          "USD", parsed.price_usd, "availability", parsed.availability)
                for line in (message.message or "").splitlines():
                    if re.search(r"\b(stock|price)\b", line, re.I) and not FORBIDDEN_MENU.search(line):
                        safe_line = re.sub(r"[^A-Za-z0-9 .,/$:()%-]", "", line).strip()[:160]
                        if safe_line:
                            print("Recent stock/price line:", safe_line)
            print("Dry run: no menu action sent")
            return
        previous = signature(messages)
        await asyncio.wait_for(products_button.click(), timeout=10)
        messages = await updated_messages(client, entity, previous)
        changed = [message for message in messages if not message.out
                   and (message.id, message.edit_date) not in previous]
        labels = [button.text for button in incoming_buttons(changed)]
        print("Menu labels after Products:", ", ".join(dict.fromkeys(labels)) or "none")
        print("GPT detail candidates:", ", ".join(label for label in dict.fromkeys(labels)
              if eligible_name(label) and not FORBIDDEN_MENU.search(label)) or "none")
        print("List All Products visible:", any(view_only_menu_match(label, "List All Products") for label in labels))
        previews = [parse_detail(message.message or "") for message in changed]
        print("Parsed stock observations:", sum(item.valid and item.quantity is not None for item in previews))
        print("Actions sent: Products only; no purchase or payment action")
        if click_cdk:
            prefix = "chatgpt plus official subscriptions legal (cdk)"
            candidates = [button for button in incoming_buttons(changed)
                          if button.text.casefold().startswith(prefix)]
            print("CDK candidate button types:", ", ".join(type(button.button.type).__name__ for button in candidates) or "none")
            matches = [button for button in incoming_buttons(changed)
                       if button.text.casefold().startswith(prefix)
                       and eligible_name(button.text)
                       and not FORBIDDEN_MENU.search(button.text)
                       and isinstance(button.button.type, SAFE_BUTTON_TYPES)]
            if len(matches) != 1:
                raise RuntimeError("A unique safe CDK product detail button was not found")
            print("CDK detail button type:", type(matches[0].button.type).__name__)
            previous = signature(messages)
            await asyncio.wait_for(matches[0].click(), timeout=10)
            details = await updated_messages(client, entity, previous)
            changed_details = [message for message in details if not message.out
                               and (message.id, message.edit_date) not in previous]
            parsed = [parse_detail(message.message or "") for message in changed_details]
            for item in parsed:
                if item.valid and item.quantity is not None:
                    print("CDK detail metadata:", "stock", item.quantity, "IDR", item.price_idr,
                          "USD", item.price_usd, "availability", item.availability)
            print("Actions sent: Products and one CDK detail only; no purchase or payment action")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--click-products", action="store_true")
    parser.add_argument("--click-cdk", action="store_true")
    arguments = parser.parse_args()
    asyncio.run(run_probe(arguments.click_products or arguments.click_cdk, arguments.click_cdk))
