"""Customer bot behavior without a live Telegram token."""

import unittest
from io import BytesIO
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from app.bot.main import BotAPI, catalog_text, handle_update, monitor_text, product_text, response_for, short_product_label


class FakeAPI:
    def __init__(self):
        self.sent = []

    def call(self, method, payload):
        self.sent.append((method, payload))

    def send_photo(self, chat_id, path, caption, reply_markup):
        self.sent.append(("sendPhoto", {"chat_id": chat_id, "path": path,
                                        "caption": caption, "reply_markup": reply_markup}))


class BotTests(unittest.TestCase):
    def test_product_photo_uses_multipart_upload(self):
        image = Path(__file__).resolve().parents[1] / "app" / "bot" / "product_images" / "tg_b51913e5fbe2264e6fc62588.png"
        captured = []

        def fake_open(req, timeout):
            captured.append((req, timeout))
            return BytesIO(b'{"ok":true,"result":{"message_id":1}}')

        with patch("app.bot.main.request.urlopen", side_effect=fake_open):
            result = BotAPI("123:local-test").send_photo(17, image, "Detail", {"inline_keyboard": []})
        req, timeout = captured[0]
        self.assertEqual(result["message_id"], 1)
        self.assertIn("multipart/form-data", req.get_header("Content-type"))
        self.assertIn(b'name="photo"', req.data)
        self.assertIn(b'"inline_keyboard"', req.data)
        self.assertIn(image.read_bytes()[:20], req.data)
        self.assertEqual(timeout, 30)

    def test_start_replies_without_supplier_data(self):
        api = FakeAPI()
        handle_update(api, {"message": {"chat": {"id": 17, "type": "private"}, "text": "/start"}}, "unused", 600)
        self.assertEqual(api.sent[0][0], "sendMessage")
        self.assertEqual(api.sent[0][1]["chat_id"], 17)
        self.assertIn("Selamat datang", api.sent[0][1]["text"])
        self.assertEqual(api.sent[0][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "catalog")

    def test_buyer_catalog_buttons_use_stable_product_key(self):
        api = FakeAPI()
        rows = [{"source_key": "tg_b51913e5fbe2264e6fc62588", "display_name": "ChatGPT Free",
                 "last_stock": 2, "display_price_idr": 15100,
                 "last_verified_at": datetime.now(timezone.utc)}]
        with patch("app.bot.main.approved_products", return_value=rows):
            handle_update(api, {"message": {"chat": {"id": 17, "type": "private"},
                                            "text": "/catalog"}}, "unused", 600)
        payload = api.sent[0][1]
        self.assertNotIn("Rp", payload["text"])
        self.assertNotIn("stok 2", payload["text"].lower())
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][0][0]["callback_data"],
                         "product:tg_b51913e5fbe2264e6fc62588")
        self.assertIn("1. ChatGPT Free", payload["text"])
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][0][0]["text"], "1. GPT Free")
        self.assertNotIn("Buy", str(payload["reply_markup"]))

    def test_catalog_pagination_edits_message_and_keeps_stable_product_keys(self):
        api = FakeAPI()
        rows = [{"source_key": f"tg_{n:024x}", "display_name": f"ChatGPT variant {n}"}
                for n in range(1, 14)]
        callback = {"callback_query": {"id": "page1", "from": {"id": 17},
                                        "data": "catalog_page:2",
                                        "message": {"message_id": 81,
                                                    "chat": {"id": 17, "type": "private"}}}}
        with patch("app.bot.main.approved_products", return_value=rows):
            handle_update(api, callback, "unused", 600)
        self.assertEqual([method for method, _ in api.sent], ["answerCallbackQuery", "editMessageText"])
        payload = api.sent[1][1]
        self.assertEqual(payload["message_id"], 81)
        self.assertIn("Halaman 2/3", payload["text"])
        self.assertIn("7. ChatGPT variant 7", payload["text"])
        self.assertNotIn("\n1. ChatGPT variant 1\n", payload["text"])
        buttons = payload["reply_markup"]["inline_keyboard"]
        self.assertEqual(buttons[0][0]["callback_data"], "product:tg_000000000000000000000007")
        self.assertEqual(buttons[-2][0]["callback_data"], "catalog_page:1")
        self.assertEqual(buttons[-2][-1]["callback_data"], "catalog_page:3")

    def test_admin_page_requires_admin_and_clamps_after_stock_changes(self):
        api = FakeAPI()
        callback = {"callback_query": {"id": "page2", "from": {"id": 18},
                                        "data": "preview_page:2",
                                        "message": {"message_id": 82,
                                                    "chat": {"id": 18, "type": "private"}}}}
        with patch("app.bot.main.monitored_products") as query:
            handle_update(api, callback, "unused", 600, frozenset({17}))
        query.assert_not_called()
        self.assertEqual([method for method, _ in api.sent], ["answerCallbackQuery"])

        callback["callback_query"]["from"]["id"] = 17
        callback["callback_query"]["message"]["chat"]["id"] = 17
        rows = [{"source_key": "tg_000000000000000000000001", "source_name": "ChatGPT Free",
                 "availability": "AVAILABLE"}]
        with patch("app.bot.main.monitored_products", return_value=rows):
            handle_update(api, callback, "unused", 600, frozenset({17}))
        self.assertEqual(api.sent[-1][0], "editMessageText")
        self.assertIn("Halaman 1/1", api.sent[-1][1]["text"])

    def test_detail_callback_sends_current_product_card_and_details(self):
        api = FakeAPI()
        rows = [{"source_key": "tg_b51913e5fbe2264e6fc62588", "display_name": "ChatGPT Free",
                 "last_stock": 2, "display_price_idr": 15100,
                 "description": "Akses GPT terverifikasi.",
                 "last_verified_at": datetime.now(timezone.utc)}]
        callback = {"callback_query": {"id": "cq1", "from": {"id": 17},
                                       "data": "product:tg_b51913e5fbe2264e6fc62588",
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        with patch("app.bot.main.approved_products", return_value=rows):
            handle_update(api, callback, "unused", 600)
        self.assertEqual([item[0] for item in api.sent], ["answerCallbackQuery", "sendPhoto"])
        self.assertIn("Rp15.100 per unit", api.sent[1][1]["caption"])
        self.assertIn("Akses GPT terverifikasi", api.sent[1][1]["caption"])
        self.assertIn("catalog", str(api.sent[1][1]["reply_markup"]))

    def test_detail_callback_rechecks_approval(self):
        api = FakeAPI()
        callback = {"callback_query": {"id": "cq2", "from": {"id": 17},
                                       "data": "product:tg_b51913e5fbe2264e6fc62588",
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        with patch("app.bot.main.approved_products", return_value=[]):
            handle_update(api, callback, "unused", 600)
        self.assertEqual([item[0] for item in api.sent], ["answerCallbackQuery", "sendMessage"])
        self.assertIn("belum tersedia", api.sent[1][1]["text"])

    def test_admin_stock_buttons_hide_values_until_detail(self):
        api = FakeAPI()
        rows = [{"source_key": "tg_b51913e5fbe2264e6fc62588",
                 "source_name": "ChatGPT Free", "last_stock": 354,
                 "availability": "AVAILABLE", "approval_status": "PENDING",
                 "display_price_idr": 15100, "description": "Akun GPT.",
                 "last_verified_at": datetime.now(timezone.utc)}]
        with patch("app.bot.main.monitored_products", return_value=rows):
            handle_update(api, {"message": {"chat": {"id": 17, "type": "private"},
                                            "from": {"id": 17}, "text": "/stock"}},
                          "unused", 600, frozenset({17}))
            callback = {"callback_query": {"id": "cq3", "from": {"id": 17},
                                           "data": "admin_product:tg_b51913e5fbe2264e6fc62588",
                                           "message": {"chat": {"id": 17, "type": "private"}}}}
            handle_update(api, callback, "unused", 600, frozenset({17}))
        list_payload = api.sent[0][1]
        self.assertNotIn("354", list_payload["text"])
        self.assertNotIn("Rp", list_payload["text"])
        self.assertIn("1. ChatGPT Free", list_payload["text"])
        self.assertEqual(list_payload["reply_markup"]["inline_keyboard"][0][0]["text"], "1. GPT Free · Ready")
        self.assertEqual(api.sent[2][0], "sendPhoto")
        self.assertIn("354 unit", api.sent[2][1]["caption"])
        self.assertIn("Rp15.100", api.sent[2][1]["caption"])
        self.assertIn("PENDING", api.sent[2][1]["caption"])

    def test_qris_is_soon_and_cancel_creates_no_order(self):
        api = FakeAPI()
        base = {"from": {"id": 17}, "message": {"chat": {"id": 17, "type": "private"}}}
        handle_update(api, {"callback_query": {**base, "id": "cq4", "data": "qris_soon"}}, "unused", 600)
        handle_update(api, {"callback_query": {**base, "id": "cq5", "data": "cancel"}}, "unused", 600)
        self.assertEqual([entry[0] for entry in api.sent],
                         ["answerCallbackQuery", "answerCallbackQuery", "sendMessage"])
        self.assertTrue(api.sent[0][1]["show_alert"])
        self.assertIn("segera hadir", api.sent[0][1]["text"])
        self.assertIn("Belum ada pesanan", api.sent[2][1]["text"])
        self.assertEqual(api.sent[2][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "catalog")

    def test_admin_product_button_is_private(self):
        api = FakeAPI()
        callback = {"callback_query": {"id": "cq6", "from": {"id": 18},
                                       "data": "admin_product:tg_b51913e5fbe2264e6fc62588",
                                       "message": {"chat": {"id": 18, "type": "private"}}}}
        with patch("app.bot.main.monitored_products") as query:
            handle_update(api, callback, "unused", 600, frozenset({17}))
        query.assert_not_called()
        self.assertIn("hanya untuk admin", api.sent[1][1]["text"])

    def test_sold_out_admin_detail_has_no_qris_action(self):
        api = FakeAPI()
        rows = [{"source_key": "tg_792ec71d8b4b35c256c2b882",
                 "source_name": "ChatGPT Team/business (Head)", "last_stock": 0,
                 "availability": "SOLD_OUT", "approval_status": "PENDING",
                 "display_price_idr": None, "description": None,
                 "last_verified_at": datetime.now(timezone.utc)}]
        callback = {"callback_query": {"id": "cq7", "from": {"id": 17},
                                       "data": "admin_product:tg_792ec71d8b4b35c256c2b882",
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        with patch("app.bot.main.monitored_products", return_value=rows):
            handle_update(api, callback, "unused", 600, frozenset({17}))
        self.assertEqual(api.sent[1][0], "sendMessage")
        caption = api.sent[1][1]["text"]
        buttons = str(api.sent[1][1]["reply_markup"])
        self.assertIn("Sold Out", caption)
        self.assertIn("Harga: Belum tersedia", caption)
        self.assertIn("tidak menyediakan deskripsi", caption)
        self.assertNotIn("qris_soon", buttons)
        self.assertIn("'callback_data': 'stock'", buttons)

    def test_codex_verified_sold_out_is_labeled_habis_without_green_check(self):
        from app.bot.main import admin_product_text, catalog_keyboard, monitor_text
        rows = [{"source_key": "tg_792ec71d8b4b35c256c2b882",
                 "source_name": "ChatGPT Plus Gopay with mail access (codex verified ✅)",
                 "last_stock": 0, "availability": "SOLD_OUT", "approval_status": "PENDING",
                 "display_price_idr": None, "description": None,
                 "last_verified_at": datetime.now(timezone.utc)}]
        button = catalog_keyboard(rows, admin=True)["inline_keyboard"][0][0]["text"]
        self.assertEqual(button, "1. GPT Gopay Codex · Habis")
        self.assertNotIn("✅", monitor_text(rows))
        self.assertNotIn("✅", admin_product_text(rows[0]))
        self.assertIn("Sold Out", admin_product_text(rows[0]))
        rows[0]["description"] = "Deskripsi yang pernah diverifikasi."
        rows[0]["description_verified_at"] = datetime.now(timezone.utc)
        self.assertIn("Deskripsi terakhir saat tersedia (dibaca ", admin_product_text(rows[0]))

    def test_api_key_gpt_variants_get_distinct_short_buttons(self):
        from app.bot.main import catalog_keyboard
        rows = [{"source_key": f"tg_{number:024x}",
                 "source_name": f"API Key ChatGPT: ChatGPT Plus route {tier}",
                 "availability": "AVAILABLE"} for number, tier in enumerate(("100M", "250M"), 1)]
        buttons = catalog_keyboard(rows, admin=True)["inline_keyboard"][:2]
        self.assertEqual([row[0]["text"] for row in buttons],
                         ["1. API Plus 100M · Ready", "2. API Plus 250M · Ready"])

    def test_group_messages_are_ignored(self):
        api = FakeAPI()
        handle_update(api, {"message": {"chat": {"id": -17, "type": "group"}, "text": "/start"}}, "unused", 600)
        self.assertEqual(api.sent, [])

    def test_long_verified_names_remain_readable(self):
        names = [
            "ChatGPT Free (Codex verified ✅)",
            "ChatGPT Plus Gopay with mail access",
            "ChatGPT Plus Gopay with mail access (codex verified ✅)",
            "ChatGPT Plus UPI  with mail access (Codex Verified ✅)",
            "ChatGPT Team/business (Head)",
            "ChatGPT plus official Subscriptions legal (CDK)",
        ]
        rows = [{"source_key": f"tg_{index:024x}", "source_name": name,
                 "last_stock": 1, "availability": "AVAILABLE", "approval_status": "PENDING",
                 "last_verified_at": datetime.now(timezone.utc)}
                for index, name in enumerate(names, 1)]
        listing = monitor_text(rows)
        from app.bot.main import catalog_keyboard, visible_product_name
        buttons = catalog_keyboard(rows, admin=True)["inline_keyboard"][:-1]
        for index, name in enumerate(names, 1):
            self.assertIn(f"{index}. {visible_product_name(name)}", listing)
            self.assertTrue(buttons[index - 1][0]["text"].startswith(f"{index}. "))
            self.assertIn(" · Ready", buttons[index - 1][0]["text"])
            self.assertNotIn("✅", buttons[index - 1][0]["text"])
            self.assertLessEqual(len(buttons[index - 1][0]["text"]), 28)
        self.assertNotIn("Rp", listing)
        self.assertNotIn("stok 1", listing.lower())

    def test_empty_catalog_is_honest(self):
        with patch("app.bot.main.approved_products", return_value=[]):
            self.assertIn("Belum ada produk", response_for("/catalog", "unused", 600))

    def test_catalog_shows_only_passed_real_rows(self):
        rows = [{"display_name": "ChatGPT Team", "last_stock": 2,
                 "display_price_idr": 245000, "description": "Akses satu bulan.",
                 "last_verified_at": datetime.now(timezone.utc)}]
        text = catalog_text(rows)
        self.assertIn("Katalog GPT", text)
        self.assertIn("1. ChatGPT Team", text)
        self.assertNotIn("Rp245.000", text)
        self.assertNotIn("/product 1", text)
        self.assertIn("Akses satu bulan.", product_text(rows, 1))
        self.assertIn("Rp245.000 per unit", product_text(rows, 1))

    def test_product_detail_uses_only_approved_rows(self):
        rows = [{"display_name": "ChatGPT Team", "last_stock": 2,
                 "display_price_idr": 245000,
                 "description": "Akses satu bulan.\nTap the Redeem code button in this bot."}]
        with patch("app.bot.main.approved_products", return_value=rows):
            self.assertIn("Akses satu bulan.", response_for("/product 1", "unused", 600))
            self.assertNotIn("Redeem code button", response_for("/product 1", "unused", 600))
            self.assertIn("Nomor produk tidak tersedia", response_for("/product 2", "unused", 600))

    def test_pending_stock_preview_is_admin_only(self):
        rows = [{"source_name": "ChatGPT Legal CDK", "last_stock": 15,
                 "availability": "AVAILABLE", "approval_status": "PENDING",
                 "last_verified_at": datetime.now(timezone.utc)}]
        with patch("app.bot.main.monitored_products", return_value=rows) as query:
            self.assertIn("hanya tersedia untuk admin", response_for("/preview", "unused", 600))
            query.assert_not_called()
            self.assertIn("Ketuk tombol", response_for("/preview", "unused", 600, is_admin=True))
            self.assertNotIn("stok 15", response_for("/stock", "unused", 600, is_admin=True))

    def test_admin_identity_comes_from_private_sender(self):
        api = FakeAPI()
        rows = [{"source_name": "ChatGPT Legal CDK", "last_stock": 15,
                 "availability": "AVAILABLE", "approval_status": "PENDING",
                 "last_verified_at": datetime.now(timezone.utc)}]
        with patch("app.bot.main.monitored_products", return_value=rows):
            handle_update(api, {"message": {"chat": {"id": 17, "type": "private"},
                                            "from": {"id": 17}, "text": "/stock"}},
                          "unused", 600, frozenset({17}))
            handle_update(api, {"message": {"chat": {"id": 18, "type": "private"},
                                            "from": {"id": 18}, "text": "/preview"}},
                          "unused", 600, frozenset({17}))
        self.assertIn("Ketuk tombol", api.sent[0][1]["text"])
        self.assertIn("hanya tersedia untuk admin", api.sent[1][1]["text"])

    def test_admin_catalog_explains_pending_review(self):
        rows = [{"source_name": "ChatGPT Legal CDK", "last_stock": 15,
                 "availability": "AVAILABLE", "approval_status": "PENDING",
                 "last_verified_at": datetime.now(timezone.utc)}]
        with patch("app.bot.main.approved_products", return_value=[]), \
             patch("app.bot.main.monitored_products", return_value=rows):
            admin_catalog = response_for("/catalog", "unused", 600, is_admin=True)
            self.assertIn("menunggu review", admin_catalog)
            self.assertIn("ChatGPT Legal CDK", admin_catalog)
            self.assertIn("Preview katalog GPT untuk admin", admin_catalog)
            self.assertNotIn("ChatGPT Legal CDK", response_for("/catalog", "unused", 600))

    def test_monitor_text_has_no_sale_price(self):
        rows = [{"source_name": "ChatGPT Legal CDK", "last_stock": 0,
                 "availability": "SOLD_OUT", "approval_status": "PENDING",
                 "last_verified_at": datetime.now(timezone.utc)}]
        text = monitor_text(rows)
        self.assertNotIn("Sold Out", text)
        self.assertNotIn("XTR", text)


if __name__ == "__main__":
    unittest.main()
