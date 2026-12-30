"""Offline checks for the supplier catalog adapter."""

import unittest
from decimal import Decimal

from app.collector.worker import api_detail_matches_name, detail_matches_name, detail_text, parse_api_category_label, parse_catalog_label, source_key
from app.parser import parse_detail


class CollectorWorkerTests(unittest.TestCase):
    def test_sold_out_gpt_button(self):
        name, observation = parse_catalog_label("ChatGPT Free (Codex verified ✅) · Sold Out")
        self.assertEqual(name, "ChatGPT Free (Codex verified ✅)")
        self.assertEqual(observation.quantity, 0)
        self.assertEqual(observation.availability, "SOLD_OUT")

    def test_available_gpt_button_and_round_trip(self):
        name, observation = parse_catalog_label(
            "ChatGPT plus official Subscriptions legal (CDK) · $12.71 / Rp235,000 · 15")
        self.assertIn("CDK", name)
        self.assertEqual(observation.quantity, 15)
        self.assertEqual(observation.price_idr, 235000)
        self.assertEqual(observation.price_usd, Decimal("12.71"))
        self.assertEqual(parse_detail(detail_text(observation)), observation)

    def test_non_gpt_purchase_and_email_access_are_excluded(self):
        self.assertIsNone(parse_catalog_label("Gemini Pro · Sold Out"))
        self.assertIsNone(parse_catalog_label("🛒 Buy all stock (15)"))
        self.assertIsNone(parse_catalog_label("ChatGPT Plus UPI with email access · Sold Out"))

    def test_source_key_stable_across_case(self):
        self.assertEqual(source_key("ChatGPT Free"), source_key("chatgpt free"))

    def test_detail_product_name_must_match_catalog(self):
        self.assertTrue(detail_matches_name("🛒 Product: ChatGPT Plus", "ChatGPT Plus"))
        self.assertFalse(detail_matches_name("🛒 Product: Gemini Pro", "ChatGPT Plus"))

    def test_api_category_metadata_requires_product_detail_for_stock(self):
        name, observation = parse_api_category_label("ChatGPT Plus route 100M · $0.83 / Rp16,000")
        self.assertEqual(name, "ChatGPT Plus route 100M")
        self.assertIsNone(observation.quantity)
        self.assertEqual(observation.price_idr, 16000)
        sold_out = parse_api_category_label("GPT Image 200 images · Sold Out")
        self.assertEqual(sold_out[1].availability, "SOLD_OUT")
        self.assertIsNone(parse_api_category_label("🛒 Buy all stock (239)"))
        self.assertIsNone(parse_api_category_label("API Key Claude · Rp10,000"))

    def test_api_detail_match_requires_same_variant_and_quantity(self):
        self.assertTrue(api_detail_matches_name(
            "Product: API KEY 100M TOKEN ChatGPT Plus route\nStock: 239",
            "ChatGPT Plus route 100M"))
        self.assertTrue(api_detail_matches_name(
            "Product: API KEY 1000 IMAGES GPT Image\nStock: 7",
            "GPT Image 1000 images"))
        self.assertFalse(api_detail_matches_name(
            "Product: API KEY 250M TOKEN ChatGPT Plus route\nStock: 239",
            "ChatGPT Plus route 100M"))
        self.assertFalse(api_detail_matches_name(
            "Product: API KEY 100M TOKEN GPT UltraFast\nStock: 239",
            "ChatGPT Plus route 100M"))


if __name__ == "__main__":
    unittest.main()
