"""Database-level regression for source changes across a restock cycle."""
import os
import unittest
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row


@unittest.skipUnless(os.getenv("DATABASE_URL"), "requires PostgreSQL")
class RestockIntegrationTests(unittest.TestCase):
    def test_restock_refreshes_description_price_and_preserves_review_intent(self):
        from app.main import ObservationIn, _import_observations

        conn = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)
        try:
            supplier_id = conn.execute(
                """INSERT INTO suppliers(telegram_peer_id,display_name,permission_confirmed,enabled)
                   VALUES (%s,'GPT integration test',true,true) RETURNING id""",
                (uuid4().int % 10**15,),
            ).fetchone()["id"]
            source_key = "gpt-test-" + uuid4().hex

            def import_detail(detail):
                result = _import_observations(conn, supplier_id, [ObservationIn(
                    source_key=source_key,
                    source_name="GPT Integration Product",
                    detail_text=detail,
                )])
                self.assertEqual(result["rejected_count"], 0)

            def state():
                return conn.execute(
                    """SELECT sp.id,sp.availability,sp.description,sp.description_verified_at,
                              sp.last_cost_idr,cp.display_price_idr,cp.enabled
                       FROM source_products sp JOIN catalog_products cp ON cp.source_product_id=sp.id
                       WHERE sp.source_key=%s""",
                    (source_key,),
                ).fetchone()

            import_detail("Product: GPT Integration Product\nStock: 2\nPrice: Rp5,000\nDetails\nOriginal description")
            product = state()
            conn.execute(
                """UPDATE catalog_products SET approval_status='APPROVED',
                          approval_ref='integration-test',enabled=true WHERE source_product_id=%s""",
                (product["id"],),
            )
            import_detail("Product: GPT Integration Product\nStock: Sold Out")
            sold_out = state()
            self.assertEqual(sold_out["availability"], "SOLD_OUT")
            self.assertEqual(sold_out["description"], "Original description")
            self.assertIsNone(sold_out["display_price_idr"])
            self.assertTrue(sold_out["enabled"])

            import_detail("Product: GPT Integration Product\nStock: 4\nPrice: Rp7,000\nDetails\nUpdated description")
            restocked = state()
            self.assertEqual(restocked["availability"], "AVAILABLE")
            self.assertEqual(restocked["description"], "Updated description")
            self.assertEqual(restocked["last_cost_idr"], 7000)
            self.assertEqual(restocked["display_price_idr"], 17000)
            self.assertTrue(restocked["enabled"])
            self.assertEqual(conn.execute(
                "SELECT count(*) AS n FROM restock_events WHERE product_id=%s", (product["id"],)
            ).fetchone()["n"], 1)

            import_detail("Product: GPT Integration Product\nStock: 5\nPrice: Rp8,000")
            no_description = state()
            self.assertIsNone(no_description["description"])
            self.assertIsNone(no_description["description_verified_at"])
            self.assertEqual(no_description["display_price_idr"], 18000)
            self.assertTrue(no_description["enabled"])
            conn.execute("UPDATE source_products SET last_stock=3 WHERE id=%s", (product["id"],))
            import_detail("Product: GPT Integration Product\nStock: 5\nPrice: Rp8,000")
            self.assertEqual(conn.execute("SELECT last_stock FROM source_products WHERE id=%s",
                                          (product["id"],)).fetchone()["last_stock"], 3)
            import_detail("Product: GPT Integration Product\nStock: 8\nPrice: Rp8,000")
            self.assertEqual(conn.execute("SELECT last_stock,supplier_stock FROM source_products WHERE id=%s",
                                          (product["id"],)).fetchone(),
                             {"last_stock": 6, "supplier_stock": 8})
        finally:
            conn.rollback()
            conn.close()

    def test_api_key_chatgpt_variant_imports_only_metadata(self):
        from app.main import ObservationIn, _import_observations

        conn = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)
        try:
            supplier_id = conn.execute(
                """INSERT INTO suppliers(telegram_peer_id,display_name,permission_confirmed,enabled)
                   VALUES (%s,'GPT API integration test',true,true) RETURNING id""",
                (uuid4().int % 10**15,),
            ).fetchone()["id"]
            key = "tg_" + uuid4().hex[:24]
            result = _import_observations(conn, supplier_id, [ObservationIn(
                source_key=key,
                source_name="API Key ChatGPT: ChatGPT Plus route 100M",
                detail_text="Product: ChatGPT Plus route 100M\nStock: 239\nPrice: $0.83 / Rp16,000",
            )])
            self.assertEqual(result["rejected_count"], 0)
            product = conn.execute(
                """SELECT sp.last_stock,sp.last_cost_idr,sp.description,cp.display_price_idr,
                          cp.approval_status,cp.enabled
                   FROM source_products sp JOIN catalog_products cp ON cp.source_product_id=sp.id
                   WHERE sp.source_key=%s""", (key,),
            ).fetchone()
            self.assertEqual((product["last_stock"], product["last_cost_idr"],
                              product["display_price_idr"]), (239, 16000, 26000))
            self.assertIsNone(product["description"])
            self.assertEqual(product["approval_status"], "PENDING")
            self.assertFalse(product["enabled"])
        finally:
            conn.rollback()
            conn.close()
