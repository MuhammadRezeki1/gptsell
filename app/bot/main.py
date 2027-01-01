"""Telegram Bot API long polling with quantity requests and manual QRIS review."""

import hashlib
import json
import logging
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib import error, request
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from app.pricing import MARKUP_IDR
from app.purchase_expiry import PAYMENT_WINDOW_MINUTES


LOG = logging.getLogger("stockhub.bot")
POLL_SECONDS = 25
PAGE_SIZE = 6
IMAGE_DIR = Path(__file__).resolve().parent / "product_images"
ABEL_STORE = re.compile(r"\bAbel[\s_-]*store\b", re.I)
QUANTITY_PRESETS = (1, 2, 3, 4, 5, 10, 25, 50, 100, 150)
BOT_NAME = "GPT-Z Store"
BOT_DESCRIPTION = (
    "Belanja produk GPT di GPT-Z Store. Pilih produk, tentukan quantity atau beli seluruh stok, "
    "lalu bayar melalui QRIS. Kirim bukti transfer di chat ini; admin memverifikasi pembayaran "
    "dan bot mengirim detail produk ke akun pembeli yang sesuai."
)
BOT_SHORT_DESCRIPTION = "Katalog GPT, stok, QRIS, dan status pesanan untuk pembeli."


class UpdateLimiter:
    """Bound bursts from one Telegram user without retaining message contents."""

    def __init__(self, limit: int = 20, window_seconds: int = 30):
        self.limit = limit
        self.window_seconds = window_seconds
        self._windows: dict[int, tuple[float, int]] = {}

    def allow(self, user_id: int | None, current_time: float | None = None) -> bool:
        if not isinstance(user_id, int) or user_id <= 0:
            return False
        current_time = time.monotonic() if current_time is None else current_time
        start, count = self._windows.get(user_id, (current_time, 0))
        if current_time - start >= self.window_seconds:
            start, count = current_time, 0
        if user_id not in self._windows and len(self._windows) >= 20_000:
            self._windows = {key: value for key, value in self._windows.items()
                             if current_time - value[0] < self.window_seconds}
            if len(self._windows) >= 20_000:
                self._windows.pop(next(iter(self._windows)))
        self._windows[user_id] = (start, count + 1)
        return count < self.limit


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
        self._file_base = "https://api.telegram.org/file/bot" + token + "/"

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

    def download_file(self, file_id: str, max_bytes: int = 5_000_000) -> bytes:
        """Fetch a buyer's proof for the private admin dashboard."""
        file = self.call("getFile", {"file_id": file_id})
        path = file.get("file_path", "")
        if (not path or path.startswith("/") or ".." in path.split("/")
                or (file.get("file_size") or 0) > max_bytes):
            raise BotAPIError("getFile")
        try:
            with request.urlopen(self._file_base + path, timeout=20) as response:
                data = response.read(max_bytes + 1)
        except error.HTTPError as exc:
            raise BotAPIError("downloadFile", exc.code) from None
        except (error.URLError, TimeoutError, OSError):
            raise BotAPIError("downloadFile") from None
        if not data or len(data) > max_bytes:
            raise BotAPIError("downloadFile")
        return data

    def send_photo(self, chat_id: int, path: Path, caption: str, reply_markup: dict):
        """Upload a bundled product card through Telegram's multipart sendPhoto API."""
        return self.send_photo_bytes(chat_id, path.read_bytes(), "image/png", caption, reply_markup)

    def send_photo_bytes(self, chat_id: int, image_data: bytes, media_type: str,
                         caption: str, reply_markup: dict):
        """Upload a QRIS image or product card without placing it on disk."""
        boundary = "stockhub" + secrets.token_hex(12)
        fields = {
            "chat_id": str(chat_id),
            "caption": caption,
            "reply_markup": json.dumps(reply_markup, ensure_ascii=False),
        }
        parts = []
        for name, value in fields.items():
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8"))
        extension = "png" if media_type == "image/png" else "jpg"
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"image.{extension}\"\r\nContent-Type: {media_type}\r\n\r\n".encode("ascii"))
        parts.append(image_data)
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
    """Show fresh approved GPT products, including verified sold-out stock."""
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute(
            """SELECT cp.id AS catalog_id, cp.display_name, cp.display_price_idr, sp.source_key,
                      sp.source_name,sp.description,
                      sp.last_stock, sp.availability, sp.last_verified_at
               FROM catalog_products cp
               JOIN source_products sp ON sp.id = cp.source_product_id
               JOIN suppliers s ON s.id = sp.supplier_id
               WHERE cp.approval_status = 'APPROVED' AND cp.enabled
                 AND s.enabled AND s.permission_confirmed
                 AND sp.category = 'GPT'
                 AND ((sp.availability = 'AVAILABLE' AND sp.last_stock > 0
                       AND cp.display_price_idr = sp.last_cost_idr + %s)
                      OR (sp.availability = 'SOLD_OUT' AND sp.last_stock = 0))
                 AND sp.last_verified_at >= now() - (%s * interval '1 second')
                 AND (SELECT ss.availability FROM stock_snapshots ss
                      WHERE ss.source_product_id = sp.id
                      ORDER BY ss.observed_at DESC, ss.id DESC LIMIT 1) IN ('AVAILABLE','SOLD_OUT')
               ORDER BY cp.display_name, sp.id""",
            (MARKUP_IDR, stale_seconds),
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
                      ORDER BY ss.observed_at DESC, ss.id DESC LIMIT 1) IN ('AVAILABLE','SOLD_OUT')
               ORDER BY sp.source_name, sp.id""",
            (stale_seconds,),
        ).fetchall()


def page_items(products: list[dict], page: int) -> tuple[list[dict], int, int]:
    total_pages = max(1, (len(products) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(page, 1), total_pages)
    return products[(page - 1) * PAGE_SIZE:page * PAGE_SIZE], page, total_pages


def stock_label(product: dict) -> str:
    return "Habis" if (product.get("availability") == "SOLD_OUT"
                       or product.get("last_stock") == 0) else "Ready"


def purchasable(product: dict) -> bool:
    return (stock_label(product) == "Ready" and (product.get("last_stock") or 0) > 0
            and product.get("display_price_idr") is not None)


def product_category(product: dict) -> str:
    """Classify the supplier's API-key variants independently of display-name edits."""
    name = (product.get("source_name") or product.get("display_name") or "").strip()
    return "api" if re.match(r"^(?:API(?:\s+Key)?|(?:ChatGPT|GPT)\s+API)\b", name, re.I) else "account"


def category_products(products: list[dict], category: str) -> list[dict]:
    return [product for product in products if product_category(product) == category]


class StockUnavailableError(ValueError):
    """The stock or price changed before an order could reserve units."""


def record_purchase_request(database_url: str, user_id: int, message_id: int,
                            product: dict, quantity: int) -> dict:
    """Atomically reserve units and store one price snapshot per buyer event."""
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        existing = conn.execute(
            """SELECT id,product_name,quantity,unit_price_idr,total_idr,status,created_at
               FROM purchase_requests WHERE telegram_user_id=%s AND telegram_message_id=%s""",
            (user_id, message_id),
        ).fetchone()
        if existing:
            if (existing["status"] in ("QUOTED", "WAITING_PAYMENT", "REJECTED") and
                    existing["created_at"] <= datetime.now(timezone.utc) - timedelta(minutes=PAYMENT_WINDOW_MINUTES)):
                raise StockUnavailableError("Batas pembayaran 30 menit telah lewat. Pilih produk lagi dari /catalog.")
            return {**existing, "created": False}
        source = conn.execute(
            """SELECT sp.id,sp.last_stock,sp.availability,sp.last_verified_at,
                      cp.display_price_idr,cp.enabled,cp.approval_status,
                      s.enabled AS supplier_enabled,s.permission_confirmed
               FROM catalog_products cp
               JOIN source_products sp ON sp.id=cp.source_product_id
               JOIN suppliers s ON s.id=sp.supplier_id
               WHERE cp.id=%s FOR UPDATE OF sp""",
            (product["catalog_id"],),
        ).fetchone()
        if (not source or not source["enabled"] or source["approval_status"] != "APPROVED"
                or not source["supplier_enabled"] or not source["permission_confirmed"]
                or source["availability"] != "AVAILABLE" or source["last_stock"] is None
                or quantity < 1 or source["last_stock"] < quantity
                or source["display_price_idr"] != product["display_price_idr"]
                or source["last_verified_at"] is None
                or (datetime.now(timezone.utc) - source["last_verified_at"]).total_seconds()
                   > int(os.getenv("SYNC_STALE_SECONDS", "600"))):
            raise StockUnavailableError("Stok atau harga berubah. Buka /catalog untuk data terbaru.")
        created = conn.execute(
            """INSERT INTO purchase_requests
                 (telegram_user_id,telegram_message_id,catalog_product_id,product_name,
                  product_description,quantity,unit_price_idr,total_idr,stock_debited)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,true)
               ON CONFLICT (telegram_user_id,telegram_message_id) DO NOTHING
               RETURNING id,product_name,quantity,unit_price_idr,total_idr,status,created_at""",
            (user_id, message_id, product["catalog_id"],
             visible_product_name(product["display_name"]),
             clean_product_description(product.get("description")), quantity,
             product["display_price_idr"], quantity * product["display_price_idr"]),
        ).fetchone()
        if created:
            conn.execute(
                """UPDATE source_products SET last_stock=last_stock-%s,
                      availability=CASE WHEN last_stock=%s THEN 'SOLD_OUT' ELSE 'AVAILABLE' END
                   WHERE id=%s""",
                (quantity, quantity, source["id"]),
            )
            return {**created, "created": True}
        existing = conn.execute(
            """SELECT id,product_name,quantity,unit_price_idr,total_idr,status,created_at
               FROM purchase_requests WHERE telegram_user_id=%s AND telegram_message_id=%s""",
            (user_id, message_id),
        ).fetchone()
        return {**existing, "created": False}


def get_qris_asset(database_url: str):
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute("SELECT media_type,image_data FROM qris_asset WHERE singleton=true").fetchone()


def get_purchase_request(database_url: str, request_id: UUID, user_id: int):
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute(
            """SELECT id,catalog_product_id,product_name,quantity,unit_price_idr,total_idr,
                      status,created_at,proof_message_id,proof_media_type,fulfilled_at FROM purchase_requests
               WHERE id=%s AND telegram_user_id=%s
                 AND (status NOT IN ('QUOTED','WAITING_PAYMENT','REJECTED')
                      OR created_at > now() - (%s * interval '1 minute'))""",
            (request_id, user_id, PAYMENT_WINDOW_MINUTES),
        ).fetchone()


def set_request_status(database_url: str, request_id: UUID, user_id: int,
                       from_status: str, to_status: str) -> bool:
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute(
            """UPDATE purchase_requests SET status=%s
               WHERE id=%s AND telegram_user_id=%s AND status=%s
                 AND created_at > now() - (%s * interval '1 minute') RETURNING id""",
            (to_status, request_id, user_id, from_status, PAYMENT_WINDOW_MINUTES),
        ).fetchone() is not None


def save_payment_proof(database_url: str, request_id: UUID, user_id: int,
                       message_id: int, media_type: str, image_data: bytes) -> dict | None:
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute(
            """UPDATE purchase_requests
               SET status='PAYMENT_REVIEW',proof_message_id=%s,proof_received_at=now(),
                   proof_media_type=%s,proof_data=%s,rejected_at=NULL,
                   rejection_reason=NULL
               WHERE id=%s AND telegram_user_id=%s
                 AND status IN ('WAITING_PAYMENT','PAYMENT_REVIEW','REJECTED')
                 AND (status='PAYMENT_REVIEW'
                      OR created_at > now() - (%s * interval '1 minute'))
               RETURNING id,product_name,quantity,unit_price_idr,total_idr""",
            (message_id, media_type, image_data, request_id, user_id,
             PAYMENT_WINDOW_MINUTES),
        ).fetchone()


def approve_payment_proof(database_url: str, request_id: UUID,
                          proof_message_id: int, admin_id: int) -> dict | None:
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute(
            """UPDATE purchase_requests SET status='PAID',paid_at=now(),
                      payment_reference=%s,approved_by_admin_id=%s
               WHERE id=%s AND status='PAYMENT_REVIEW'
                 AND proof_message_id=%s AND proof_received_at IS NOT NULL
               RETURNING id,telegram_user_id,product_name,quantity,total_idr""",
            ("TG-ACC-" + str(request_id), admin_id, request_id, proof_message_id),
        ).fetchone()


def get_fulfillment_request(database_url: str, request_id: UUID) -> dict | None:
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute(
            """SELECT id,telegram_user_id,product_name,quantity,status,
                      approved_by_admin_id,fulfilled_at
               FROM purchase_requests WHERE id=%s""", (request_id,),
        ).fetchone()


def mark_request_fulfilled(database_url: str, request_id: UUID, admin_id: int,
                           message_id: int) -> bool:
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        return conn.execute(
            """UPDATE purchase_requests SET fulfillment_message_id=%s,fulfilled_at=now()
               WHERE id=%s AND approved_by_admin_id=%s AND status='PAID'
                 AND fulfilled_at IS NULL RETURNING id""",
            (message_id, request_id, admin_id),
        ).fetchone() is not None


def buyer_request_text(database_url: str, user_id: int) -> str:
    with psycopg.connect(database_url, row_factory=dict_row) as conn:
        items = conn.execute(
            """SELECT id,product_name,quantity,total_idr,status,fulfilled_at FROM purchase_requests
               WHERE telegram_user_id=%s
                 AND (status NOT IN ('QUOTED','WAITING_PAYMENT','REJECTED')
                      OR created_at > now() - (%s * interval '1 minute'))
               ORDER BY created_at DESC,id DESC LIMIT 10""",
            (user_id, PAYMENT_WINDOW_MINUTES),
        ).fetchall()
    if not items:
        return "Belum ada permintaan pembelian. Buka /catalog untuk memilih produk."
    status_labels = {"QUOTED": "Menunggu pembayaran", "WAITING_PAYMENT": "Menunggu bukti transfer",
                     "PAYMENT_REVIEW": "Menunggu proses admin", "PAID": "Lunas, menunggu detail",
                     "REJECTED": "Bukti ditolak, kirim ulang",
                     "CANCELLED": "Dibatalkan"}
    return "Riwayat permintaan terbaru:\n\n" + "\n".join(
        f"#{str(item['id'])[:8]} · {item['product_name']} · {item['quantity']} unit · "
        f"{rupiah(item['total_idr'])} · "
        f"{'Detail terkirim' if item['status'] == 'PAID' and item['fulfilled_at'] else status_labels[item['status']]}"
        for item in items)


def send_qris(api: BotAPI, chat_id: int, purchase: dict, qris: dict) -> None:
    request_id = purchase["id"]
    expires_at = (purchase["created_at"] + timedelta(minutes=PAYMENT_WINDOW_MINUTES)).astimezone(
        timezone(timedelta(hours=7)))
    caption = (f"QRIS untuk permintaan #{str(request_id)[:8]}\n"
               f"Produk: {purchase['product_name']}\n"
               f"Quantity: {purchase['quantity']}\n"
               f"Harga/unit: {rupiah(purchase['unit_price_idr'])}\n"
               f"Total bayar: {rupiah(purchase['total_idr'])}\n"
               f"Batas pembayaran: {expires_at:%d-%m-%Y %H.%M} WIB (30 menit).\n\n"
               "Bayar sesuai total, lalu ketuk Saya sudah bayar dan kirim screenshot bukti transfer. "
               "Admin akan mencocokkan dana masuk sebelum mengirim detail produk.")
    api.send_photo_bytes(chat_id, bytes(qris["image_data"]), qris["media_type"], caption,
                         {"inline_keyboard": [[{"text": "✅ Saya sudah bayar",
                                               "callback_data": f"paid:{request_id}"}],
                                             [{"text": "📋 Pesanan saya", "callback_data": "orders"}]]})


def send_fulfillment_prompt(api: BotAPI, admin_id: int, purchase: dict) -> None:
    api.call("sendMessage", {"chat_id": admin_id,
                             "text": (f"Pembayaran #{str(purchase['id'])[:8]} sudah Anda ACC.\n"
                                      f"Produk: {purchase['product_name']}\n"
                                      f"Quantity: {purchase['quantity']} unit\n\n"
                                      "Balas pesan ini dengan deskripsi atau kredensial untuk SELURUH unit. "
                                      "Bot akan meneruskan balasan persis ke pembeli.\n"
                                      f"Kode pengiriman: {purchase['id']}"),
                             "reply_markup": {"force_reply": True,
                                              "input_field_placeholder": "Detail semua unit"}})


def callback_request_key(update: dict, callback: dict) -> int:
    """Keep callback orders distinct from positive Telegram message IDs and retry safe."""
    update_id = update.get("update_id")
    if isinstance(update_id, int) and 0 <= update_id < (1 << 63) - 1:
        return -(update_id + 1)
    digest = hashlib.sha256(str(callback["id"]).encode("utf-8")).digest()
    return -((int.from_bytes(digest[:8], "big") & ((1 << 63) - 1)) or 1)


def checkout_quantity(api: BotAPI, database_url: str, buyer_id: int, request_key: int,
                      product: dict, quantity: int, admin_user_ids: frozenset[int]) -> str | None:
    """Open one QRIS request using a fresh approved product snapshot."""
    if not purchasable(product):
        return "Stok produk sedang habis. Buka /catalog untuk status terbaru."
    if quantity < 1 or quantity > product["last_stock"]:
        return f"Stok terverifikasi hanya {product['last_stock']} unit. Pilih quantity yang sesuai."
    if quantity * product["display_price_idr"] > (1 << 63) - 1:
        return "Total pembelian terlalu besar. Hubungi admin."
    try:
        qris = get_qris_asset(database_url)
        if not qris:
            return "QRIS belum diunggah admin. Permintaan belum dibuat. Coba lagi setelah tersedia."
        purchase = record_purchase_request(database_url, buyer_id, request_key, product, quantity)
        request_id = purchase["id"]
        status = purchase["status"]
        if status == "QUOTED":
            if not set_request_status(database_url, request_id, buyer_id,
                                      "QUOTED", "WAITING_PAYMENT"):
                return "Status permintaan berubah. Buka /orders untuk status terbaru."
            status = "WAITING_PAYMENT"
        if status != "WAITING_PAYMENT":
            return "Permintaan sudah diproses. Buka /orders untuk status terbaru."
        send_qris(api, buyer_id, purchase, qris)
        return None
    except psycopg.Error:
        LOG.exception("Quantity request database query failed")
        return "Permintaan belum tersimpan. Coba lagi nanti."
    except StockUnavailableError as exc:
        return str(exc)


def catalog_text(products: list[dict], stock_only: bool = False, *, page: int = 1,
                 category: str | None = None) -> str:
    if not products:
        if category == "api":
            return "Belum ada produk API GPT yang tersedia saat ini."
        if category == "account":
            return "Belum ada akun GPT yang tersedia saat ini."
        return ("Belum ada stok GPT yang Ready saat ini." if stock_only
                else "Belum ada produk GPT dengan stok terverifikasi untuk ditampilkan.")
    heading = ("🔑 Katalog API GPT" if category == "api" else
               "👤 Katalog Akun GPT" if category == "account" else
               "📦 Stok GPT tersedia" if stock_only else "📋 Katalog GPT")
    items, page, total_pages = page_items(products, page)
    names = [f"{index}. {visible_product_name(product['display_name'])} · {stock_label(product)}" for index, product in
             enumerate(items, (page - 1) * PAGE_SIZE + 1)]
    return (heading + "\n\n" + "\n".join(names) +
            f"\n\nHalaman {page}/{total_pages} · {len(products)} produk." +
            "\n\nKetuk tombol nomor produk untuk melihat stok, harga, dan deskripsi.")


def clean_product_description(description: str | None) -> str:
    """Hide supplier store promotions and links from Telegram product details."""
    return "\n".join(
        line for line in (description or "").splitlines()
        if not ABEL_STORE.search(line)
        and not re.search(r"\b(?:tap|click).{0,60}\bredeem\b|\bin this bot\b", line, re.I)
    ).strip()


def product_text(products: list[dict], number: int) -> str:
    if number < 1 or number > len(products):
        return "Nomor produk tidak tersedia. Buka /catalog untuk daftar terbaru."
    product = products[number - 1]
    description = clean_product_description(product.get("description")) or "Deskripsi supplier belum tersedia."
    if not purchasable(product):
        price = (rupiah(product["display_price_idr"]) + " per unit"
                 if product.get("display_price_idr") is not None else "Belum tersedia")
        return (f"🛒 {visible_product_name(product['display_name'])}\n"
                "📍 Status: Habis\n"
                "📦 Stok: 0 unit\n"
                f"💰 Harga: {price}\n\n"
                f"📄 Deskripsi supplier:\n{description}\n\n"
                "Stok sedang habis. Periksa lagi setelah restock.")
    all_stock_total = product["last_stock"] * product["display_price_idr"]
    return (f"🛒 {visible_product_name(product['display_name'])}\n"
            "📍 Status: Ready\n"
            f"📦 Stok: {product['last_stock']} unit\n"
            f"💰 Harga: {rupiah(product['display_price_idr'])} per unit\n"
            f"🛍️ Semua stok: {product['last_stock']} × {rupiah(product['display_price_idr'])} = "
            f"{rupiah(all_stock_total)}\n\n"
            f"📄 Deskripsi supplier:\n{description}\n\n"
            "Pilih quantity cepat, masukkan custom quantity, atau beli semua stok untuk membuka QRIS.")


def admin_product_text(product: dict) -> str:
    cleaned_description = clean_product_description(product.get("description"))
    description = cleaned_description or (
        "Supplier tidak menyediakan deskripsi saat Sold Out."
        if product.get("availability") == "SOLD_OUT" else "Deskripsi supplier belum tersedia.")
    stock = str(product["last_stock"]) + " unit" if product["availability"] == "AVAILABLE" else "Sold Out"
    price = product.get("display_price_idr")
    price_label = rupiah(price) + " per unit" if price is not None else "Belum tersedia"
    description_heading = "Deskripsi terakhir saat tersedia" if (
        product["availability"] == "SOLD_OUT" and cleaned_description) else "Deskripsi supplier"
    return (f"🔎 Preview admin: {visible_product_name(product['source_name'])}\n"
            f"📦 Stok: {stock}\n"
            f"💰 Harga: {price_label}\n\n"
            f"📄 {description_heading}:\n{description}")


def menu_keyboard() -> dict:
    return {"inline_keyboard": [
        [{"text": "🔑 Beli API", "callback_data": "catalog_api"}],
        [{"text": "👤 Beli Akun GPT", "callback_data": "catalog_account"}],
        [{"text": "📋 Pesanan saya", "callback_data": "orders"}],
        [{"text": "ℹ️ Bantuan", "callback_data": "help"}],
    ]}


def category_keyboard() -> dict:
    return {"inline_keyboard": [
        [{"text": "🔑 Beli API", "callback_data": "catalog_api"}],
        [{"text": "👤 Beli Akun GPT", "callback_data": "catalog_account"}],
        [{"text": "🏠 Menu utama", "callback_data": "menu"}],
    ]}


def visible_product_name(name: str) -> str:
    """Keep the supplier's variant wording without a misleading green stock cue."""
    name = re.sub(r"\s*✅", "", name).strip()
    if re.fullmatch(r"Abel[\s_-]*store(?:\s+GPT)?", name, re.I):
        return "GPT-Z store"
    return ABEL_STORE.sub("GPT-Z store", name)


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
        status = " · " + stock_label(product)
        short = short_product_label(label)
        limit = 28 - len(f"{index}. ") - len(status)
        if len(short) > limit:
            short = short[:max(1, limit - 1)].rstrip() + "…"
        rows.append([{"text": f"{index}. {short}{status}",
                      "callback_data": ("admin_product:" if admin else "product:") + key}])
    if view in ("api", "account") and not admin:
        rows.append([{"text": "⬅️ Kategori", "callback_data": "catalog"},
                     {"text": "🏠 Menu", "callback_data": "menu"}])
    else:
        rows.append([{"text": "🏠 Menu utama", "callback_data": "menu"}])
    if total_pages > 1:
        view = view or ("preview" if admin else "catalog")
        navigation = []
        if page > 1:
            navigation.append({"text": "⬅️ Sebelumnya", "callback_data": f"{view}_page:{page - 1}"})
        navigation.append({"text": f"{page}/{total_pages}", "callback_data": "page_noop"})
        if page < total_pages:
            navigation.append({"text": "Berikutnya ➡️", "callback_data": f"{view}_page:{page + 1}"})
        rows.insert(-1, navigation)
    return {"inline_keyboard": rows}


def detail_keyboard(*, admin: bool = False, available: bool = True,
                    source_key: str = "", stock: int = 0,
                    category: str = "account") -> dict:
    rows = []
    if available and not admin and re.fullmatch(r"tg_[0-9a-f]{24}", source_key):
        presets = [quantity for quantity in QUANTITY_PRESETS if quantity <= stock]
        for index in range(0, len(presets), 5):
            rows.append([{"text": str(quantity),
                          "callback_data": f"buy:{source_key}:{quantity}"}
                         for quantity in presets[index:index + 5]])
        rows.append([{"text": "🔢 Custom quantity", "callback_data": "quantity:" + source_key}])
        if stock > 0:
            rows.append([{"text": f"🛒 Buy all stock ({stock})",
                          "callback_data": f"allstock:{source_key}:{stock}"}])
    rows.append([{"text": "❌ Batalkan", "callback_data": "cancel"}])
    rows.append([
        {"text": "⬅️ Kembali", "callback_data": "preview" if admin else "catalog_" + category},
        {"text": "🏠 Menu", "callback_data": "menu"},
    ])
    return {"inline_keyboard": rows}


def send_detail(api: BotAPI, chat_id: int, product: dict, *, admin: bool = False) -> None:
    detail = admin_product_text(product) if admin else product_text([product], 1)
    key = product.get("source_key", "")
    markup = detail_keyboard(admin=admin, available=purchasable(product),
                             source_key=key, stock=product.get("last_stock") or 0,
                             category=product_category(product))
    path = (IMAGE_DIR / (key + ".png") if purchasable(product)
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


def monitor_text(products: list[dict], *, heading: str = "Preview stok GPT:",
                 page: int = 1) -> str:
    if not products:
        return "Belum ada stok supplier yang segar. Periksa Sync history di dashboard."
    items, page, total_pages = page_items(products, page)
    names = [f"{index}. {visible_product_name(product['source_name'])}" for index, product in
             enumerate(items, (page - 1) * PAGE_SIZE + 1)]
    return (heading + "\n\n" + "\n".join(names) +
            f"\n\nHalaman {page}/{total_pages} · {len(products)} produk." +
            "\n\nKetuk tombol nomor produk untuk melihat stok, harga, dan deskripsi.")


def response_for(text: str, database_url: str, stale_seconds: int, *, is_admin: bool = False) -> str:
    normalized = text.strip().lower()
    command = normalized.split(maxsplit=1)[0].split("@", 1)[0] if normalized else ""
    if command in ("/start", "start"):
        return (
            "Selamat datang di GPT-Z Store.\n"
            "Pilih Beli API atau Beli Akun GPT, lalu ketuk produk untuk melihat stok, harga, dan detail.\n"
            "Pilih quantity cepat, custom quantity, atau buy all stock untuk melihat total dan QRIS."
        )
    if command == "/help" or normalized == "bantuan":
        return ("Perintah: /start, /catalog, /api, /akun, /orders, /help. Pilih kategori dan produk, tentukan quantity, lalu bayar dengan QRIS."
                + (" Admin dapat memakai /preview untuk melihat hasil collect." if is_admin else ""))
    if command == "/orders" or normalized == "pesanan saya":
        return "Gunakan /orders di chat privat untuk melihat status pembelian Anda."
    if command == "/preview":
        if not is_admin:
            return "Perintah ini hanya tersedia untuk admin."
        try:
            return monitor_text(monitored_products(database_url, stale_seconds))
        except psycopg.Error:
            LOG.exception("Monitor database query failed")
            return "Stok monitor sementara tidak tersedia. Coba lagi nanti."
    if command == "/product":
        return "Pilih produk melalui tombol di /api atau /akun agar kategorinya sesuai."
    if command in ("/catalog", "/stock") or normalized in ("katalog gpt", "stok"):
        return "Pilih kategori produk: API GPT atau akun GPT. Stok terlihat pada setiap produk."
    if command in ("/api", "/akun") or normalized in ("beli api", "beli akun gpt"):
        try:
            products = approved_products(database_url, stale_seconds)
        except psycopg.Error:
            LOG.exception("Catalog database query failed")
            return "Katalog sementara tidak tersedia. Coba lagi nanti."
        category = "api" if command == "/api" or normalized == "beli api" else "account"
        return catalog_text(category_products(products, category), category=category)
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
    if not callback:
        reply = message.get("reply_to_message") or {}
        prompt = reply.get("text", "") if (reply.get("from") or {}).get("is_bot") else ""
        proof_prompt = re.search(r"Kode pembayaran: ([0-9a-fA-F-]{36})\Z", prompt)
        if proof_prompt:
            try:
                request_id = UUID(proof_prompt.group(1))
            except ValueError:
                return
            document = message.get("document") or {}
            photos = message.get("photo") or []
            media_type = (document.get("mime_type") if document else "image/jpeg")
            file_id = photos[-1]["file_id"] if photos else document.get("file_id")
            if not file_id or media_type not in ("image/png", "image/jpeg", "application/pdf"):
                answer = "Balas permintaan bukti tadi dengan foto atau dokumen JPG, PNG, atau PDF."
            else:
                try:
                    image_data = api.download_file(file_id)
                    valid = ((media_type == "image/png" and image_data.startswith(b"\x89PNG\r\n\x1a\n"))
                             or (media_type == "image/jpeg" and image_data.startswith(b"\xff\xd8\xff"))
                             or (media_type == "application/pdf" and image_data.startswith(b"%PDF-")))
                    if not valid:
                        raise BotAPIError("downloadFile")
                    purchase = save_payment_proof(database_url, request_id, sender_id,
                                                  message["message_id"], media_type, image_data)
                    if not purchase:
                        answer = ("Pesanan tidak menerima bukti lagi; mungkin sudah kedaluwarsa "
                                  "setelah 30 menit. Pilih produk lagi dari /catalog.")
                    else:
                        answer = (f"Bukti untuk #{str(request_id)[:8]} masuk ke dashboard admin. "
                                  "Status: menunggu proses verifikasi dan detail produk.")
                except BotAPIError:
                    answer = "Bukti belum berhasil diunggah. Balas permintaan bukti tadi lagi."
                except psycopg.Error:
                    LOG.exception("Could not record payment proof")
                    answer = "Bukti belum tersimpan. Coba lagi nanti."
            api.call("sendMessage", {"chat_id": chat["id"], "text": answer,
                                     "reply_markup": menu_keyboard()})
            return
        fulfillment_prompt = re.search(r"Kode pengiriman: ([0-9a-fA-F-]{36})\Z", prompt)
        if fulfillment_prompt:
            if is_admin:
                api.call("sendMessage", {"chat_id": chat["id"],
                                         "text": "Isi detail produk dan kirim melalui dashboard admin."})
            return
    if not callback and isinstance(message.get("text"), str):
        reply = message.get("reply_to_message") or {}
        prompt = reply.get("text", "") if (reply.get("from") or {}).get("is_bot") else ""
        quantity_prompt = re.search(r"Kode produk: (tg_[0-9a-f]{24})\Z", prompt)
        if quantity_prompt:
            key = quantity_prompt.group(1)
            raw_quantity = message["text"].strip()
            markup = menu_keyboard()
            try:
                product = next((p for p in approved_products(database_url, stale_seconds)
                                if p.get("source_key") == key), None)
                if not product:
                    answer = "Produk ini sudah tidak tersedia. Buka /catalog untuk stok terbaru."
                elif not re.fullmatch(r"[1-9][0-9]{0,9}", raw_quantity):
                    answer = "Quantity harus angka bulat positif. Balas pesan quantity tadi lagi."
                else:
                    answer = checkout_quantity(api, database_url, sender_id,
                                               message["message_id"], product,
                                               int(raw_quantity), admin_user_ids)
                    if answer is None:
                        return
            except psycopg.Error:
                LOG.exception("Quantity product database query failed")
                answer = "Produk sementara tidak tersedia. Coba lagi nanti."
            api.call("sendMessage", {"chat_id": chat["id"], "text": answer,
                                     "reply_markup": markup})
            return
    if callback:
        if not isinstance(callback.get("data"), str):
            return
        action = callback["data"]
        if action == "qris_soon":
            api.call("answerCallbackQuery", {"callback_query_id": callback["id"],
                                             "text": "Pilih produk dan masukkan quantity sebelum membuka QRIS.",
                                             "show_alert": True})
            return
        api.call("answerCallbackQuery", {"callback_query_id": callback["id"]})
        if action == "page_noop":
            return
        page_match = re.fullmatch(r"(api|account|catalog|stock|preview)_page:([1-9][0-9]{0,2})", action)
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
                                         {"text": "⬅️ Kembali", "callback_data": "preview" if is_admin else "catalog"},
                                         {"text": "🏠 Menu", "callback_data": "menu"}]]}})
            return
        quick = re.fullmatch(r"buy:(tg_[0-9a-f]{24}):([1-9][0-9]{0,9})", action)
        all_stock = re.fullmatch(r"allstock:(tg_[0-9a-f]{24}):([1-9][0-9]{0,9})", action)
        if quick or all_stock:
            key, selected_quantity = (quick or all_stock).groups()
            try:
                product = next((p for p in approved_products(database_url, stale_seconds)
                                if p.get("source_key") == key), None)
                if not product:
                    answer = "Produk ini sudah tidak tersedia. Buka /catalog untuk stok terbaru."
                elif all_stock and product["last_stock"] != int(selected_quantity):
                    answer = (f"Stok berubah menjadi {product['last_stock']} unit. "
                              "Buka detail produk lagi sebelum memilih Buy all stock.")
                else:
                    quantity = product["last_stock"] if all_stock else int(selected_quantity)
                    answer = checkout_quantity(api, database_url, sender_id,
                                               callback_request_key(update, callback),
                                               product, quantity, admin_user_ids)
                    if answer is None:
                        return
            except psycopg.Error:
                LOG.exception("Quick purchase product database query failed")
                answer = "Produk sementara tidak tersedia. Coba lagi nanti."
            api.call("sendMessage", {"chat_id": chat["id"], "text": answer,
                                     "reply_markup": menu_keyboard()})
            return
        if action.startswith("quantity:"):
            key = action.partition(":")[2]
            product = None
            if re.fullmatch(r"tg_[0-9a-f]{24}", key):
                try:
                    product = next((p for p in approved_products(database_url, stale_seconds)
                                    if p.get("source_key") == key), None)
                except psycopg.Error:
                    LOG.exception("Quantity product database query failed")
            if product and purchasable(product):
                api.call("sendMessage", {"chat_id": chat["id"],
                                         "text": (f"Berapa quantity {visible_product_name(product['display_name'])}? "
                                                  f"Masukkan angka 1–{product['last_stock']}.\n"
                                                  f"Kode produk: {key}"),
                                         "reply_markup": {"force_reply": True,
                                                          "input_field_placeholder": "Quantity (angka)"}})
            else:
                api.call("sendMessage", {"chat_id": chat["id"],
                                         "text": "Produk ini sudah tidak tersedia. Buka /catalog untuk stok terbaru.",
                                         "reply_markup": menu_keyboard()})
            return
        approval = re.fullmatch(r"approve:([0-9a-fA-F-]{36}):([1-9][0-9]*)", action)
        if approval:
            if not is_admin:
                return
            api.call("sendMessage", {"chat_id": chat["id"],
                                     "text": "ACC pembayaran dilakukan melalui dashboard admin."})
            return
        if action.startswith("pay:") or action.startswith("paid:"):
            verb, _, raw_id = action.partition(":")
            try:
                request_id = UUID(raw_id)
            except ValueError:
                return
            try:
                purchase = get_purchase_request(database_url, request_id, sender_id)
                if not purchase:
                    answer = ("Pesanan tidak ditemukan atau sudah kedaluwarsa setelah 30 menit. "
                              "Pilih produk lagi dari /catalog.")
                elif verb == "pay":
                    qris = get_qris_asset(database_url)
                    if not qris:
                        answer = "QRIS belum tersedia. Coba lagi setelah admin mengunggahnya."
                    elif purchase["status"] not in ("QUOTED", "WAITING_PAYMENT", "PAYMENT_REVIEW", "REJECTED"):
                        answer = "Permintaan ini tidak dapat dibayar lagi. Buka /orders untuk status terbaru."
                    else:
                        if purchase["status"] == "QUOTED":
                            current = next((p for p in approved_products(database_url, stale_seconds)
                                            if p.get("catalog_id") == purchase["catalog_product_id"]), None)
                            if (not current or current["last_stock"] < purchase["quantity"]
                                    or current["display_price_idr"] != purchase["unit_price_idr"]):
                                api.call("sendMessage", {"chat_id": chat["id"],
                                                         "text": "Stok atau harga berubah. Pilih produk dan quantity lagi dari /catalog."})
                                return
                            if not set_request_status(database_url, request_id, sender_id,
                                                      "QUOTED", "WAITING_PAYMENT"):
                                api.call("sendMessage", {"chat_id": chat["id"],
                                                         "text": "Status berubah. Buka /orders untuk melihatnya."})
                                return
                        send_qris(api, chat["id"], purchase, qris)
                        return
                elif purchase["status"] in ("WAITING_PAYMENT", "REJECTED"):
                    answer = (f"Balas pesan ini dengan foto atau dokumen bukti transfer untuk "
                              f"permintaan #{str(request_id)[:8]}.\n"
                              f"Total yang harus dibayar: {rupiah(purchase['total_idr'])}\n"
                              f"Kode pembayaran: {request_id}")
                    api.call("sendMessage", {"chat_id": chat["id"], "text": answer,
                                             "reply_markup": {"force_reply": True,
                                                              "input_field_placeholder": "Foto bukti transfer"}})
                    return
                elif purchase["status"] == "PAYMENT_REVIEW":
                    if not purchase.get("proof_media_type"):
                        answer = (f"Kirim ulang foto atau dokumen bukti transfer untuk "
                                  f"permintaan #{str(request_id)[:8]}.\n"
                                  f"Kode pembayaran: {request_id}")
                        api.call("sendMessage", {"chat_id": chat["id"], "text": answer,
                                                 "reply_markup": {"force_reply": True,
                                                                  "input_field_placeholder": "Foto bukti transfer"}})
                        return
                    answer = "Bukti sudah masuk dashboard dan menunggu proses admin. Buka /orders untuk status terbaru."
                else:
                    answer = "Pembayaran ini sudah diproses. Buka /orders untuk status terbaru."
            except psycopg.Error:
                LOG.exception("Payment database query failed")
                answer = "Pembayaran sementara tidak tersedia. Coba lagi nanti."
            api.call("sendMessage", {"chat_id": chat["id"], "text": answer,
                                     "reply_markup": menu_keyboard()})
            return
        text = {"menu": "/start", "catalog": "/catalog", "stock": "/stock",
                "api": "/api", "account": "/akun",
                "catalog_api": "/api", "catalog_account": "/akun",
                "preview": "/preview", "help": "/help", "orders": "/orders"}.get(action)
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
                                         {"text": "⬅️ Preview", "callback_data": "preview"}]]}})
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
        answer = response_for(text, database_url, stale_seconds)
        markup = category_keyboard()
    elif command in ("/catalog", "/stock", "/api", "/akun", "/preview") or text.strip().lower() in ("katalog gpt", "stok", "beli api", "beli akun gpt"):
        try:
            if command == "/preview" and not is_admin:
                answer = "Perintah ini hanya tersedia untuk admin."
                markup = menu_keyboard()
            elif is_admin and command == "/preview":
                products = monitored_products(database_url, stale_seconds)
                answer = monitor_text(products, page=page)
                markup = catalog_keyboard(products, admin=True, page=page, view="preview")
            elif command in ("/catalog", "/stock") or text.strip().lower() in ("katalog gpt", "stok"):
                answer = response_for(text, database_url, stale_seconds)
                markup = category_keyboard()
            else:
                products = approved_products(database_url, stale_seconds)
                category = "api" if command == "/api" or text.strip().lower() == "beli api" else "account"
                products = category_products(products, category)
                answer = catalog_text(products, page=page, category=category)
                markup = catalog_keyboard(products, page=page, view=category)
        except psycopg.Error:
            LOG.exception("Catalog database query failed")
            answer = "Katalog sementara tidak tersedia. Coba lagi nanti."
            markup = menu_keyboard()
    elif command == "/orders":
        try:
            answer = buyer_request_text(database_url, sender_id)
        except psycopg.Error:
            LOG.exception("Order history database query failed")
            answer = "Riwayat pesanan sementara tidak tersedia. Coba lagi nanti."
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
    for method, payload in (
        ("setMyName", {"name": BOT_NAME}),
        ("setMyDescription", {"description": BOT_DESCRIPTION}),
        ("setMyShortDescription", {"short_description": BOT_SHORT_DESCRIPTION}),
    ):
        try:
            api.call(method, payload)
        except BotAPIError as exc:
            LOG.warning("Could not update buyer bot profile: %s", exc)
    try:
        api.call("setMyCommands", {"commands": [
            {"command": "start", "description": "Buka menu GPT-Z Store"},
            {"command": "catalog", "description": "Pilih kategori katalog GPT"},
            {"command": "api", "description": "Beli API GPT"},
            {"command": "akun", "description": "Beli akun GPT"},
            {"command": "orders", "description": "Status pesanan saya"},
            {"command": "help", "description": "Bantuan penggunaan bot"},
        ]})
    except BotAPIError as exc:
        LOG.warning("Could not update Telegram command menu: %s", exc)
    offset = None
    limiter = UpdateLimiter()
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
                callback = update.get("callback_query") or {}
                message = update.get("message") or {}
                sender = callback.get("from") if callback else message.get("from")
                user_id = (sender or {}).get("id")
                if limiter.allow(user_id):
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
