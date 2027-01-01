"""Expire unpaid checkout reservations and return their stock atomically."""

import psycopg
from psycopg.rows import dict_row


PAYMENT_WINDOW_MINUTES = 30


def expire_purchase_requests(database_url: str, batch_size: int = 100) -> int:
    """Delete overdue unpaid requests, restoring reserved stock exactly once."""
    expired = 0
    while True:
        with psycopg.connect(database_url, row_factory=dict_row) as conn:
            requests = conn.execute(
                """SELECT pr.id,pr.quantity,pr.stock_debited,cp.source_product_id
                   FROM purchase_requests pr
                   JOIN catalog_products cp ON cp.id=pr.catalog_product_id
                   WHERE pr.status IN ('QUOTED','WAITING_PAYMENT','REJECTED')
                     AND pr.created_at <= now() - (%s * interval '1 minute')
                   ORDER BY pr.created_at,pr.id LIMIT %s
                   FOR UPDATE OF pr SKIP LOCKED""",
                (PAYMENT_WINDOW_MINUTES, batch_size),
            ).fetchall()
            for purchase in requests:
                if purchase["stock_debited"]:
                    source = conn.execute(
                        """SELECT last_stock,supplier_stock,availability
                           FROM source_products WHERE id=%s FOR UPDATE""",
                        (purchase["source_product_id"],),
                    ).fetchone()
                    if source and source["last_stock"] is not None:
                        restored = source["last_stock"] + purchase["quantity"]
                        if source["supplier_stock"] is not None:
                            restored = min(restored, source["supplier_stock"])
                        availability = ("UNKNOWN" if source["availability"] == "UNKNOWN" else
                                        "AVAILABLE" if restored > 0 else "SOLD_OUT")
                        conn.execute(
                            """UPDATE source_products SET last_stock=%s,availability=%s
                               WHERE id=%s""",
                            (restored, availability, purchase["source_product_id"]),
                        )
                conn.execute("DELETE FROM purchase_requests WHERE id=%s", (purchase["id"],))
            expired += len(requests)
        if len(requests) < batch_size:
            return expired
