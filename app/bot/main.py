"""Telegram Bot API long polling. No orders or payments are accepted here."""

import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import error, request

import psycopg
from psycopg.rows import dict_row

from app.pricing import MARKUP_IDR


LOG = logging.getLogger("stockhub.bot")
POLL_SECONDS = 25
PAGE_SIZE = 6
IMAGE_DIR = Path(__file__).resolve().parent / "product_images"


def rupiah(value: int) -> str:
    return "Rp" + f"{value:,}".replace(",", ".")


class BotAPIError(Exception):
    def __init__(self, method: str, status: int | None = None):
        self.method = method
        self.status = status
        super().__init__(f"Telegram {method} failed (HTTP {status or 'network'})")


class BotAPI:
    def __init__(self, token: str):
        if not token or ":" not in token:
            raise ValueError("TELEGRAM_BOT_TOKEN is missing or malformed")
        self._base = "https://api.telegram.org/bot" + token + "/"

    def call(self, method: str, payload: dict | None = None, timeout: int = 10):
        body = json.dumps(payload or {}, separators=(",", ":")).encode("utf-8")
        req = request.Request(
            self._base + method,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=timeout) as response:
                result = json.load(response)
        except error.HTTPError as exc:
            raise BotAPIError(method, exc.code) from None
        except (error.URLError, TimeoutError, OSError, ValueError):
            # urllib exceptions can include the token-bearing URL; never log them.
            raise BotAPIError(method) from None
        if not result.get("ok"):
            raise BotAPIError(method, result.get("error_code"))
        return result["result"]

    def send_photo(self, chat_id: int, path: Path, caption: str, reply_markup: dict):
        """Upload a bundled product card through Telegram's multipart sendPhoto API."""
        boundary = "stockhub" + secrets.token_hex(12)
        fields = {
            "chat_id": str(chat_id),
            "caption": caption,
            "reply_markup": json.dumps(reply_markup, ensure_ascii=False),
        }
        parts = []
        for name, value in fields.items():
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8"))
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"product.png\"\r\nContent-Type: image/png\r\n\r\n".encode("ascii"))
        parts.append(path.read_bytes())
        parts.append(f"\r\n--{boundary}--\r\n".encode("ascii"))
        req = request.Request(
            self._base + "sendPhoto",
            data=b"".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=30) as response:
                result = json.load(response)
        except error.HTTPError as exc:
            raise BotAPIError("sendPhoto", exc.code) from None
        except (error.URLError, TimeoutError, OSError, ValueError):
            raise BotAPIError("sendPhoto") from None
        if not result.get("ok"):
            raise BotAPIError("sendPhoto", result.get("error_code"))
        return result["result"]


def approved_products(database_url: str, stale_seconds: int):
    """Only publish fresh, available and explicitly approved GPT products."""
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute(
            """SELECT cp.display_name, cp.display_price_idr, sp.source_key, sp.description,
                      sp.last_stock, sp.last_verified_at
               FROM catalog_products cp
               JOIN source_products sp ON sp.id = cp.source_product_id
               JOIN suppliers s ON s.id = sp.supplier_id
               WHERE cp.approval_status = 'APPROVED' AND cp.enabled
                 AND s.enabled AND s.permission_confirmed
                 AND sp.category = 'GPT' AND sp.availability = 'AVAILABLE'
                 AND sp.last_stock > 0
                 AND cp.display_price_idr = sp.last_cost_idr + %s
                 AND sp.last_verified_at >= now() - (%s * interval '1 second')
                 AND (SELECT ss.availability FROM stock_snapshots ss
                      WHERE ss.source_product_id = sp.id
                      ORDER BY ss.observed_at DESC, ss.id DESC LIMIT 1) = 'AVAILABLE'
               ORDER BY cp.display_name, sp.id""",
            (stale_seconds, MARKUP_IDR),
        ).fetchall()


def monitored_products(database_url: str, stale_seconds: int):
    """Fresh supplier stock for the Telegram admin's private preview only."""
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute(
            """SELECT sp.source_key, sp.source_name, sp.description, sp.description_verified_at,
                      sp.last_stock, sp.availability, sp.last_verified_at,
                      cp.approval_status, cp.display_price_idr
               FROM source_products sp
               JOIN suppliers s ON s.id = sp.supplier_id
               JOIN catalog_products cp ON cp.source_product_id = sp.id
               WHERE s.enabled AND s.permission_confirmed AND sp.category = 'GPT'
                 AND sp.availability IN ('AVAILABLE', 'SOLD_OUT')
                 AND sp.last_verified_at >= now() - (%s * interval '1 second')
                 AND (SELECT ss.availability FROM stock_snapshots ss
                      WHERE ss.source_product_id = sp.id
                      ORDER BY ss.observed_at DESC, ss.id DESC LIMIT 1) = sp.availability
               ORDER BY sp.source_name, sp.id""",
            (stale_seconds,),
        ).fetchall()


def page_items(products: list[dict], page: int) -> tuple[list[dict], int, int]:
    total_pages = max(1, (len(products) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(page, 1), total_pages)
    return products[(page - 1) * PAGE_SIZE:page * PAGE_SIZE], page, total_pages


def catalog_text(products: list[dict], stock_only: bool = False, *, page: int = 1) -> str:
    if not products:
        return "Belum ada produk GPT dengan stok terverifikasi yang disetujui untuk ditampilkan."
    heading = "📦 Stok GPT tersedia" if stock_only else "📋 Katalog GPT"
    items, page, total_pages = page_items(products, page)
    names = [f"{index}. {visible_product_name(product['display_name'])}" for index, product in
             enumerate(items, (page - 1) * PAGE_SIZE + 1)]
    return (heading + "\n\n" + "\n".join(names) +
            f"\n\nHalaman {page}/{total_pages} · {len(products)} produk." +
            "\n\nKetuk tombol nomor produk untuk melihat stok, harga, dan deskripsi.\n"
            "Pembayaran QRIS segera hadir; pesanan belum aktif.")


def product_text(products: list[dict], number: int) -> str:
    if number < 1 or number > len(products):
        return "Nomor produk tidak tersedia. Buka /catalog untuk daftar terbaru."
    product = products[number - 1]
    description = product.get("description") or ""
    description = "\n".join(line for line in description.splitlines()
                            if not re.search(r"\b(?:tap|click).{0,60}\bredeem\b|\bin this bot\b", line, re.I)).strip()
    description = description or "Deskripsi supplier belum tersedia."
    verified_at = product.get("last_verified_at")
    checked = ""
    if isinstance(verified_at, datetime):
        checked = "\nDiperbarui: " + verified_at.astimezone(timezone(timedelta(hours=7))).strftime("%d-%m-%Y %H:%M WIB")
    return (f"🛒 {visible_product_name(product['display_name'])}\n"
            f"📦 Stok: {product['last_stock']} unit\n"
            f"💰 Harga: {rupiah(product['display_price_idr'])} per unit{checked}\n\n"
            f"📄 Deskripsi supplier:\n{description}\n\n"
            "Stok dan harga mengikuti sinkronisasi terakhir. Pembayaran QRIS segera hadir; pesanan belum aktif.")


def admin_product_text(product: dict) -> str:
    description = product.get("description") or (
        "Supplier tidak menyediakan deskripsi saat Sold Out."
        if product.get("availability") == "SOLD_OUT" else "Deskripsi supplier belum tersedia.")
    description = "\n".join(line for line in description.splitlines()
                            if not re.search(r"\b(?:tap|click).{0,60}\bredeem\b|\bin this bot\b", line, re.I)).strip()
    description = description or "Deskripsi supplier belum tersedia."
    stock = str(product["last_stock"]) + " unit" if product["availability"] == "AVAILABLE" else "Sold Out"
    price = product.get("display_price_idr")
    price_label = rupiah(price) + " per unit" if price is not None else "Belum tersedia"
    checked = product.get("last_verified_at")
    checked_label = (checked.astimezone(timezone(timedelta(hours=7))).strftime("%d-%m-%Y %H:%M WIB")
                     if isinstance(checked, datetime) else "Belum diketahui")
    description_heading = "Deskripsi terakhir saat tersedia" if (
        product["availability"] == "SOLD_OUT" and product.get("description")) else "Deskripsi supplier"
    description_checked = product.get("description_verified_at")
    description_time = (" (dibaca " + description_checked.astimezone(
        timezone(timedelta(hours=7))).strftime("%d-%m-%Y %H:%M WIB") + ")"
        if description_heading != "Deskripsi supplier" and isinstance(description_checked, datetime) else "")
    return (f"🔎 Preview admin: {visible_product_name(product['source_name'])}\n"
            f"📦 Stok: {stock}\n"
            f"💰 Harga: {price_label}\n"
            f"🛡️ Review: {product['approval_status']}\n"
            f"🕒 Diperbarui: {checked_label}\n\n"
            f"📄 {description_heading}{description_time}:\n{description}\n\n"
            "Data monitor internal. Produk PENDING tidak tampil ke buyer. Pembayaran belum aktif.")


def menu_keyboard() -> dict:
    return {"inline_keyboard": [
        [{"text": "📋 Katalog GPT", "callback_data": "catalog"}],
        [{"text": "📦 Stok tersedia", "callback_data": "stock"}],
        [{"text": "ℹ️ Bantuan", "callback_data": "help"}],
    ]}


def visible_product_name(name: str) -> str:
    """Keep the supplier's variant wording without a misleading green stock cue."""
    return re.sub(r"\s*✅", "", name).strip()


def short_product_label(name: str) -> str:
    """Keep Telegram buttons readable; the message above carries the full name."""
    name = visible_product_name(name)
    lowered = name.casefold()
    if lowered.startswith("api key chatgpt: "):
        variant = name.partition(": ")[2]
        variant = re.sub(r"^ChatGPT Plus route\b", "Plus", variant, flags=re.I)
        variant = re.sub(r"^GPT UltraFast\b", "UltraFast", variant, flags=re.I)
        variant = re.sub(r"^Relay Official OpenAI\b", "Relay", variant, flags=re.I)
        variant = re.sub(r"^GPT Image\b", "Image", variant, flags=re.I)
        return "API " + variant
    if "team/business" in lowered:
        return "GPT Team"
    if "gopay" in lowered:
        return "GPT Gopay Codex" if "codex" in lowered else "GPT Gopay Mail"
    if "upi" in lowered:
        return "GPT UPI Codex" if "codex" in lowered else "GPT UPI Mail"
    if "cdk" in lowered:
        return "GPT Plus CDK"
    if "free" in lowered:
        return "GPT Free Codex" if "codex" in lowered else "GPT Free"
    compact = re.sub(r"^chatgpt\b", "GPT", name.strip(), flags=re.I)
    return compact if len(compact) <= 25 else compact[:24].rstrip() + "…"


def catalog_keyboard(products: list[dict], *, admin: bool = False,
                     page: int = 1, view: str | None = None) -> dict:
    rows = []
    items, page, total_pages = page_items(products, page)
    for index, product in enumerate(items, (page - 1) * PAGE_SIZE + 1):
        key = product.get("source_key", "")
        if not re.fullmatch(r"tg_[0-9a-f]{24}", key):
            continue
        label = (product.get("source_name") if admin else product.get("display_name") or "").strip()
        status = (" · Habis" if product.get("availability") == "SOLD_OUT" else " · Ready") if admin else ""
        short = short_product_label(label)
        limit = 28 - len(f"{index}. ") - len(status)
        if len(short) > limit:
            short = short[:max(1, limit - 1)].rstrip() + "…"
        rows.append([{"text": f"{index}. {short}{status}",
                      "callback_data": ("admin_product:" if admin else "product:") + key}])
    rows.append([{"text": "🏠 Menu utama", "callback_data": "menu"}])
    if total_pages > 1:
        view = view or ("stock" if admin else "catalog")
        navigation = []
        if page > 1:
            navigation.append({"text": "⬅️ Sebelumnya", "callback_data": f"{view}_page:{page - 1}"})
        navigation.append({"text": f"{page}/{total_pages}", "callback_data": "page_noop"})
        if page < total_pages:
            navigation.append({"text": "Berikutnya ➡️", "callback_data": f"{view}_page:{page + 1}"})
        rows.insert(-1, navigation)
    return {"inline_keyboard": rows}


def detail_keyboard(*, admin: bool = False, available: bool = True) -> dict:
    rows = []
    if available:
        rows.append([{"text": "💳 Bayar via QRIS (segera)", "callback_data": "qris_soon"}])
    rows.append([{"text": "❌ Batalkan", "callback_data": "cancel"}])
    rows.append([
        {"text": "⬅️ Kembali", "callback_data": "stock" if admin else "catalog"},
        {"text": "🏠 Menu", "callback_data": "menu"},
    ])
    return {"inline_keyboard": rows}


def send_detail(api: BotAPI, chat_id: int, product: dict, *, admin: bool = False) -> None:
    detail = admin_product_text(product) if admin else product_text([product], 1)
    markup = detail_keyboard(admin=admin, available=product.get("availability") != "SOLD_OUT")
    key = product.get("source_key", "")
    path = (IMAGE_DIR / (key + ".png") if product.get("availability") != "SOLD_OUT"
            and re.fullmatch(r"tg_[0-9a-f]{24}", key) else None)
    if path and path.is_file():
        try:
            if len(detail) <= 1024:
                api.send_photo(chat_id, path, detail, markup)
            else:
                api.send_photo(chat_id, path, visible_product_name(product.get("source_name") or product.get("display_name") or "Produk GPT")[:900], markup)
                api.call("sendMessage", {"chat_id": chat_id, "text": detail,
                                         "reply_markup": markup})
            return
        except BotAPIError as exc:
            LOG.warning("Product image unavailable; sending text detail: %s", exc)
    api.call("sendMessage", {"chat_id": chat_id, "text": detail,
                             "reply_markup": markup})


def monitor_text(products: list[dict], *, heading: str = "Monitor stok GPT untuk admin:",
                 page: int = 1) -> str:
    if not products:
        return "Belum ada stok supplier yang segar. Periksa Sync history di dashboard."
    items, page, total_pages = page_items(products, page)
    names = [f"{index}. {visible_product_name(product['source_name'])}" for index, product in
             enumerate(items, (page - 1) * PAGE_SIZE + 1)]
    return (heading + "\n\n" + "\n".join(names) +
            f"\n\nHalaman {page}/{total_pages} · {len(products)} produk." +
            "\n\nKetuk tombol nomor produk untuk melihat stok, harga, deskripsi, dan status review.\n"
            "Data monitor internal. Produk PENDING tidak tampil ke buyer.")


def response_for(text: str, database_url: str, stale_seconds: int, *, is_admin: bool = False) -> str:
    normalized = text.strip().lower()
    command = normalized.split(maxsplit=1)[0].split("@", 1)[0] if normalized else ""
    if command in ("/start", "start"):
        return (
            "Selamat datang di GPTSellerZ.\n"
            "Pilih Katalog GPT atau Stok tersedia, lalu ketuk nama produk untuk melihat stok, harga, dan detail.\n"
            "Pembayaran QRIS segera hadir; pesanan belum aktif."
            + ("\nAdmin: /preview menampilkan stok hasil collect." if is_admin else "")
        )
    if command == "/help" or normalized == "bantuan":
        return ("Perintah: /start, /catalog, /stock, /orders, /help. Pilih produk melalui tombol katalog. "
                "Katalog pelanggan hanya menampilkan produk yang disetujui."
                + (" Admin dapat memakai /preview atau /stock untuk melihat hasil collect." if is_admin else ""))
    if command == "/orders" or normalized == "pesanan saya":
        return "Fitur pesanan belum aktif."
    if command == "/preview":
        if not is_admin:
            return "Perintah ini hanya tersedia untuk admin."
        try:
            return monitor_text(monitored_products(database_url, stale_seconds))
        except psycopg.Error:
            LOG.exception("Monitor database query failed")
            return "Stok monitor sementara tidak tersedia. Coba lagi nanti."
    if command == "/product":
        parts = normalized.split()
        if len(parts) != 2 or not parts[1].isdecimal():
            return "Gunakan /product <nomor> dari daftar /catalog."
        try:
            return product_text(approved_products(database_url, stale_seconds), int(parts[1]))
        except psycopg.Error:
            LOG.exception("Product database query failed")
            return "Detail produk sementara tidak tersedia. Coba lagi nanti."
    if command in ("/catalog", "/stock") or normalized in ("katalog gpt", "stok"):
        try:
            if is_admin and (command == "/stock" or normalized == "stok"):
                return monitor_text(monitored_products(database_url, stale_seconds))
            products = approved_products(database_url, stale_seconds)
            if not products and is_admin:
                monitored = monitored_products(database_url, stale_seconds)
                if monitored:
                    return ("Katalog pelanggan menunggu review produk.\n"
                            + monitor_text(monitored, heading="Preview katalog GPT untuk admin:"))
        except psycopg.Error:
            LOG.exception("Catalog database query failed")
            return "Katalog sementara tidak tersedia. Coba lagi nanti."
        return catalog_text(products, stock_only=command == "/stock" or normalized == "stok")
    return "Perintah tidak dikenali. Ketik /help untuk melihat menu."


def handle_update(api: BotAPI, update: dict, database_url: str, stale_seconds: int,
                  admin_user_ids: frozenset[int] = frozenset()) -> None:
    callback = update.get("callback_query") or {}
    message = (callback.get("message") if callback else update.get("message")) or {}
    chat = message.get("chat") or {}
    sender = callback.get("from") if callback else message.get("from")
    sender_id = (sender or {}).get("id")
    if chat.get("type") != "private" or (callback and chat.get("id") != sender_id):
        return
    is_admin = sender_id in admin_user_ids and chat.get("id") == sender_id
    page = 1
    page_action = False
    if callback:
        if not isinstance(callback.get("data"), str):
            return
        action = callback["data"]
        if action == "qris_soon":
            api.call("answerCallbackQuery", {"callback_query_id": callback["id"],
                                             "text": "Pembayaran QRIS segera hadir. Belum ada pesanan atau tagihan dibuat.",
                                             "show_alert": True})
            return
        api.call("answerCallbackQuery", {"callback_query_id": callback["id"]})
        if action == "page_noop":
            return
        page_match = re.fullmatch(r"(catalog|stock|preview)_page:([1-9][0-9]{0,2})", action)
        if page_match:
            view, number = page_match.groups()
            if view == "preview" and not is_admin:
                return
            page = int(number)
            page_action = True
            action = view
        if action == "cancel":
            api.call("sendMessage", {"chat_id": chat["id"],
                                     "text": "Proses dibatalkan. Belum ada pesanan atau pembayaran yang dibuat.",
                                     "reply_markup": {"inline_keyboard": [[
                                         {"text": "⬅️ Kembali", "callback_data": "stock" if is_admin else "catalog"},
                                         {"text": "🏠 Menu", "callback_data": "menu"}]]}})
            return
        text = {"menu": "/start", "catalog": "/catalog", "stock": "/stock",
                "preview": "/preview", "help": "/help"}.get(action)
        if action.startswith("admin_product:"):
            if not is_admin:
                api.call("sendMessage", {"chat_id": chat["id"], "text": "Preview ini hanya untuk admin.",
                                         "reply_markup": menu_keyboard()})
                return
            key = action.partition(":")[2]
            product = None
            if re.fullmatch(r"tg_[0-9a-f]{24}", key):
                try:
                    product = next((p for p in monitored_products(database_url, stale_seconds)
                                    if p.get("source_key") == key), None)
                except psycopg.Error:
                    LOG.exception("Admin product database query failed")
            if product:
                send_detail(api, chat["id"], product, admin=True)
                return
            api.call("sendMessage", {"chat_id": chat["id"],
                                     "text": "Produk monitor ini tidak tersedia lagi. Buka stok terbaru.",
                                     "reply_markup": {"inline_keyboard": [[
                                         {"text": "⬅️ Stok", "callback_data": "stock"}]]}})
            return
        if action.startswith("product:"):
            key = action.partition(":")[2]
            if not re.fullmatch(r"tg_[0-9a-f]{24}", key):
                text = "/catalog"
            else:
                try:
                    product = next((p for p in approved_products(database_url, stale_seconds)
                                    if p.get("source_key") == key), None)
                except psycopg.Error:
                    LOG.exception("Product database query failed")
                    product = None
                if product:
                    send_detail(api, chat["id"], product)
                    return
                api.call("sendMessage", {"chat_id": chat["id"],
                                         "text": "Produk ini belum tersedia. Buka katalog terbaru.",
                                         "reply_markup": {"inline_keyboard": [[
                                             {"text": "⬅️ Katalog", "callback_data": "catalog"}]]}})
                return
        if text is None:
            return
    else:
        if not isinstance(message.get("text"), str):
            return
        text = message["text"]
    normalized = text.strip().lower().split(maxsplit=1)
    command = normalized[0].split("@", 1)[0] if normalized else ""
    if command == "/product":
        if len(normalized) != 2 or not normalized[1].isdecimal():
            answer = "Gunakan /product <nomor> dari daftar /catalog."
        else:
            try:
                products = approved_products(database_url, stale_seconds)
                number = int(normalized[1])
                if 1 <= number <= len(products):
                    send_detail(api, chat["id"], products[number - 1])
                    return
                answer = "Nomor produk tidak tersedia. Buka /catalog untuk daftar terbaru."
            except psycopg.Error:
                LOG.exception("Product database query failed")
                answer = "Detail produk sementara tidak tersedia. Coba lagi nanti."
        markup = detail_keyboard(available=False)
    elif command in ("/catalog", "/stock", "/preview") or text.strip().lower() in ("katalog gpt", "stok"):
        try:
            stock_only = command == "/stock" or text.strip().lower() == "stok"
            if command == "/preview" and not is_admin:
                answer = "Perintah ini hanya tersedia untuk admin."
                markup = menu_keyboard()
            elif is_admin and (stock_only or command == "/preview"):
                products = monitored_products(database_url, stale_seconds)
                answer = monitor_text(products, page=page)
                markup = catalog_keyboard(products, admin=True, page=page,
                                          view="preview" if command == "/preview" else "stock")
            else:
                products = approved_products(database_url, stale_seconds)
                if not products and is_admin:
                    monitored = monitored_products(database_url, stale_seconds)
                    answer = ("Katalog pelanggan menunggu review produk.\n" +
                              monitor_text(monitored, heading="Preview katalog GPT untuk admin:", page=page)) if monitored else catalog_text(products)
                    markup = catalog_keyboard(monitored, admin=True, page=page, view="preview")
                else:
                    answer = catalog_text(products, stock_only=stock_only, page=page)
                    markup = catalog_keyboard(products, page=page,
                                              view="stock" if stock_only else "catalog")
        except psycopg.Error:
            LOG.exception("Catalog database query failed")
            answer = "Katalog sementara tidak tersedia. Coba lagi nanti."
            markup = menu_keyboard()
    else:
        answer = response_for(text, database_url, stale_seconds, is_admin=is_admin)
        markup = menu_keyboard()
    payload = {"chat_id": chat["id"], "text": answer, "reply_markup": markup}
    if page_action and isinstance(message.get("message_id"), int):
        try:
            api.call("editMessageText", {**payload, "message_id": message["message_id"]})
        except BotAPIError:
            api.call("sendMessage", payload)
    else:
        api.call("sendMessage", payload)
    LOG.info("Responded to a private Telegram message")


def run() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    api = BotAPI(os.getenv("TELEGRAM_BOT_TOKEN", "").strip())
    database_url = os.environ["DATABASE_URL"]
    stale_seconds = int(os.getenv("SYNC_STALE_SECONDS", "600"))
    admin_user_ids = frozenset(int(value.strip()) for value in
                               os.getenv("ADMIN_TELEGRAM_IDS", "").split(",") if value.strip())
    if any(user_id <= 0 for user_id in admin_user_ids):
        raise ValueError("ADMIN_TELEGRAM_IDS must contain positive numeric IDs")
    identity = api.call("getMe")
    if not identity.get("is_bot"):
        raise RuntimeError("TELEGRAM_BOT_TOKEN does not belong to a bot")
    LOG.info("StockHub customer bot connected as @%s", identity.get("username", "unknown"))
    try:
        api.call("setMyCommands", {"commands": [
            {"command": "start", "description": "Buka menu GPTSellerZ"},
            {"command": "catalog", "description": "Lihat katalog GPT"},
            {"command": "stock", "description": "Cek stok GPT"},
            {"command": "help", "description": "Bantuan penggunaan bot"},
        ]})
    except BotAPIError as exc:
        LOG.warning("Could not update Telegram command menu: %s", exc)
    offset = None
    while True:
        try:
            poll_request = {"timeout": POLL_SECONDS, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                poll_request["offset"] = offset
            updates = api.call(
                "getUpdates",
                poll_request,
                timeout=POLL_SECONDS + 10,
            )
            for update in updates:
                handle_update(api, update, database_url, stale_seconds, admin_user_ids)
                offset = update["update_id"] + 1
        except BotAPIError as exc:
            if exc.status in (401, 403, 409):
                LOG.error("Bot stopped: %s", exc)
                raise SystemExit(1) from None
            LOG.warning("Bot API temporarily unavailable: %s", exc)
            time.sleep(5)


if __name__ == "__main__":
    run()
