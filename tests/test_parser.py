import unittest
from decimal import Decimal

from app.parser import description_from_detail, eligible_name, parse_detail


class ParserTests(unittest.TestCase):
    def test_labeled_stock_and_prices(self):
        result = parse_detail("Product: GPT Authorized Demo\nStock: 15\nPrice: $12.71 / Rp235,000 each\nDiscount: buy 10+ $12.41")
        self.assertTrue(result.valid)
        self.assertEqual((result.quantity, result.price_idr, result.price_usd, result.availability),
                         (15, 235000, Decimal("12.71"), "AVAILABLE"))

    def test_decorative_prefix_on_stock_and_price(self):
        result = parse_detail("📦 Stock: 15\n💰 Price: $12.71 / Rp235,000 each")
        self.assertTrue(result.valid)
        self.assertEqual((result.quantity, result.price_idr, result.price_usd),
                         (15, 235000, Decimal("12.71")))

    def test_sold_out_and_unknown_are_distinct(self):
        self.assertEqual(parse_detail("GPT Demo · Sold Out").quantity, 0)
        unknown = parse_detail("Stock: unavailable\nPrice: Rp235.000")
        self.assertIsNone(unknown.quantity)
        self.assertEqual(unknown.availability, "UNKNOWN")
        self.assertFalse(unknown.valid)

    def test_ambiguous_and_negative_values_fail_closed(self):
        self.assertFalse(parse_detail("Stock: -2\nPrice: Rp235,000").valid)
        self.assertFalse(parse_detail("Stock: 4\nPrice: Rp235,000 / Rp250,000").valid)
        self.assertFalse(parse_detail("Stock: 4\nPrice: Rp23,50").valid)

    def test_only_allowed_product_names_enter_monitor(self):
        self.assertTrue(eligible_name("GPT Authorized Demo"))
        self.assertFalse(eligible_name("Gemini Pro 18 Months"))
        self.assertFalse(eligible_name("API Key ChatGPT"))
        self.assertTrue(eligible_name("API Key ChatGPT: ChatGPT Plus route 100M"))
        self.assertTrue(eligible_name("API Key ChatGPT: Relay Official OpenAI 100M"))
        self.assertFalse(eligible_name("API Key ChatGPT: API Key Claude"))

    def test_supplier_details_are_extracted_without_credentials(self):
        text = ("🛒 Product: ChatGPT plus official Subscriptions legal (CDK)\n"
                "📦 Stock: 15\n💰 Price: $12.71 / Rp235,000 each\n"
                "📄 Details\n• CDK code for 1 official ChatGPT Plus account, 1 month.\n"
                "• The month starts when the code is redeemed.")
        self.assertIn("CDK code", description_from_detail(text))
        self.assertNotIn("Price:", description_from_detail(text))
        self.assertIsNone(description_from_detail("Details\nPassword: secret"))
        self.assertIsNone(description_from_detail("Details\nuser@example.com"))
        self.assertEqual(description_from_detail("Detail\nTier: Plus\nModels: GPT"), "Tier: Plus\nModels: GPT")
        self.assertIsNone(description_from_detail("Detail\ncurl -H 'Authorization: Bearer sk-test12345678'"))
        self.assertEqual(description_from_detail(
            "Detail\nTier: Plus\nModels: GPT\ncurl -H 'Authorization: Bearer sk-test12345678'"),
            "Tier: Plus\nModels: GPT")


if __name__ == "__main__":
    unittest.main()
