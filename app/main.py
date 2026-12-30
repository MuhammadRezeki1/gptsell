"""StockHub monitor API. Public access is restricted by the Nginx auth gateway."""
import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal
from uuid import UUID

import psycopg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field

from app.parser import description_from_detail, eligible_name, parse_detail
from app.pricing import selling_price_idr
from app.telegram_sessions import router as telegram_sessions_router


app = FastAPI(title="StockHub Admin API", docs_url=None, redoc_url=None)
app.include_router(telegram_sessions_router)
DATABASE_URL = os.environ["DATABASE_URL"]
STALE_SECONDS = int(os.getenv("SYNC_STALE_SECONDS", "600"))


@app.middleware("http")
async def require_csrf_header(request: Request, call_next):
    """Reject browser cross-site writes while HTTP Basic Auth is in use."""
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
            "SELECT availability,last_stock FROM source_products WHERE id=%s FOR UPDATE", (product_id,)
        ).fetchone()
        snapshot = conn.execute(
            """INSERT INTO stock_snapshots(run_id,source_product_id,quantity,price_idr,price_usd,
               availability,parser_version,source_message_id,observed_at)
               VALUES (%s,%s,%s,%s,%s,%s,'v1',%s,%s) RETURNING id""",
            (run["id"], product_id, parsed.quantity, parsed.price_idr, parsed.price_usd,
             parsed.availability, item.source_message_id, observed_at),
        ).fetchone()
        if parsed.valid and parsed.availability != "UNKNOWN":
            conn.execute(
                """UPDATE source_products SET last_stock=%s,last_cost_idr=%s,last_cost_usd=%s,
                   availability=%s,last_verified_at=%s,last_seen_at=%s,
                   description=CASE WHEN %s::text='AVAILABLE' THEN %s ELSE COALESCE(%s,description) END,
                   description_verified_at=CASE WHEN %s::text IS NOT NULL THEN %s
                     WHEN %s::text='AVAILABLE' THEN NULL ELSE description_verified_at END
                   WHERE id=%s""",
                (parsed.quantity, parsed.price_idr, parsed.price_usd, parsed.availability,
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
        if (parsed.valid and parsed.availability == "AVAILABLE" and previous
                and previous["availability"] == "SOLD_OUT" and previous["last_stock"] == 0):
            conn.execute(
                "INSERT INTO restock_events(product_id,snapshot_id,old_qty,new_qty) VALUES (%s,%s,0,%s)",
                (product_id, snapshot["id"], parsed.quantity),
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
           sp.description_verified_at,sp.last_stock,sp.last_cost_idr,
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
        "checkout_enabled": False,
    }


@app.get("/v1/admin/products/{product_id}/history")
def history(product_id: UUID):
    return as_json(rows(
        "SELECT quantity,price_idr,price_usd,availability,observed_at FROM stock_snapshots WHERE source_product_id=%s ORDER BY observed_at DESC LIMIT 100",
        (product_id,),
    ))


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
