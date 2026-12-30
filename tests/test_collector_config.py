import os
import unittest
from unittest.mock import patch

from app.collector.config import TelegramConfig, view_only_menu_match


BASE = {
    "TELEGRAM_API_ID": "12345",
    "TELEGRAM_API_HASH": "a" * 32,
    "TELEGRAM_SUPPLIER_PEER_ID": "98765",
    "TELEGRAM_ALLOWED_MENU_LABELS": "Products,List All Products",
    "SYNC_INTERVAL_SECONDS": "300",
    "SYNC_ENABLED": "false",
    "SUPPLIER_PERMISSION_CONFIRMED": "false",
    "TELEGRAM_COLLECTOR_SESSION_PATH": os.path.abspath("test-telegram.session"),
}


class TelegramConfigTests(unittest.TestCase):
    def test_valid_shape_and_safe_defaults(self):
        with patch.dict(os.environ, BASE, clear=True):
            config = TelegramConfig.from_env()
        self.assertEqual(config.api_id, 12345)
        self.assertFalse(config.sync_enabled)
        self.assertFalse(config.permission_confirmed)
        self.assertEqual(config.allowed_menu_labels, ("Products", "List All Products"))

    def test_rejects_unsafe_menu_and_fast_poll(self):
        with patch.dict(os.environ, {**BASE, "TELEGRAM_ALLOWED_MENU_LABELS": "Buy,Products"}, clear=True):
            with self.assertRaises(ValueError):
                TelegramConfig.from_env()
        with patch.dict(os.environ, {**BASE, "TELEGRAM_ALLOWED_MENU_LABELS": "Payment,Products"}, clear=True):
            with self.assertRaises(ValueError):
                TelegramConfig.from_env()
        with patch.dict(os.environ, {**BASE, "SYNC_INTERVAL_SECONDS": "10"}, clear=True):
            with self.assertRaises(ValueError):
                TelegramConfig.from_env()

    def test_rejects_invalid_credentials_without_echoing_secret(self):
        with patch.dict(os.environ, {**BASE, "TELEGRAM_API_HASH": "not-a-hash"}, clear=True):
            with self.assertRaisesRegex(ValueError, "TELEGRAM_API_HASH") as error:
                TelegramConfig.from_env()
        self.assertNotIn("not-a-hash", str(error.exception))

    def test_decorative_emoji_does_not_hide_safe_menu_or_allow_buy(self):
        self.assertTrue(view_only_menu_match("📋 Products", "Products"))
        self.assertTrue(view_only_menu_match("List All Products", "List All Products"))
        self.assertFalse(view_only_menu_match("🛒 Buy all stock (15)", "Products"))
        self.assertFalse(view_only_menu_match("Products Buy", "Products"))

    def test_exact_products_text_is_allowlisted(self):
        with patch.dict(os.environ, {**BASE, "TELEGRAM_PRODUCTS_MENU_TEXT": "📋 Products"}, clear=True):
            self.assertEqual(TelegramConfig.from_env().products_menu_text, "📋 Products")
        with patch.dict(os.environ, {**BASE, "TELEGRAM_PRODUCTS_MENU_TEXT": "Buy"}, clear=True):
            with self.assertRaisesRegex(ValueError, "TELEGRAM_PRODUCTS_MENU_TEXT"):
                TelegramConfig.from_env()

    def test_exact_api_key_chatgpt_category_is_view_only(self):
        labels = "Products,List All Products,API Key ChatGPT"
        with patch.dict(os.environ, {**BASE, "TELEGRAM_ALLOWED_MENU_LABELS": labels}, clear=True):
            self.assertIn("API Key ChatGPT", TelegramConfig.from_env().allowed_menu_labels)
        self.assertTrue(view_only_menu_match("API Key ChatGPT", "API Key ChatGPT"))
        self.assertFalse(view_only_menu_match("API Key Claude", "API Key ChatGPT"))
        self.assertFalse(view_only_menu_match("API Key ChatGPT Buy", "API Key ChatGPT"))


if __name__ == "__main__":
    unittest.main()
