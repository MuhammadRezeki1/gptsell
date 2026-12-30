"""Read-only checks of admin pagination against PostgreSQL."""

import os
import unittest

import psycopg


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


if __name__ == "__main__":
    unittest.main()
