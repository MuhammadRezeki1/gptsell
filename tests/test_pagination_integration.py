"""Read-only checks of admin pagination against PostgreSQL."""

import os
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row


@unittest.skipUnless(os.getenv("DATABASE_URL"), "requires PostgreSQL")
class PaginationTests(unittest.TestCase):
    def test_pages_are_bounded_sorted_and_search_is_literal(self):
        from app.main import products

        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            total = conn.execute(
                "SELECT count(*) FROM source_products sp "
                "JOIN catalog_products cp ON cp.source_product_id=sp.id"
            ).fetchone()[0]

        first = products(page=1, page_size=3, q="")
        second = products(page=2, page_size=3, q="")
        self.assertEqual(first["total"], total)
        self.assertEqual(len(first["items"]), min(3, total))
        self.assertEqual(first["total_pages"], max(1, (total + 2) // 3))
        keys = [(p["source_name"], p["id"]) for p in first["items"] + second["items"]]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(len(keys), len(set(keys)))

        last = products(page=999, page_size=3, q="")
        self.assertEqual(last["page"], last["total_pages"])
        self.assertLessEqual(len(last["items"]), 3)

        literal = products(page=1, page_size=3, q="%")
        self.assertEqual(literal["total"], 0)
        self.assertEqual(literal["items"], [])

    def test_sync_history_pages_include_runs_beyond_first_page(self):
        from app.main import sync_runs

        with psycopg.connect(os.environ["DATABASE_URL"]) as conn:
            total = conn.execute(
                "SELECT count(*) FROM sync_runs r JOIN suppliers s ON s.id=r.supplier_id"
            ).fetchone()[0]
            expected = [str(row[0]) for row in conn.execute(
                "SELECT r.id FROM sync_runs r JOIN suppliers s ON s.id=r.supplier_id "
                "ORDER BY r.started_at DESC, r.id DESC LIMIT 6"
            ).fetchall()]

        first = sync_runs(page=1, page_size=3)
        second = sync_runs(page=2, page_size=3)
        self.assertEqual(first["total"], total)
        self.assertEqual(first["total_pages"], max(1, (total + 2) // 3))
        self.assertEqual([item["id"] for item in first["items"]], expected[:3])
        if total > 3:
            self.assertEqual([item["id"] for item in second["items"]], expected[3:6])
        else:
            self.assertEqual(second["page"], 1)
        last = sync_runs(page=999, page_size=3)
        self.assertEqual(last["page"], last["total_pages"])

    def test_stock_history_pages_include_every_snapshot(self):
        from app.main import history

        conn = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)
        try:
            supplier_id = conn.execute(
                "INSERT INTO suppliers(telegram_peer_id,display_name) VALUES(%s,'History test') RETURNING id",
                (uuid4().int % 10**15,),
            ).fetchone()["id"]
            product_id = conn.execute(
                """INSERT INTO source_products(supplier_id,source_key,source_name)
                   VALUES(%s,%s,'History test') RETURNING id""",
                (supplier_id, "history-" + uuid4().hex),
            ).fetchone()["id"]
            base = datetime.now(timezone.utc)
            for index in range(13):
                run_id = conn.execute(
                    "INSERT INTO sync_runs(supplier_id,status) VALUES(%s,'SUCCESS') RETURNING id",
                    (supplier_id,),
                ).fetchone()["id"]
                conn.execute(
                    """INSERT INTO stock_snapshots
                       (run_id,source_product_id,quantity,price_idr,availability,
                        parser_version,observed_at)
                       VALUES(%s,%s,%s,16000,'AVAILABLE','test',%s)""",
                    (run_id, product_id, index + 1, base + timedelta(minutes=index)),
                )

            class RollbackConnection:
                def execute(self, sql, params=None):
                    if sql.startswith("SET TRANSACTION"):
                        return None
                    return conn.execute(sql, params)

            with patch("app.main.db", return_value=nullcontext(RollbackConnection())):
                first = history(product_id, page=1, page_size=5)
                second = history(product_id, page=2, page_size=5)
                third = history(product_id, page=3, page_size=5)
                last = history(product_id, page=999, page_size=5)
            self.assertEqual((first["total"], first["total_pages"]), (13, 3))
            self.assertEqual([item["quantity"] for item in first["items"]], [13, 12, 11, 10, 9])
            self.assertEqual([item["quantity"] for item in second["items"]], [8, 7, 6, 5, 4])
            self.assertEqual([item["quantity"] for item in third["items"]], [3, 2, 1])
            self.assertEqual(last, third)
        finally:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    unittest.main()
