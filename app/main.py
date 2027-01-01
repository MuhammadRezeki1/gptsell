"""StockHub monitor API. Public access is restricted by the Nginx auth gateway."""
import base64
import asyncio
import binascii
import hmac
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID

import psycopg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field

from app.parser import description_from_detail, eligible_name, parse_detail
from app.bot.main import BotAPI, BotAPIError
from app.pricing import selling_price_idr
from app.purchase_expiry import PAYMENT_WINDOW_MINUTES, expire_purchase_requests
from app.telegram_sessions import router as telegram_sessions_router


DATABASE_URL = os.environ["DATABASE_URL"]
STALE_SECONDS = int(os.getenv("SYNC_STALE_SECONDS", "600"))
LOG = logging.getLogger("stockhub.expiry")


async def expire_unpaid_loop():
    while True:
        try:
            await asyncio.to_thread(expire_purchase_requests, DATABASE_URL)
        except psycopg.Error:
            LOG.exception("Could not expire unpaid purchase requests")
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(expire_unpaid_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="StockHub Admin API", docs_url=None, redoc_url=None, lifespan=lifespan)
app.include_router(telegram_sessions_router)


@app.middleware("http")
async def require_csrf_header(request: Request, call_next):
    """Require the private gateway token and reject cross-site writes."""
    if request.url.path.startswith("/v1/admin/"):
        expected = os.getenv("ADMIN_API_TOKEN", "")
        supplied = request.headers.get("x-stockhub-internal-token", "")
        if not expected or not hmac.compare_digest(supplied, expected):
            return JSONResponse(status_code=403, content={"detail": "admin gateway required"})
    if request.method in {"POST", "PATCH", "PUT", "DELETE"}:
        if request.headers.get("x-stockhub-request") != "1":
            return JSONResponse(status_code=403, content={"detail": "request header required"})
    return await call_next(request)


def db():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row)


def now():
    return datetime.now(timezone.utc)


def rows(sql, params=()):
    with db() as conn:
        return conn.execute(sql, params).fetchall()


def one(sql, params=()):
    found = rows(sql, params)
    return found[0] if found else None


def as_json(value):
    if isinstance(value, list):
        return [as_json(v) for v in value]
    if isinstance(value, dict):
        return {k: as_json(v) for k, v in value.items()}
    if isinstance(value, (datetime, UUID)):
        return value.isoformat() if isinstance(value, datetime) else str(value)
    if isinstance(value, Decimal):
        return str(value)
    return value


class SupplierIn(BaseModel):
    telegram_peer_id: int
    display_name: str = Field(min_length=2, max_length=100)
    permission_confirmed: bool = False


class SupplierPatch(BaseModel):
    permission_confirmed: bool
    enabled: bool = False


class ObservationIn(BaseModel):
    source_key: str = Field(pattern=r"^[A-Za-z0-9_-]{2,80}$")
    source_name: str = Field(min_length=2, max_length=200)
    detail_text: str = Field(max_length=4000)
    source_message_id: int | None = None


class ImportIn(BaseModel):
    supplier_id: UUID
    observations: list[ObservationIn] = Field(min_length=1, max_length=20)


class CatalogPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    approval_status: Literal["PENDING", "APPROVED", "BLOCKED"]
    approval_ref: str | None = Field(default=None, max_length=200)
    display_name: str = Field(min_length=2, max_length=200)
    enabled: bool = False


class QrisImageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    media_type: Literal["image/png", "image/jpeg"]
    image_base64: str = Field(max_length=1_500_000)


class PaymentConfirmationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payment_reference: str = Field(min_length=3, max_length=100)


class FulfillmentIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(default="", max_length=1000)
    credentials: str = Field(min_length=1, max_length=3000)


class PaymentRejectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=1, max_length=500)


@app.get("/health/live")
def live():
    return {"status": "ok"}


@app.get("/health/ready")
def ready():
    try:
        one("SELECT id FROM suppliers LIMIT 1")
    except psycopg.Error:
        raise HTTPException(503, "database unavailable")
    return {"status": "ready"}


@app.get("/v1/admin/suppliers")
def suppliers():
    return as_json(rows("SELECT id, telegram_peer_id, display_name, permission_confirmed, enabled, created_at FROM suppliers ORDER BY created_at DESC"))


@app.post("/v1/admin/suppliers", status_code=201)
def create_supplier(item: SupplierIn):
    try:
        with db() as conn:
            result = conn.execute(
                "INSERT INTO suppliers(telegram_peer_id,display_name,permission_confirmed) VALUES (%s,%s,%s) RETURNING id",
                (item.telegram_peer_id, item.display_name.strip(), item.permission_confirmed),
            ).fetchone()
            conn.execute(
                "INSERT INTO audit_log(action,metadata) VALUES ('SUPPLIER_CREATED',%s::jsonb)",
                (json.dumps({"supplier_id": str(result["id"]),
                             "permission_confirmed": item.permission_confirmed}),),
            )
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "peer ID already configured") from None
    return {"id": str(result["id"])}


@app.patch("/v1/admin/suppliers/{supplier_id}")
def update_supplier(supplier_id: UUID, item: SupplierPatch):
    if item.enabled and not item.permission_confirmed:
        raise HTTPException(422, "enabled supplier requires confirmed permission")
    with db() as conn:
        result = conn.execute(
            "UPDATE suppliers SET permission_confirmed=%s,enabled=%s WHERE id=%s RETURNING id",
            (item.permission_confirmed, item.enabled, supplier_id),
        ).fetchone()
        if not result:
            raise HTTPException(404, "supplier not found")
        conn.execute(
            "INSERT INTO audit_log(action,metadata) VALUES ('SUPPLIER_PERMISSION_UPDATED',%s::jsonb)",
            (json.dumps({"supplier_id": str(supplier_id),
                         "permission_confirmed": item.permission_confirmed, "enabled": item.enabled}),),
        )
    return {"id": str(supplier_id), "permission_confirmed": item.permission_confirmed,
            "enabled": item.enabled}


def _import_observations(conn, supplier_id, observations):
    supplier = conn.execute("SELECT * FROM suppliers WHERE id=%s FOR UPDATE", (supplier_id,)).fetchone()
    if not supplier:
        raise HTTPException(404, "supplier not found")
    if not supplier["permission_confirmed"]:
        raise HTTPException(403, "supplier permission not confirmed")
    if len({item.source_key for item in observations}) != len(observations):
        raise HTTPException(422, "duplicate source_key in run")
    run = conn.execute(
        "INSERT INTO sync_runs(supplier_id,status) VALUES (%s,'STARTED') RETURNING id", (supplier_id,)
    ).fetchone()
    parsed_count = 0
    rejected_count = 0
    alert_count = 0
    observed_at = now()
    for item in observations:
        if not eligible_name(item.source_name):
            rejected_count += 1
            continue
        parsed = parse_detail(item.detail_text)
        description = description_from_detail(item.detail_text) if parsed.valid else None
        if not parsed.valid:
            rejected_count += 1
        source = conn.execute(
            """INSERT INTO source_products(supplier_id,source_key,source_name,category)
               VALUES (%s,%s,%s,'GPT') ON CONFLICT(supplier_id,source_key)
               DO UPDATE SET source_name=EXCLUDED.source_name RETURNING id""",
            (supplier_id, item.source_key, item.source_name.strip()),
        ).fetchone()
        product_id = source["id"]
        previous = conn.execute(
            "SELECT availability,last_stock,supplier_stock FROM source_products WHERE id=%s FOR UPDATE", (product_id,)
        ).fetchone()
        snapshot = conn.execute(
            """INSERT INTO stock_snapshots(run_id,source_product_id,quantity,price_idr,price_usd,
               availability,parser_version,source_message_id,observed_at)
               VALUES (%s,%s,%s,%s,%s,%s,'v1',%s,%s) RETURNING id""",
            (run["id"], product_id, parsed.quantity, parsed.price_idr, parsed.price_usd,
             parsed.availability, item.source_message_id, observed_at),
        ).fetchone()
        if parsed.valid and parsed.availability != "UNKNOWN":
            if previous["supplier_stock"] is None or previous["last_stock"] is None:
                available_stock = parsed.quantity
            else:
                supplier_change = parsed.quantity - previous["supplier_stock"]
                available_stock = max(0, min(parsed.quantity, previous["last_stock"] + supplier_change))
            available_status = "AVAILABLE" if available_stock > 0 else "SOLD_OUT"
            conn.execute(
                """UPDATE source_products SET last_stock=%s,supplier_stock=%s,last_cost_idr=%s,last_cost_usd=%s,
                   availability=%s,last_verified_at=%s,last_seen_at=%s,
                   description=CASE WHEN %s::text='AVAILABLE' THEN %s ELSE COALESCE(%s,description) END,
                   description_verified_at=CASE WHEN %s::text IS NOT NULL THEN %s
                     WHEN %s::text='AVAILABLE' THEN NULL ELSE description_verified_at END
                   WHERE id=%s""",
                (available_stock, parsed.quantity, parsed.price_idr, parsed.price_usd, available_status,
                   observed_at, observed_at, parsed.availability, description, description,
                   description, observed_at, parsed.availability, product_id),
            )
        else:
            conn.execute(
                "UPDATE source_products SET availability='UNKNOWN',last_seen_at=%s WHERE id=%s",
                (observed_at, product_id),
            )
        conn.execute(
            "INSERT INTO catalog_products(source_product_id,display_name) VALUES (%s,%s) ON CONFLICT(source_product_id) DO NOTHING",
            (product_id, item.source_name.strip()),
        )
        sale_price = selling_price_idr(parsed.price_idr) if parsed.valid and parsed.availability != "UNKNOWN" else None
        conn.execute(
              "UPDATE catalog_products SET display_price_idr=%s WHERE source_product_id=%s",
              (sale_price, product_id),
        )
        if (parsed.valid and parsed.availability == "AVAILABLE" and available_stock > 0 and previous
                and previous["availability"] == "SOLD_OUT" and previous["last_stock"] == 0):
            conn.execute(
                "INSERT INTO restock_events(product_id,snapshot_id,old_qty,new_qty) VALUES (%s,%s,0,%s)",
                (product_id, snapshot["id"], available_stock),
            )
            alert_count += 1
        parsed_count += 1
    seen_keys = {item.source_key for item in observations if eligible_name(item.source_name)}
    for existing in conn.execute("SELECT id,source_key FROM source_products WHERE supplier_id=%s", (supplier_id,)).fetchall():
        if existing["source_key"] not in seen_keys:
            conn.execute("UPDATE source_products SET availability='UNKNOWN' WHERE id=%s", (existing["id"],))
    conn.execute(
        "UPDATE sync_runs SET status=%s,ended_at=%s,parsed_count=%s,error_code=%s WHERE id=%s",
        ("PARTIAL" if rejected_count else "SUCCESS", now(), parsed_count,
         "INVALID_OR_EXCLUDED" if rejected_count else None, run["id"]),
    )
    return {"run_id": str(run["id"]), "parsed_count": parsed_count,
            "rejected_count": rejected_count, "alert_count": alert_count}


@app.post("/v1/admin/import")
def import_observations(body: ImportIn):
    try:
        with db() as conn:
            return _import_observations(conn, body.supplier_id, body.observations)
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "another run is active")


PRODUCT_SQL = """SELECT sp.id,sp.source_key,sp.source_name,sp.description,
           sp.description_verified_at,sp.last_stock,sp.supplier_stock,sp.last_cost_idr,
           sp.last_cost_usd,sp.availability,sp.last_verified_at,sp.last_seen_at,
           s.display_name AS supplier,s.telegram_peer_id,cp.id AS catalog_id,
           cp.display_name,cp.approval_status,cp.approval_ref,cp.display_price_idr,
           cp.sell_price_xtr,cp.enabled,
           (SELECT ss.availability FROM stock_snapshots ss WHERE ss.source_product_id=sp.id
             ORDER BY ss.observed_at DESC,ss.id DESC LIMIT 1) AS latest_observation
           FROM source_products sp JOIN suppliers s ON s.id=sp.supplier_id
           JOIN catalog_products cp ON cp.source_product_id=sp.id"""


def _product_rows():
    return rows(PRODUCT_SQL + " ORDER BY sp.source_name, sp.id")


def _decorate(product):
    product = dict(product)
    age = (now() - product["last_verified_at"]).total_seconds() if product["last_verified_at"] else None
    product["freshness"] = "FRESH" if (product["availability"] != "UNKNOWN" and age is not None and age <= STALE_SECONDS
        and product["latest_observation"] in ("AVAILABLE", "SOLD_OUT")) else "STALE"
    product["last_cost_usd"] = str(product["last_cost_usd"]) if product["last_cost_usd"] is not None else None
    return as_json(product)


@app.get("/v1/admin/products")
def products(page: int = Query(default=1, ge=1),
             page_size: int = Query(default=10, ge=1, le=50),
             q: str = Query(default="", max_length=100)):
    """Return a bounded page using the same literal name search for count and rows."""
    term = q.strip()
    condition = " WHERE POSITION(lower(%s) IN lower(sp.source_name)) > 0"
    with db() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        total = conn.execute(
            "SELECT count(*) AS total FROM source_products sp "
            "JOIN suppliers s ON s.id=sp.supplier_id "
            "JOIN catalog_products cp ON cp.source_product_id=sp.id" + condition,
            (term,),
        ).fetchone()["total"]
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, total_pages)
        items = conn.execute(
            PRODUCT_SQL + condition + " ORDER BY sp.source_name, sp.id LIMIT %s OFFSET %s",
            (term, page_size, (page - 1) * page_size),
        ).fetchall()
    return {"items": [_decorate(item) for item in items], "page": page,
            "page_size": page_size, "total": total, "total_pages": total_pages}


@app.get("/v1/admin/overview")
def overview():
    products_data = [_decorate(product) for product in _product_rows()]
    fresh = [p for p in products_data if p["freshness"] == "FRESH"]
    latest = one("SELECT status,started_at,ended_at,error_code FROM sync_runs ORDER BY started_at DESC LIMIT 1")
    return {
        "known_fresh_stock": sum(p["last_stock"] or 0 for p in fresh if p["availability"] == "AVAILABLE"),
        "available_variants": sum(p["availability"] == "AVAILABLE" for p in fresh),
        "sold_out_variants": sum(p["availability"] == "SOLD_OUT" for p in fresh),
        "stale_or_unknown": len(products_data) - len(fresh),
        "supplier_count": len(rows("SELECT id FROM suppliers")),
        "last_run": as_json(latest),
        "mode": "development" if os.getenv("APP_ENV") == "development" else "production",
        "checkout_enabled": bool(one("SELECT singleton FROM qris_asset WHERE singleton=true")),
    }


@app.get("/v1/admin/products/{product_id}/history")
def history(product_id: UUID, page: int = Query(default=1, ge=1),
            page_size: int = Query(default=5, ge=1, le=50)):
    with db() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        total = conn.execute(
            "SELECT count(*) AS total FROM stock_snapshots WHERE source_product_id=%s",
            (product_id,),
        ).fetchone()["total"]
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, total_pages)
        items = conn.execute(
            """SELECT quantity,price_idr,price_usd,availability,observed_at
               FROM stock_snapshots WHERE source_product_id=%s
               ORDER BY observed_at DESC,id DESC LIMIT %s OFFSET %s""",
            (product_id, page_size, (page - 1) * page_size),
        ).fetchall()
    return {"items": as_json(items), "page": page, "page_size": page_size,
            "total": total, "total_pages": total_pages}


@app.get("/v1/admin/sync/runs")
def sync_runs(page: int = Query(default=1, ge=1),
              page_size: int = Query(default=10, ge=1, le=50)):
    """Return all run history in deterministic, bounded pages."""
    source = " FROM sync_runs r JOIN suppliers s ON s.id=r.supplier_id"
    with db() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        total = conn.execute("SELECT count(*) AS total" + source).fetchone()["total"]
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, total_pages)
        items = conn.execute(
            "SELECT r.id,r.status,r.started_at,r.ended_at,r.parsed_count,"
            "r.error_code,s.display_name AS supplier" + source +
            " ORDER BY r.started_at DESC, r.id DESC LIMIT %s OFFSET %s",
            (page_size, (page - 1) * page_size),
        ).fetchall()
    return {"items": as_json(items), "page": page, "page_size": page_size,
            "total": total, "total_pages": total_pages}


PURCHASE_REQUEST_SELECT = """SELECT pr.id,pr.telegram_user_id,pr.product_name,
                                 COALESCE(NULLIF(pr.product_description,''),sp.description) AS product_description,
                                 pr.quantity,pr.unit_price_idr,
                                 pr.total_idr,pr.status,pr.created_at,pr.paid_at,pr.payment_reference,
                                 pr.proof_received_at,pr.proof_media_type,pr.approved_by_admin_id,
                                 pr.fulfillment_message_id,pr.fulfilled_at,pr.rejected_at,pr.rejection_reason
                          FROM purchase_requests pr
                          JOIN catalog_products cp ON cp.id=pr.catalog_product_id
                          JOIN source_products sp ON sp.id=cp.source_product_id"""


@app.get("/v1/admin/purchase-requests")
def purchase_requests(page: int = Query(default=1, ge=1),
                      page_size: int = Query(default=10, ge=1, le=50)):
    expire_purchase_requests(DATABASE_URL)
    with db() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        total = conn.execute("SELECT count(*) AS total FROM purchase_requests").fetchone()["total"]
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, total_pages)
        items = conn.execute(
            PURCHASE_REQUEST_SELECT + " ORDER BY pr.created_at DESC,pr.id DESC LIMIT %s OFFSET %s",
            (page_size, (page - 1) * page_size),
        ).fetchall()
    return {"items": as_json(items), "page": page, "page_size": page_size,
            "total": total, "total_pages": total_pages}


@app.get("/v1/admin/purchase-requests/{request_id}")
def purchase_request(request_id: UUID):
    expire_purchase_requests(DATABASE_URL)
    found = one(PURCHASE_REQUEST_SELECT + " WHERE pr.id=%s", (request_id,))
    if not found:
        raise HTTPException(404, "Permintaan tidak ditemukan")
    key = os.getenv("DELIVERY_ENCRYPTION_KEY", "")
    if not key:
        raise HTTPException(503, "Kunci riwayat pengiriman belum dikonfigurasi")
    events = rows(
        """SELECT id,revision,recipient_telegram_id,telegram_message_id,sent_at,
                  pgp_sym_decrypt(credentials_encrypted,%s) AS credentials,
                  pgp_sym_decrypt(message_encrypted,%s) AS message
           FROM purchase_delivery_events WHERE purchase_request_id=%s
           ORDER BY revision""", (key, key, request_id),
    )
    if found["fulfilled_at"] and not any(
            item["telegram_message_id"] == found["fulfillment_message_id"] for item in events):
        events.insert(0, {"id": None, "revision": 0,
                          "recipient_telegram_id": found["telegram_user_id"],
                          "telegram_message_id": found["fulfillment_message_id"],
                          "sent_at": found["fulfilled_at"], "credentials": None,
                          "message": None, "legacy": True})
    result = as_json(found)
    result["delivery_events"] = as_json(events)
    result["latest_credentials"] = next(
        (item["credentials"] for item in reversed(events) if item["credentials"] is not None), None)
    return result


@app.post("/v1/admin/purchase-requests/{request_id}/cancel")
def cancel_purchase_request(request_id: UUID):
    """Release a checkout reservation only while its payment is unapproved."""
    with db() as conn:
        found = conn.execute(
            """SELECT pr.status,pr.stock_debited,pr.quantity,cp.source_product_id
               FROM purchase_requests pr JOIN catalog_products cp ON cp.id=pr.catalog_product_id
               WHERE pr.id=%s FOR UPDATE OF pr""", (request_id,),
        ).fetchone()
        if not found:
            raise HTTPException(404, "Permintaan tidak ditemukan")
        if found["status"] not in ("QUOTED", "WAITING_PAYMENT", "REJECTED"):
            raise HTTPException(409, "Pesanan ini tidak dapat dibatalkan")
        if found["stock_debited"]:
            source = conn.execute(
                "SELECT last_stock,supplier_stock,availability FROM source_products WHERE id=%s FOR UPDATE",
                (found["source_product_id"],),
            ).fetchone()
            if source["last_stock"] is not None:
                restored = source["last_stock"] + found["quantity"]
                if source["supplier_stock"] is not None:
                    restored = min(restored, source["supplier_stock"])
                availability = ("UNKNOWN" if source["availability"] == "UNKNOWN" else
                                "AVAILABLE" if restored > 0 else "SOLD_OUT")
                conn.execute(
                    "UPDATE source_products SET last_stock=%s,availability=%s WHERE id=%s",
                    (restored, availability, found["source_product_id"]),
                )
        conn.execute(
            "UPDATE purchase_requests SET status='CANCELLED',stock_debited=false WHERE id=%s",
            (request_id,),
        )
    return {"id": str(request_id), "status": "CANCELLED"}


@app.get("/v1/admin/purchase-requests/{request_id}/proof")
def purchase_proof(request_id: UUID):
    found = one("SELECT proof_media_type,proof_data FROM purchase_requests WHERE id=%s", (request_id,))
    if not found or found["proof_data"] is None:
        raise HTTPException(404, "Bukti transfer belum tersedia")
    return Response(content=bytes(found["proof_data"]), media_type=found["proof_media_type"],
                    headers={"Cache-Control": "no-store", "Content-Disposition": "inline"})


@app.post("/v1/admin/purchase-requests/{request_id}/approve-and-deliver")
def approve_and_deliver(request_id: UUID, body: FulfillmentIn):
    return _send_delivery(request_id, body, correction=False)


@app.post("/v1/admin/purchase-requests/{request_id}/correct-delivery")
def correct_delivery(request_id: UUID, body: FulfillmentIn):
    return _send_delivery(request_id, body, correction=True)


def _send_delivery(request_id: UUID, body: FulfillmentIn, correction: bool):
    credentials = body.credentials.strip()
    if not credentials:
        raise HTTPException(422, "Deskripsi dan kredensial tidak boleh kosong")
    details = "\n\n".join(part for part in (body.description.strip(), credentials) if part)
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise HTTPException(503, "Token bot Telegram belum dikonfigurasi pada layanan API")
    key = os.getenv("DELIVERY_ENCRYPTION_KEY", "")
    if not key:
        raise HTTPException(503, "Kunci riwayat pengiriman belum dikonfigurasi")
    with db() as conn:
        found = conn.execute(
            """SELECT id,telegram_user_id,product_name,quantity,status,
                      proof_received_at,fulfilled_at
               FROM purchase_requests WHERE id=%s FOR UPDATE""", (request_id,),
        ).fetchone()
        if not found:
            raise HTTPException(404, "Permintaan tidak ditemukan")
        if correction and (found["fulfilled_at"] is None or found["status"] != "PAID"):
            raise HTTPException(409, "Koreksi hanya untuk detail yang sudah terkirim")
        if not correction and found["fulfilled_at"] is not None:
            raise HTTPException(409, "Detail produk sudah dikirim")
        if not correction and found["status"] not in ("PAYMENT_REVIEW", "PAID"):
            raise HTTPException(409, "Pembayaran belum siap diproses")
        if not correction and found["status"] == "PAYMENT_REVIEW" and found["proof_received_at"] is None:
            raise HTTPException(409, "Bukti transfer belum tersedia")
        if correction:
            latest = conn.execute(
                """SELECT pgp_sym_decrypt(credentials_encrypted,%s) AS credentials
                   FROM purchase_delivery_events WHERE purchase_request_id=%s
                   ORDER BY revision DESC LIMIT 1""", (key, request_id),
            ).fetchone()
            if latest and latest["credentials"] == credentials:
                raise HTTPException(409, "Kredensial sama dengan pengiriman terakhir; muat ulang detail transaksi")
        message = (("Koreksi detail pembelian" if correction else "Detail pembelian")
                   + f" #{str(request_id)[:8]}\n"
                   f"Produk: {found['product_name']}\n"
                   f"Quantity: {found['quantity']} unit\n\n"
                   + f"Deskripsi dan kredensial:\n{details}")
        if len(message) > 4096:
            raise HTTPException(422, "Detail produk terlalu panjang untuk Telegram")
        revision = conn.execute(
            "SELECT COALESCE(MAX(revision),0)+1 AS revision FROM purchase_delivery_events WHERE purchase_request_id=%s",
            (request_id,),
        ).fetchone()["revision"]
        try:
            sent = BotAPI(token).call("sendMessage", {"chat_id": found["telegram_user_id"],
                                                    "text": message, "protect_content": True})
        except (BotAPIError, ValueError):
            raise HTTPException(502, "Status pengiriman belum pasti. Periksa chat pembeli sebelum mencoba lagi") from None
        telegram_date = sent.get("date")
        sent_at = (datetime.fromtimestamp(telegram_date, timezone.utc)
                   if isinstance(telegram_date, int) else now())
        delivered = conn.execute(
            """INSERT INTO purchase_delivery_events
               (purchase_request_id,revision,recipient_telegram_id,telegram_message_id,
                credentials_encrypted,message_encrypted,sent_at)
               VALUES (%s,%s,%s,%s,pgp_sym_encrypt(%s,%s),pgp_sym_encrypt(%s,%s),%s)
               RETURNING sent_at""",
            (request_id, revision, found["telegram_user_id"], sent["message_id"],
             credentials, key, message, key, sent_at),
        ).fetchone()
        if not correction:
            conn.execute(
                """UPDATE purchase_requests SET status='PAID',paid_at=COALESCE(paid_at,now()),
                          payment_reference=COALESCE(payment_reference,%s),
                          fulfillment_message_id=%s,fulfilled_at=%s WHERE id=%s""",
                ("DASH-" + str(request_id), sent["message_id"], delivered["sent_at"], request_id),
            )
    return {"id": str(request_id), "status": "PAID", "delivered": True,
            "revision": revision, "sent_at": as_json(delivered["sent_at"]),
            "recipient_telegram_id": found["telegram_user_id"]}


@app.post("/v1/admin/purchase-requests/{request_id}/reject")
def reject_payment(request_id: UUID, body: PaymentRejectionIn):
    reason = body.reason.strip()
    if not reason:
        raise HTTPException(422, "Alasan penolakan tidak boleh kosong")
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token:
        raise HTTPException(503, "Token bot Telegram belum dikonfigurasi pada layanan API")
    with db() as conn:
        found = conn.execute(
            """SELECT telegram_user_id,status,proof_received_at,created_at
               FROM purchase_requests WHERE id=%s FOR UPDATE""", (request_id,),
        ).fetchone()
        if not found:
            raise HTTPException(404, "Permintaan tidak ditemukan")
        if found["status"] != "PAYMENT_REVIEW" or found["proof_received_at"] is None:
            raise HTTPException(409, "Hanya bukti yang menunggu verifikasi dapat ditolak")
        within_deadline = found["created_at"] > now() - timedelta(minutes=PAYMENT_WINDOW_MINUTES)
        message = (f"Bukti pembayaran #{str(request_id)[:8]} ditolak admin.\n"
                   f"Alasan: {reason}\n\n"
                   + ("Ketuk Kirim ulang bukti dan unggah bukti transfer yang benar. "
                      "Pesanan belum dinyatakan lunas." if within_deadline else
                      "Batas pembayaran 30 menit telah lewat. Buat pesanan baru dari /catalog."))
        reply_markup = ({"inline_keyboard": [[{"text": "Kirim ulang bukti",
                                               "callback_data": f"paid:{request_id}"}]]}
                        if within_deadline else None)
        try:
            payload = {"chat_id": found["telegram_user_id"], "text": message}
            if reply_markup:
                payload["reply_markup"] = reply_markup
            BotAPI(token).call("sendMessage", payload)
        except (BotAPIError, ValueError):
            raise HTTPException(502, "Status pemberitahuan belum pasti. Periksa chat pembeli sebelum mencoba lagi") from None
        conn.execute(
            """UPDATE purchase_requests SET status='REJECTED',rejected_at=now(),
                      rejection_reason=%s WHERE id=%s""", (reason, request_id),
        )
    return {"id": str(request_id), "status": "REJECTED"}


@app.get("/v1/admin/sales")
def sales(page: int = Query(default=1, ge=1),
          page_size: int = Query(default=10, ge=1, le=50)):
    source = """ FROM (
      SELECT pr.id::text AS order_no,pr.product_name,pr.quantity,
             pr.unit_price_idr AS unit_price,pr.total_idr AS total,
             'IDR' AS currency,pr.telegram_user_id,pr.paid_at,pr.status,
             pr.payment_reference,pr.proof_received_at,pr.approved_by_admin_id,
             pr.fulfilled_at
      FROM purchase_requests pr WHERE pr.status='PAID'
      UNION ALL
      SELECT o.order_no,cp.display_name,oi.quantity,oi.unit_price_xtr,
             oi.quantity*oi.unit_price_xtr,'XTR',u.telegram_user_id,
             pe.created_at,o.status,pe.provider_charge_id,
             NULL::timestamptz,NULL::bigint,NULL::timestamptz
      FROM order_items oi JOIN orders o ON o.id=oi.order_id
      JOIN payment_events pe ON pe.order_id=o.id AND pe.event_type='SUCCESSFUL_PAYMENT'
      JOIN catalog_products cp ON cp.id=oi.catalog_product_id
      LEFT JOIN users u ON u.id=o.buyer_id
      WHERE o.status IN ('PAID','PROCESSING','COMPLETED')
    ) AS paid_sales"""
    with db() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        total = conn.execute("SELECT count(*) AS total" + source).fetchone()["total"]
        total_pages = max(1, (total + page_size - 1) // page_size)
        page = min(page, total_pages)
        items = conn.execute(
            "SELECT order_no,product_name,quantity,unit_price,total,currency,"
            " telegram_user_id,paid_at,status,payment_reference,"
            " proof_received_at,approved_by_admin_id,fulfilled_at" + source +
            " ORDER BY paid_at DESC,order_no DESC LIMIT %s OFFSET %s",
            (page_size, (page - 1) * page_size),
        ).fetchall()
    return {"items": as_json(items), "page": page, "page_size": page_size,
            "total": total, "total_pages": total_pages}


@app.get("/v1/admin/qris")
def qris_status():
    found = one("SELECT media_type,uploaded_at FROM qris_asset WHERE singleton=true")
    return {"configured": bool(found), "media_type": found["media_type"] if found else None,
            "uploaded_at": as_json(found["uploaded_at"]) if found else None}


@app.get("/v1/admin/qris/image")
def qris_image():
    found = one("SELECT media_type,image_data FROM qris_asset WHERE singleton=true")
    if not found:
        raise HTTPException(404, "QRIS belum diunggah")
    return Response(content=bytes(found["image_data"]), media_type=found["media_type"],
                    headers={"Cache-Control": "no-store"})


@app.post("/v1/admin/qris")
def upload_qris(body: QrisImageIn):
    try:
        image = base64.b64decode(body.image_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "Gambar QRIS tidak valid") from None
    if not (100 <= len(image) <= 1_000_000):
        raise HTTPException(422, "Ukuran gambar harus 100 byte sampai 1 MB")
    if body.media_type == "image/png" and not image.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(422, "Berkas harus PNG")
    if body.media_type == "image/jpeg" and not image.startswith(b"\xff\xd8\xff"):
        raise HTTPException(422, "Berkas harus JPEG")
    with db() as conn:
        found = conn.execute(
            """INSERT INTO qris_asset(singleton,media_type,image_data)
               VALUES(true,%s,%s) ON CONFLICT(singleton) DO UPDATE
               SET media_type=EXCLUDED.media_type,image_data=EXCLUDED.image_data,
                   uploaded_at=now() RETURNING media_type,uploaded_at""",
            (body.media_type, image),
        ).fetchone()
    return {"configured": True, "media_type": found["media_type"],
            "uploaded_at": as_json(found["uploaded_at"])}


@app.post("/v1/admin/purchase-requests/{request_id}/confirm")
def confirm_qris_payment(request_id: UUID, body: PaymentConfirmationIn):
    reference = body.payment_reference.strip()
    if len(reference) < 3:
        raise HTTPException(422, "Referensi pembayaran minimal 3 karakter")
    try:
        with db() as conn:
            found = conn.execute("SELECT status,proof_received_at,created_at FROM purchase_requests WHERE id=%s FOR UPDATE",
                                 (request_id,)).fetchone()
            if not found:
                raise HTTPException(404, "Permintaan tidak ditemukan")
            if found["status"] not in ("WAITING_PAYMENT", "PAYMENT_REVIEW"):
                raise HTTPException(409, "Hanya pembayaran QRIS yang menunggu verifikasi dapat dikonfirmasi")
            if (found["status"] == "WAITING_PAYMENT" and
                    found["created_at"] <= now() - timedelta(minutes=PAYMENT_WINDOW_MINUTES)):
                raise HTTPException(409, "Batas pembayaran 30 menit telah lewat. Buat pesanan baru")
            if found["proof_received_at"] is not None:
                raise HTTPException(409, "ACC bukti transfer melalui Telegram admin")
            paid = conn.execute(
                """UPDATE purchase_requests SET status='PAID',paid_at=now(),
                          payment_reference=%s WHERE id=%s
                   RETURNING id,status,paid_at,product_name,quantity,total_idr""",
                (reference, request_id),
            ).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "Referensi pembayaran sudah dipakai") from None
    return as_json(paid)


@app.get("/v1/admin/alerts")
def alerts():
    return as_json(rows("SELECT e.id,e.old_qty,e.new_qty,e.delivery_state,e.created_at,p.source_name,s.display_name AS supplier FROM restock_events e JOIN source_products p ON p.id=e.product_id JOIN suppliers s ON s.id=p.supplier_id ORDER BY e.created_at DESC LIMIT 50"))


@app.patch("/v1/admin/catalog/{catalog_id}")
def patch_catalog(catalog_id: UUID, body: CatalogPatch):
    if body.approval_status == "APPROVED" and not (body.approval_ref or "").strip():
        raise HTTPException(422, "approval reference required")
    if body.enabled and body.approval_status != "APPROVED":
        raise HTTPException(422, "approval required")
    with db() as conn:
        current = conn.execute(
            "SELECT display_price_idr FROM catalog_products WHERE id=%s FOR UPDATE", (catalog_id,)
        ).fetchone()
        if not current:
            raise HTTPException(404, "catalog product not found")
        if body.enabled and current["display_price_idr"] is None:
            raise HTTPException(422, "verified IDR supplier price required")
        changed = conn.execute(
            """UPDATE catalog_products SET approval_status=%s,approval_ref=%s,display_name=%s,
               enabled=%s WHERE id=%s RETURNING id""",
            (body.approval_status, body.approval_ref, body.display_name.strip(), body.enabled, catalog_id),
        ).fetchone()
        conn.execute("INSERT INTO audit_log(action,metadata) VALUES ('CATALOG_UPDATED',%s::jsonb)",
                     (json.dumps({"catalog_id": str(catalog_id),
                                  "approval_status": body.approval_status}),))
    return {"id": str(catalog_id), "status": "updated"}
