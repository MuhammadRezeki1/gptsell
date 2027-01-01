"""Single-session, view-only supplier collector with five-minute polling."""

import argparse
import asyncio
from collections import Counter
import fcntl
import hashlib
import json
import logging
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from urllib import request

from telethon import TelegramClient
from telethon.errors import FloodWaitError, RPCError
from telethon.sessions import StringSession
from telethon.tl import types

from app.collector.config import API_KEY_CATEGORY, FORBIDDEN_MENU, TelegramConfig, active_dashboard_session, view_only_menu_match
from app.collector.probe_menu import find_allowed_button, incoming_buttons, signature, updated_messages
from app.parser import Observation, description_from_detail, eligible_name, parse_detail


LOG = logging.getLogger("stockhub.collector")
API_URL = os.getenv("STOCKHUB_API_URL", "http://api:8000").rstrip("/")
MAX_RUN_SECONDS = 240
PRODUCT_LINE = re.compile(r"^\s*[^\w\n]{0,4}\s*Product\s*:\s*(.*?)\s*$", re.I | re.M)


def api_call(path: str, payload: dict | None = None):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload is not None else None
    token = os.environ["ADMIN_API_TOKEN"]
    req = request.Request(API_URL + path, data=body,
                          headers={"Content-Type": "application/json", "X-StockHub-Request": "1",
                                   "X-StockHub-Internal-Token": token})
    with request.urlopen(req, timeout=20) as response:
        return json.load(response)


def source_key(name: str) -> str:
    return "tg_" + hashlib.sha256(name.casefold().encode("utf-8")).hexdigest()[:24]


def parse_catalog_label(label: str) -> tuple[str, Observation] | None:
    """Catalog buttons expose stock status; reject non-GPT and unsafe actions."""
    if FORBIDDEN_MENU.search(label):
        return None
    parts = [part.strip() for part in label.split("·")]
    if len(parts) < 2 or not eligible_name(parts[0]):
        return None
    if parts[-1].casefold() == "sold out":
        observation = parse_detail("Stock: Sold Out")
    elif parts[-1].isdecimal() and len(parts) >= 3:
        observation = parse_detail(f"Stock: {parts[-1]}\nPrice: {parts[-2]}")
    else:
        return None
    if not observation.valid or observation.quantity is None:
        return None
    return parts[0], observation


def parse_api_category_label(label: str) -> tuple[str, Observation] | None:
    """Only read metadata for GPT variants inside the verified API Key category."""
    if FORBIDDEN_MENU.search(label):
        return None
    parts = [part.strip() for part in label.split("·")]
    if parts:
        parts[0] = re.sub(r"^[^\w]*", "", parts[0]).strip()
    if len(parts) != 2 or not eligible_name(f"{API_KEY_CATEGORY}: {parts[0]}"):
        return None
    observation = parse_detail("Stock: Sold Out") if parts[1].casefold() == "sold out" else parse_detail(
        "Price: " + parts[1])
    if not observation.valid or (observation.availability != "SOLD_OUT" and observation.price_idr is None):
        return None
    return parts[0], observation


def detail_text(observation: Observation) -> str:
    stock = "Sold Out" if observation.quantity == 0 else str(observation.quantity)
    lines = [f"Stock: {stock}"]
    prices = []
    if observation.price_usd is not None:
        prices.append(f"${observation.price_usd}")
    if observation.price_idr is not None:
        prices.append(f"Rp{observation.price_idr}")
    if prices:
        lines.append("Price: " + " / ".join(prices))
    return "\n".join(lines)


def detail_matches_name(text: str, name: str) -> bool:
    named = PRODUCT_LINE.findall(text)
    return len(named) <= 1 and (not named or named[0].strip().casefold() == name.strip().casefold())


def api_detail_matches_name(text: str, name: str) -> bool:
    """Match reordered supplier API names without accepting a different variant."""
    named = PRODUCT_LINE.findall(text)
    if len(named) != 1 or not named[0].strip().casefold().startswith("api key "):
        return False
    tokens = lambda value: Counter(re.findall(r"[a-z]+|\d+[a-z]*", value.casefold()))
    detail_tokens = tokens(named[0])
    detail_tokens.subtract({"api": 1, "key": 1, "token": 1})
    return +detail_tokens == tokens(name)


def changed_incoming(messages, previous):
    return [message for message in messages if not message.out
            and (message.id, message.edit_date) not in previous]


async def collect_from_supplier(config: TelegramConfig) -> list[dict]:
    credential = active_dashboard_session()
    if credential is None:
        raise RuntimeError("No active dashboard Telegram session")
    client = TelegramClient(StringSession(credential.read_text(encoding="utf-8")),
                            config.api_id, config.api_hash, flood_sleep_threshold=0)
    await client.connect()
    try:
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram session is no longer authorized")
        owner = await client.get_me()
        if config.expected_owner_id is None or owner.id != config.expected_owner_id:
            raise RuntimeError("Telegram account ID is missing or does not match")
        entity = await client.get_entity("@" + config.supplier_username)
        if entity.id != config.supplier_peer_id or not getattr(entity, "bot", False):
            raise RuntimeError("Supplier bot peer ID does not match")
        messages = await client.get_messages(entity, limit=10)
        if not any(view_only_menu_match("Products", item) for item in config.allowed_menu_labels):
            raise RuntimeError("Products is not configured in the view-only menu allowlist")
        products_button = None
        if not config.products_menu_text:
            try:
                products_button = find_allowed_button(messages, "Products")
            except RuntimeError:
                # Reply keyboards can be far behind the newest catalog/detail messages.
                history = await client.get_messages(entity, limit=100)
                products_button = find_allowed_button(history, "Products")

        async def open_catalog(current_messages):
            previous = signature(current_messages)
            if config.products_menu_text:
                # A verified default reply button sends exactly this text. Keep it
                # configured so older keyboard messages can leave the chat history.
                await asyncio.wait_for(client.send_message(entity, config.products_menu_text), timeout=10)
            else:
                await asyncio.wait_for(products_button.click(), timeout=10)
            current_messages = await updated_messages(client, entity, previous)
            fresh = changed_incoming(current_messages, previous)
            labels = [item.text for item in incoming_buttons(fresh)]
            if not any(parse_catalog_label(label) for label in labels):
                if not any(view_only_menu_match(label, "List All Products") for label in labels):
                    raise RuntimeError("No parseable GPT catalog or allowed List All Products menu")
                if not any(view_only_menu_match("List All Products", item) for item in config.allowed_menu_labels):
                    raise RuntimeError("List All Products is not configured in the allowlist")
                next_button = find_allowed_button(fresh, "List All Products")
                previous = signature(current_messages)
                await asyncio.wait_for(next_button.click(), timeout=10)
                current_messages = await updated_messages(client, entity, previous)
                fresh = changed_incoming(current_messages, previous)
            return current_messages, fresh

        messages, changed = await open_catalog(messages)

        candidates = []
        seen = set()
        for message in changed:
            for button in incoming_buttons([message]):
                parsed = parse_catalog_label(button.text)
                if not parsed or not isinstance(button.button.type, types.InlineButtonTypeCallback):
                    continue
                name, catalog_observation = parsed
                key = source_key(name)
                if key in seen:
                    continue
                seen.add(key)
                candidates.append((name, catalog_observation, button, message.id))
        if not candidates:
            raise RuntimeError("No eligible GPT products found in supplier catalog")

        max_details = min(int(os.getenv("SYNC_MAX_DETAILS", "20")), 20)
        if max_details < 1:
            raise RuntimeError("SYNC_MAX_DETAILS must be positive")
        observations = []
        opened = 0
        catalog_opens = 1
        detail_opened_since_catalog = False
        for name, catalog_observation, button, catalog_message_id in candidates[:20]:
            observation = catalog_observation
            source_message_id = catalog_message_id
            imported_detail = detail_text(observation)
            if opened >= max_details:
                if observation.availability == "AVAILABLE":
                    continue
            else:
                if detail_opened_since_catalog:
                    if catalog_opens >= 20:
                        LOG.warning("Skipped additional details: catalog page limit reached")
                        continue
                    messages, fresh_catalog = await open_catalog(messages)
                    catalog_opens += 1
                    refreshed = [(item, message.id) for message in fresh_catalog
                                 for item in incoming_buttons([message])
                                 if (parsed := parse_catalog_label(item.text))
                                 and source_key(parsed[0]) == source_key(name)
                                 and parsed[1].availability == observation.availability
                                 and isinstance(item.button.type, types.InlineButtonTypeCallback)]
                    if len(refreshed) != 1:
                        LOG.warning("Skipped one product: fresh catalog button was ambiguous")
                        continue
                    button, source_message_id = refreshed[0]
                    detail_opened_since_catalog = False
                opened += 1
                previous = signature(messages)
                await asyncio.wait_for(button.click(), timeout=10)
                detail_messages = await updated_messages(client, entity, previous)
                messages = detail_messages
                detail_opened_since_catalog = True
                details = changed_incoming(detail_messages, previous)
                verified = [(message, parse_detail(message.message or "")) for message in details
                            if detail_matches_name(message.message or "", name)]
                verified = [(message, result) for message, result in verified
                            if result.valid and result.quantity is not None]
                if len(verified) == 1:
                    source_message_id = verified[0][0].id
                    observation = verified[0][1]
                    imported_detail = verified[0][0].message or imported_detail
                elif observation.availability == "AVAILABLE":
                    LOG.warning("Skipped one product: detail format was ambiguous")
                    continue
                else:
                    descriptions = [description_from_detail(message.message or "") for message in details
                                    if detail_matches_name(message.message or "", name)]
                    descriptions = [value for value in descriptions if value]
                    if len(descriptions) == 1:
                        imported_detail += "\nDetails\n" + descriptions[0]
            observations.append({
                "source_key": source_key(name),
                "source_name": name,
                "detail_text": imported_detail,
                "source_message_id": source_message_id,
            })

        if any(view_only_menu_match(API_KEY_CATEGORY, item) for item in config.allowed_menu_labels):
            async def open_api_category(current_messages):
                current_messages, fresh = await open_catalog(current_messages)
                category_button = find_allowed_button(fresh, API_KEY_CATEGORY)
                if not isinstance(category_button.button.type, types.InlineButtonTypeCallback):
                    raise RuntimeError("API Key ChatGPT is not a view-only category button")
                previous = signature(current_messages)
                await asyncio.wait_for(category_button.click(), timeout=10)
                current_messages = await updated_messages(client, entity, previous)
                fresh = changed_incoming(current_messages, previous)
                if not any(parse_api_category_label(button.text) for button in incoming_buttons(fresh)):
                    raise RuntimeError("API Key ChatGPT category has no parseable GPT variants")
                return current_messages, fresh

            messages, fresh_api = await open_api_category(messages)
            api_candidates = []
            for message in fresh_api:
                for button in incoming_buttons([message]):
                    parsed = parse_api_category_label(button.text)
                    if parsed and isinstance(button.button.type, types.InlineButtonTypeCallback):
                        api_candidates.append((parsed[0], parsed[1], button, message.id))
            api_seen = set()
            api_refresh_required = False
            for name, category_observation, button, message_id in api_candidates:
                product_name = f"{API_KEY_CATEGORY}: {name}"
                key = source_key(product_name)
                if key in api_seen or len(observations) >= 20:
                    continue
                api_seen.add(key)
                if api_refresh_required:
                    messages, fresh_api = await open_api_category(messages)
                    refreshed = [(item, message.id) for message in fresh_api
                                 for item in incoming_buttons([message])
                                 if (parsed := parse_api_category_label(item.text))
                                 and parsed[0].casefold() == name.casefold()
                                 and isinstance(item.button.type, types.InlineButtonTypeCallback)]
                    if len(refreshed) != 1:
                        LOG.warning("Skipped one API Key GPT variant: category button changed")
                        continue
                    button, message_id = refreshed[0]
                    api_refresh_required = False
                if category_observation.availability == "SOLD_OUT":
                    imported_detail = detail_text(category_observation)
                elif opened >= max_details:
                    continue
                else:
                    opened += 1
                    previous = signature(messages)
                    api_refresh_required = True
                    try:
                        await asyncio.wait_for(button.click(), timeout=10)
                    except (RPCError, asyncio.TimeoutError):
                        LOG.warning("Retrying one API Key GPT detail after supplier rejected its button")
                        messages, fresh_api = await open_api_category(messages)
                        retry_buttons = [item for item in incoming_buttons(fresh_api)
                                         if (parsed := parse_api_category_label(item.text))
                                         and parsed[0].casefold() == name.casefold()
                                         and isinstance(item.button.type, types.InlineButtonTypeCallback)]
                        if len(retry_buttons) != 1:
                            LOG.warning("Skipped one API Key GPT variant: fresh detail button was ambiguous")
                            continue
                        button = retry_buttons[0]
                        previous = signature(messages)
                        try:
                            await asyncio.wait_for(button.click(), timeout=10)
                        except (RPCError, asyncio.TimeoutError):
                            LOG.warning("Skipped one API Key GPT variant: supplier rejected its detail button twice")
                            continue
                    try:
                        messages = await updated_messages(client, entity, previous)
                    except RuntimeError:
                        LOG.warning("Skipped one API Key GPT variant: supplier detail did not update")
                        continue
                    details = changed_incoming(messages, previous)
                    verified = [(message, parse_detail(message.message or "")) for message in details
                                if api_detail_matches_name(message.message or "", name)]
                    verified = [(message, parsed) for message, parsed in verified
                                if parsed.valid and parsed.quantity is not None
                                and (parsed.availability == "SOLD_OUT" or parsed.price_idr is not None)]
                    if len(verified) == 1:
                        message_id = verified[0][0].id
                        imported_detail = verified[0][0].message
                    else:
                        LOG.warning("Skipped one API Key GPT variant: detail format was ambiguous")
                        continue
                observations.append({"source_key": key, "source_name": product_name,
                                     "detail_text": imported_detail, "source_message_id": message_id})
        if not observations:
            raise RuntimeError("No verified GPT stock observations to import")
        LOG.info("Read %d eligible GPT observations; %d detail views opened", len(observations), opened)
        return observations
    finally:
        await client.disconnect()


@contextmanager
def collector_lock():
    lock_path = Path("/secure/collector.lock")
    with lock_path.open("a+") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Another collector instance is active") from None
        try:
            yield
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


async def sync_once(config: TelegramConfig):
    if not config.permission_confirmed or not config.supplier_peer_id or not config.supplier_username:
        raise RuntimeError("Supplier identity or permission is not configured")
    with collector_lock():
        suppliers = api_call("/v1/admin/suppliers")
        matches = [item for item in suppliers if item["telegram_peer_id"] == config.supplier_peer_id
                   and item["permission_confirmed"] and item["enabled"]]
        if len(matches) != 1:
            raise RuntimeError("Supplier database record is disabled or permission does not match")
        observations = await collect_from_supplier(config)
        result = api_call("/v1/admin/import", {"supplier_id": matches[0]["id"], "observations": observations})
        LOG.info("Sync run imported %d products; rejected %d", result["parsed_count"], result["rejected_count"])
        return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    config = TelegramConfig.from_env()
    if not args.once and not config.sync_enabled:
        LOG.info("SYNC_ENABLED=false; collector worker is stopped")
        return
    if args.once:
        asyncio.run(asyncio.wait_for(sync_once(config), timeout=MAX_RUN_SECONDS))
        return
    # Keep the five-minute interval even when the service is restarted.
    time.sleep(config.interval_seconds)
    while True:
        started = time.monotonic()
        flood_wait_seconds = 0
        try:
            asyncio.run(asyncio.wait_for(sync_once(config), timeout=MAX_RUN_SECONDS))
        except FloodWaitError as exc:
            flood_wait_seconds = max(0, exc.seconds)
            LOG.warning("Telegram rate limit; waiting at least %d seconds before retry", flood_wait_seconds)
        except Exception:
            LOG.exception("Supplier sync failed; next attempt after the configured interval")
        time.sleep(max(0, flood_wait_seconds, config.interval_seconds - (time.monotonic() - started)))


if __name__ == "__main__":
    main()
