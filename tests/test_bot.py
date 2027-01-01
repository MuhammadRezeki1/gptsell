"""Customer bot behavior without a live Telegram token."""

import unittest
from io import BytesIO
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from app.bot.main import BotAPI, UpdateLimiter, approved_products, catalog_text, handle_update, monitor_text, product_text, response_for, short_product_label
from app.pricing import MARKUP_IDR


class FakeAPI:
    def __init__(self):
        self.sent = []

    def call(self, method, payload):
        self.sent.append((method, payload))

    def download_file(self, file_id):
        return b"\xff\xd8\xffproof"

    def send_photo(self, chat_id, path, caption, reply_markup):
        self.sent.append(("sendPhoto", {"chat_id": chat_id, "path": path,
                                        "caption": caption, "reply_markup": reply_markup}))

    def send_photo_bytes(self, chat_id, image_data, media_type, caption, reply_markup):
        self.sent.append(("sendPhoto", {"chat_id": chat_id, "image_data": image_data,
                                        "media_type": media_type, "caption": caption,
                                        "reply_markup": reply_markup}))


class BotTests(unittest.TestCase):
    def test_update_limiter_bounds_bursts_per_user(self):
        limiter = UpdateLimiter(limit=2, window_seconds=30)
        self.assertFalse(limiter.allow(None, 0))
        self.assertTrue(limiter.allow(17, 0))
        self.assertTrue(limiter.allow(17, 1))
        self.assertFalse(limiter.allow(17, 2))
        self.assertTrue(limiter.allow(18, 2))
        self.assertTrue(limiter.allow(17, 31))

    def test_buyer_catalog_query_binds_markup_before_freshness(self):
        with patch("app.bot.main.psycopg.connect") as connect:
            connect.return_value.__enter__.return_value.execute.return_value.fetchall.return_value = []
            approved_products("unused", 600)
        query, parameters = connect.return_value.__enter__.return_value.execute.call_args.args
        self.assertIn("cp.display_price_idr = sp.last_cost_idr + %s", query)
        self.assertEqual(parameters, (MARKUP_IDR, 600))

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
        menu = api.sent[0][1]["reply_markup"]["inline_keyboard"]
        self.assertEqual([row[0]["callback_data"] for row in menu],
                         ["catalog_api", "catalog_account", "orders", "help"])
        self.assertNotIn("Stok tersedia", api.sent[0][1]["text"])

    def test_buyer_catalog_buttons_use_stable_product_key(self):
        api = FakeAPI()
        rows = [{"source_key": "tg_b51913e5fbe2264e6fc62588", "display_name": "ChatGPT Free",
                 "last_stock": 2, "display_price_idr": 15100,
                 "last_verified_at": datetime.now(timezone.utc)}]
        with patch("app.bot.main.approved_products", return_value=rows):
            handle_update(api, {"callback_query": {"id": "account", "from": {"id": 17},
                                                   "data": "catalog_account",
                                                   "message": {"chat": {"id": 17, "type": "private"}}}},
                          "unused", 600)
        payload = api.sent[1][1]
        self.assertNotIn("Rp", payload["text"])
        self.assertNotIn("stok 2", payload["text"].lower())
        self.assertIn("Katalog Akun GPT", payload["text"])
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][0][0]["callback_data"],
                         "product:tg_b51913e5fbe2264e6fc62588")
        self.assertIn("1. ChatGPT Free", payload["text"])
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][0][0]["text"], "1. GPT Free · Ready")
        self.assertNotIn("Buy", str(payload["reply_markup"]))

    def test_catalog_buttons_separate_api_and_account_products(self):
        api_key = "tg_000000000000000000000001"
        account_key = "tg_000000000000000000000002"
        rows = [
            {"source_key": api_key, "source_name": "API Key ChatGPT: GPT 100M",
             "display_name": "Paket 100M", "availability": "AVAILABLE",
             "last_stock": 3, "display_price_idr": 20000},
            {"source_key": account_key, "source_name": "ChatGPT Plus with mail access",
             "display_name": "Akun GPT Plus", "availability": "AVAILABLE",
             "last_stock": 2, "display_price_idr": 25000},
        ]
        api = FakeAPI()
        with patch("app.bot.main.approved_products", return_value=rows):
            handle_update(api, {"message": {"chat": {"id": 17, "type": "private"},
                                            "text": "/catalog"}}, "unused", 600)
            handle_update(api, {"callback_query": {"id": "api", "from": {"id": 17},
                                                   "data": "catalog_api",
                                                   "message": {"chat": {"id": 17, "type": "private"}}}},
                          "unused", 600)
            handle_update(api, {"callback_query": {"id": "account", "from": {"id": 17},
                                                   "data": "catalog_account",
                                                   "message": {"chat": {"id": 17, "type": "private"}}}},
                          "unused", 600)
            handle_update(api, {"callback_query": {"id": "detail", "from": {"id": 17},
                                                   "data": "product:" + api_key,
                                                   "message": {"chat": {"id": 17, "type": "private"}}}},
                          "unused", 600)
        chooser = api.sent[0][1]["reply_markup"]["inline_keyboard"]
        self.assertEqual([row[0]["callback_data"] for row in chooser[:2]],
                         ["catalog_api", "catalog_account"])
        api_listing = api.sent[2][1]
        self.assertIn("Paket 100M", api_listing["text"])
        self.assertNotIn("Akun GPT Plus", api_listing["text"])
        self.assertEqual(api_listing["reply_markup"]["inline_keyboard"][0][0]["callback_data"],
                         "product:" + api_key)
        account_listing = api.sent[4][1]
        self.assertIn("Akun GPT Plus", account_listing["text"])
        self.assertNotIn("Paket 100M", account_listing["text"])
        self.assertEqual(account_listing["reply_markup"]["inline_keyboard"][0][0]["callback_data"],
                         "product:" + account_key)
        detail = api.sent[-1][1]
        self.assertEqual(detail["reply_markup"]["inline_keyboard"][-1][0]["callback_data"],
                         "catalog_api")

    def test_buyer_sees_ready_and_sold_out_status_without_sold_out_checkout(self):
        ready_key = "tg_000000000000000000000001"
        sold_key = "tg_000000000000000000000002"
        rows = [
            {"source_key": ready_key, "display_name": "ChatGPT Free", "availability": "AVAILABLE",
             "last_stock": 2, "display_price_idr": 15100},
            {"source_key": sold_key, "display_name": "ChatGPT Plus", "availability": "SOLD_OUT",
             "last_stock": 0, "display_price_idr": None, "description": "Akses satu bulan."},
        ]
        api = FakeAPI()
        with patch("app.bot.main.approved_products", return_value=rows):
            handle_update(api, {"message": {"chat": {"id": 17, "type": "private"},
                                            "text": "/akun"}}, "unused", 600)
            handle_update(api, {"message": {"chat": {"id": 17, "type": "private"},
                                            "text": "/catalog"}}, "unused", 600)
            handle_update(api, {"callback_query": {"id": "sold", "from": {"id": 17},
                                                   "data": "product:" + sold_key,
                                                   "message": {"chat": {"id": 17, "type": "private"}}}},
                          "unused", 600)
        catalog = api.sent[0][1]
        self.assertIn("ChatGPT Free · Ready", catalog["text"])
        self.assertIn("ChatGPT Plus · Habis", catalog["text"])
        self.assertEqual(catalog["reply_markup"]["inline_keyboard"][1][0]["text"],
                         "2. GPT Plus · Habis")
        chooser = api.sent[1][1]
        self.assertEqual([row[0]["callback_data"] for row in chooser["reply_markup"]["inline_keyboard"][:2]],
                         ["catalog_api", "catalog_account"])
        self.assertEqual(api.sent[-1][0], "sendMessage")
        detail = api.sent[-1][1]
        self.assertIn("Status: Habis", detail["text"])
        self.assertIn("Harga: Belum tersedia", detail["text"])
        self.assertNotIn("Diperbarui:", detail["text"])
        self.assertNotIn("Buy all", str(detail["reply_markup"]))
        self.assertNotIn("quantity:", str(detail["reply_markup"]))

    def test_old_buy_button_cannot_open_qris_after_stock_sells_out(self):
        key = "tg_000000000000000000000002"
        sold_out = {"source_key": key, "display_name": "ChatGPT Plus",
                    "availability": "SOLD_OUT", "last_stock": 0,
                    "display_price_idr": None}
        api = FakeAPI()
        callback = {"callback_query": {"id": "old-buy", "from": {"id": 17},
                                       "data": "buy:" + key + ":1",
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        with patch("app.bot.main.approved_products", return_value=[sold_out]), \
             patch("app.bot.main.record_purchase_request") as save:
            handle_update(api, callback, "unused", 600, frozenset({99}))
        save.assert_not_called()
        self.assertIn("habis", api.sent[-1][1]["text"])

    def test_catalog_pagination_edits_message_and_keeps_stable_product_keys(self):
        api = FakeAPI()
        rows = [{"source_key": f"tg_{n:024x}", "display_name": f"ChatGPT variant {n}"}
                for n in range(1, 14)]
        callback = {"callback_query": {"id": "page1", "from": {"id": 17},
                                        "data": "account_page:2",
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
        self.assertEqual(buttons[-2][0]["callback_data"], "account_page:1")
        self.assertEqual(buttons[-2][-1]["callback_data"], "account_page:3")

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
        self.assertNotIn("Diperbarui:", api.sent[1][1]["caption"])
        self.assertIn("catalog", str(api.sent[1][1]["reply_markup"]))
        self.assertIn("quantity:tg_b51913e5fbe2264e6fc62588", str(api.sent[1][1]["reply_markup"]))
        self.assertIn("buy:tg_b51913e5fbe2264e6fc62588:2", str(api.sent[1][1]["reply_markup"]))
        self.assertIn("allstock:tg_b51913e5fbe2264e6fc62588:2", str(api.sent[1][1]["reply_markup"]))
        self.assertIn("2 × Rp15.100 = Rp30.200", api.sent[1][1]["caption"])
        self.assertNotIn("Bayar", str(api.sent[1][1]["reply_markup"]))

    def test_buy_all_uses_fresh_stock_and_exact_total(self):
        api = FakeAPI()
        key = "tg_b51913e5fbe2264e6fc62588"
        product = {"source_key": key, "catalog_id": "catalog-1", "display_name": "GPT Plus",
                   "last_stock": 210, "display_price_idr": 26000}
        request_id = "12345678-1234-1234-1234-123456789abc"
        callback = {"update_id": 42, "callback_query": {
            "id": "buy-all-42", "from": {"id": 17}, "data": f"allstock:{key}:210",
            "message": {"chat": {"id": 17, "type": "private"}}}}
        purchase = {"id": request_id, "product_name": "GPT Plus", "quantity": 210,
                    "unit_price_idr": 26000, "total_idr": 5460000,
                    "status": "QUOTED", "created": True,
                    "created_at": datetime.now(timezone.utc)}
        with patch("app.bot.main.approved_products", return_value=[product]), \
             patch("app.bot.main.get_qris_asset", return_value={"media_type": "image/png",
                                                                  "image_data": b"qris"}), \
             patch("app.bot.main.record_purchase_request", return_value=purchase) as save, \
             patch("app.bot.main.set_request_status", return_value=True):
            handle_update(api, callback, "unused", 600, frozenset())
        save.assert_called_once_with("unused", 17, -43, product, 210)
        self.assertEqual(api.sent[1][0], "sendPhoto")
        self.assertIn("Quantity: 210", api.sent[1][1]["caption"])
        self.assertIn("Harga/unit: Rp26.000", api.sent[1][1]["caption"])
        self.assertIn("Total bayar: Rp5.460.000", api.sent[1][1]["caption"])
        self.assertIn("Batas pembayaran:", api.sent[1][1]["caption"])
        self.assertIn("WIB (30 menit)", api.sent[1][1]["caption"])
        self.assertEqual([method for method, _ in api.sent], ["answerCallbackQuery", "sendPhoto"])

    def test_buy_all_rejects_changed_stock_before_creating_order(self):
        api = FakeAPI()
        key = "tg_b51913e5fbe2264e6fc62588"
        callback = {"callback_query": {"id": "buy-all-old", "from": {"id": 17},
                                       "data": f"allstock:{key}:210",
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        product = {"source_key": key, "last_stock": 200, "display_price_idr": 26000}
        with patch("app.bot.main.approved_products", return_value=[product]), \
             patch("app.bot.main.record_purchase_request") as save:
            handle_update(api, callback, "unused", 600, frozenset({99}))
        save.assert_not_called()
        self.assertIn("Stok berubah menjadi 200", api.sent[-1][1]["text"])

    def test_preset_quantity_uses_selected_units(self):
        api = FakeAPI()
        key = "tg_b51913e5fbe2264e6fc62588"
        product = {"source_key": key, "catalog_id": "catalog-1", "display_name": "GPT Plus",
                   "last_stock": 30, "display_price_idr": 26000}
        callback = {"update_id": 43, "callback_query": {"id": "buy-25", "from": {"id": 17},
                                                  "data": f"buy:{key}:25",
                                                  "message": {"chat": {"id": 17,
                                                                       "type": "private"}}}}
        purchase = {"id": "12345678-1234-1234-1234-123456789abc", "product_name": "GPT Plus",
                    "quantity": 25, "unit_price_idr": 26000, "total_idr": 650000,
                    "status": "WAITING_PAYMENT", "created": False,
                    "created_at": datetime.now(timezone.utc)}
        with patch("app.bot.main.approved_products", return_value=[product]), \
             patch("app.bot.main.get_qris_asset", return_value={"media_type": "image/png",
                                                                  "image_data": b"qris"}), \
             patch("app.bot.main.record_purchase_request", return_value=purchase) as save:
            handle_update(api, callback, "unused", 600, frozenset({99}))
        save.assert_called_once_with("unused", 17, -44, product, 25)
        self.assertIn("Total bayar: Rp650.000", api.sent[1][1]["caption"])

    def test_quantity_reply_validates_stock_and_logs_request(self):
        api = FakeAPI()
        key = "tg_b51913e5fbe2264e6fc62588"
        product = {"source_key": key, "catalog_id": "catalog-1",
                   "display_name": "ChatGPT Free", "last_stock": 2,
                   "display_price_idr": 15100}
        callback = {"callback_query": {"id": "quantity", "from": {"id": 17},
                                        "data": "quantity:" + key,
                                        "message": {"chat": {"id": 17, "type": "private"}}}}
        with patch("app.bot.main.approved_products", return_value=[product]):
            handle_update(api, callback, "unused", 600, frozenset({99}))
        prompt = api.sent[-1][1]
        self.assertTrue(prompt["reply_markup"]["force_reply"])
        base = {"message": {"chat": {"id": 17, "type": "private"},
                            "from": {"id": 17}, "message_id": 50,
                            "reply_to_message": {"text": prompt["text"],
                                                 "from": {"is_bot": True}}}}
        with patch("app.bot.main.approved_products", return_value=[product]), \
             patch("app.bot.main.get_qris_asset", return_value={"media_type":"image/png","image_data":b"image"}), \
             patch("app.bot.main.record_purchase_request") as save, \
             patch("app.bot.main.set_request_status", return_value=True) as change:
            handle_update(api, {"message": {**base["message"], "text": "3"}},
                          "unused", 600, frozenset({99}))
            save.assert_not_called()
            save.return_value = {"id": "12345678-1234-1234-1234-123456789abc",
                                 "product_name": "ChatGPT Free", "quantity": 2,
                                 "unit_price_idr": 15100, "total_idr": 30200,
                                 "status": "QUOTED", "created": True,
                                 "created_at": datetime.now(timezone.utc)}
            handle_update(api, {"message": {**base["message"], "text": "2"}},
                          "unused", 600, frozenset({99}))
            save.assert_called_once_with("unused", 17, 50, product, 2)
            change.assert_called_once_with("unused", save.return_value["id"], 17,
                                           "QUOTED", "WAITING_PAYMENT")
        self.assertIn("Stok terverifikasi hanya 2", api.sent[-2][1]["text"])
        self.assertEqual(api.sent[-1][0], "sendPhoto")
        self.assertIn("Quantity: 2", api.sent[-1][1]["caption"])
        self.assertIn("Harga/unit: Rp15.100", api.sent[-1][1]["caption"])
        self.assertIn("Rp30.200", api.sent[-1][1]["caption"])
        self.assertIn("paid:", str(api.sent[-1][1]["reply_markup"]))

    def test_qris_button_rechecks_buyer_product_and_sends_exact_total(self):
        api = FakeAPI()
        request_id = "12345678-1234-1234-1234-123456789abc"
        purchase = {"id": request_id, "catalog_product_id": "catalog-1",
                    "product_name": "ChatGPT Free", "quantity": 2,
                    "unit_price_idr": 15100, "total_idr": 30200,
                    "status": "QUOTED", "created_at": datetime.now(timezone.utc)}
        product = {"catalog_id": "catalog-1", "last_stock": 2,
                   "display_price_idr": 15100}
        callback = {"callback_query": {"id": "pay", "from": {"id": 17},
                                       "data": "pay:" + request_id,
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        with patch("app.bot.main.get_purchase_request", return_value=purchase) as get_order, \
             patch("app.bot.main.get_qris_asset", return_value={"media_type":"image/png","image_data":b"qris"}), \
             patch("app.bot.main.approved_products", return_value=[product]), \
             patch("app.bot.main.set_request_status", return_value=True) as change:
            handle_update(api, callback, "unused", 600, frozenset({99}))
        get_order.assert_called_once()
        change.assert_called_once()
        self.assertEqual(api.sent[1][0], "sendPhoto")
        self.assertIn("Rp30.200", api.sent[1][1]["caption"])
        self.assertIn("Quantity: 2", api.sent[1][1]["caption"])
        self.assertEqual([method for method, _ in api.sent], ["answerCallbackQuery", "sendPhoto"])

    def test_qris_button_rejects_price_change(self):
        api = FakeAPI()
        request_id = "12345678-1234-1234-1234-123456789abc"
        callback = {"callback_query": {"id": "pay", "from": {"id": 17},
                                       "data": "pay:" + request_id,
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        purchase = {"catalog_product_id": "catalog-1", "quantity": 2,
                    "unit_price_idr": 15100, "status": "QUOTED"}
        with patch("app.bot.main.get_purchase_request", return_value=purchase), \
             patch("app.bot.main.get_qris_asset", return_value={"media_type":"image/png","image_data":b"qris"}), \
             patch("app.bot.main.approved_products", return_value=[{"catalog_id":"catalog-1",
                                                                     "last_stock":2,"display_price_idr":16000}]), \
             patch("app.bot.main.set_request_status") as change:
            handle_update(api, callback, "unused", 600)
        change.assert_not_called()
        self.assertNotIn("sendPhoto", [method for method, _ in api.sent])
        self.assertIn("Stok atau harga berubah", api.sent[-1][1]["text"])

    def test_sudah_bayar_requests_proof_before_review(self):
        api = FakeAPI()
        request_id = "12345678-1234-1234-1234-123456789abc"
        callback = {"callback_query": {"id": "paid", "from": {"id": 17},
                                       "data": "paid:" + request_id,
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        purchase = {"product_name": "ChatGPT Free", "quantity": 2,
                    "total_idr": 30200, "status": "WAITING_PAYMENT"}
        with patch("app.bot.main.get_purchase_request", return_value=purchase), \
             patch("app.bot.main.save_payment_proof") as save:
            handle_update(api, callback, "unused", 600, frozenset({99}))
        save.assert_not_called()
        self.assertIn("Kode pembayaran: " + request_id, api.sent[1][1]["text"])
        self.assertIn("Rp30.200", api.sent[1][1]["text"])
        self.assertTrue(api.sent[1][1]["reply_markup"]["force_reply"])

    def test_rejected_proof_can_be_sent_again(self):
        api = FakeAPI()
        request_id = "12345678-1234-1234-1234-123456789abc"
        callback = {"callback_query": {"id": "retry", "from": {"id": 17},
                                       "data": "paid:" + request_id,
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        purchase = {"product_name": "GPT Plus", "quantity": 1,
                    "total_idr": 15100, "status": "REJECTED"}
        with patch("app.bot.main.get_purchase_request", return_value=purchase):
            handle_update(api, callback, "unused", 600)
        self.assertIn("Kode pembayaran: " + request_id, api.sent[1][1]["text"])
        self.assertTrue(api.sent[1][1]["reply_markup"]["force_reply"])

    def test_proof_is_saved_for_dashboard_and_buyer_waits(self):
        api = FakeAPI()
        request_id = "12345678-1234-1234-1234-123456789abc"
        proof_prompt = {"text": "Kirim bukti\nKode pembayaran: " + request_id,
                        "from": {"is_bot": True}}
        proof = {"message": {"chat": {"id": 17, "type": "private"},
                             "from": {"id": 17}, "message_id": 51,
                             "photo": [{"file_id": "proof-photo"}],
                             "reply_to_message": proof_prompt}}
        proof_row = {"id": request_id, "product_name": "GPT Plus", "quantity": 2,
                     "unit_price_idr": 15100, "total_idr": 30200}
        with patch("app.bot.main.save_payment_proof", return_value=proof_row) as save:
            handle_update(api, proof, "unused", 600, frozenset({99}))
        save.assert_called_once_with("unused", unittest.mock.ANY, 17, 51,
                                     "image/jpeg", b"\xff\xd8\xffproof")
        self.assertEqual([method for method, _ in api.sent], ["sendMessage"])
        self.assertEqual(api.sent[0][1]["chat_id"], 17)
        self.assertIn("dashboard admin", api.sent[0][1]["text"])
        self.assertIn("menunggu proses", api.sent[0][1]["text"])

    def test_buyer_cannot_approve_payment_or_send_admin_fulfillment(self):
        api = FakeAPI()
        request_id = "12345678-1234-1234-1234-123456789abc"
        approval = {"callback_query": {"id": "fake-acc", "from": {"id": 17},
                                       "data": f"approve:{request_id}:51",
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        with patch("app.bot.main.approve_payment_proof") as acc:
            handle_update(api, approval, "unused", 600, frozenset({99}))
        acc.assert_not_called()
        self.assertEqual([method for method, _ in api.sent], ["answerCallbackQuery"])

        fake_delivery = {"message": {"chat": {"id": 17, "type": "private"},
                                     "from": {"id": 17}, "message_id": 52,
                                     "text": "fake credential",
                                     "reply_to_message": {"text": "Kode pengiriman: " + request_id,
                                                          "from": {"is_bot": True}}}}
        with patch("app.bot.main.get_fulfillment_request") as lookup:
            handle_update(api, fake_delivery, "unused", 600, frozenset({99}))
        lookup.assert_not_called()

    def test_detail_callback_rechecks_approval(self):
        api = FakeAPI()
        callback = {"callback_query": {"id": "cq2", "from": {"id": 17},
                                       "data": "product:tg_b51913e5fbe2264e6fc62588",
                                       "message": {"chat": {"id": 17, "type": "private"}}}}
        with patch("app.bot.main.approved_products", return_value=[]):
            handle_update(api, callback, "unused", 600)
        self.assertEqual([item[0] for item in api.sent], ["answerCallbackQuery", "sendMessage"])
        self.assertIn("belum tersedia", api.sent[1][1]["text"])

    def test_admin_preview_buttons_hide_values_until_detail(self):
        api = FakeAPI()
        rows = [{"source_key": "tg_b51913e5fbe2264e6fc62588",
                 "source_name": "ChatGPT Free", "last_stock": 354,
                 "availability": "AVAILABLE", "approval_status": "PENDING",
                 "display_price_idr": 15100, "description": "Akun GPT.",
                 "last_verified_at": datetime.now(timezone.utc)}]
        with patch("app.bot.main.monitored_products", return_value=rows):
            handle_update(api, {"message": {"chat": {"id": 17, "type": "private"},
                                            "from": {"id": 17}, "text": "/preview"}},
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
        self.assertNotIn("PENDING", api.sent[2][1]["caption"])
        self.assertNotIn("Review:", api.sent[2][1]["caption"])

    def test_old_qris_button_is_rejected_and_cancel_creates_no_order(self):
        api = FakeAPI()
        base = {"from": {"id": 17}, "message": {"chat": {"id": 17, "type": "private"}}}
        handle_update(api, {"callback_query": {**base, "id": "cq4", "data": "qris_soon"}}, "unused", 600)
        handle_update(api, {"callback_query": {**base, "id": "cq5", "data": "cancel"}}, "unused", 600)
        self.assertEqual([entry[0] for entry in api.sent],
                         ["answerCallbackQuery", "answerCallbackQuery", "sendMessage"])
        self.assertTrue(api.sent[0][1]["show_alert"])
        self.assertIn("quantity", api.sent[0][1]["text"])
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
        self.assertIn("'callback_data': 'preview'", buttons)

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
        self.assertIn("Deskripsi terakhir saat tersedia:", admin_product_text(rows[0]))
        self.assertNotIn("Diperbarui:", admin_product_text(rows[0]))
        self.assertNotIn("(dibaca ", admin_product_text(rows[0]))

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
            self.assertIn("Belum ada produk API", response_for("/api", "unused", 600))
            self.assertIn("Belum ada akun", response_for("/akun", "unused", 600))
            self.assertIn("Pilih kategori", response_for("/catalog", "unused", 600))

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
        self.assertNotIn("Diperbarui:", product_text(rows, 1))

    def test_product_detail_uses_only_approved_rows(self):
        rows = [{"display_name": "ChatGPT Team", "last_stock": 2,
                 "display_price_idr": 245000,
                 "description": "Akses satu bulan.\nTap the Redeem code button in this bot."}]
        with patch("app.bot.main.approved_products", return_value=rows):
            self.assertIn("/api atau /akun", response_for("/product 1", "unused", 600))

    def test_product_descriptions_hide_abelstore_promotions(self):
        from app.bot.main import admin_product_text, visible_product_name

        description = ("Akses GPT selama 30 hari.\n"
                       "Beli lagi di Abelstore untuk promo.\n"
                       "• Abel Store GPT\n"
                       "• Base URL: https://api.abellabrouter.web.id/v1\n"
                       "Tap the Redeem code button in this bot.")
        product = {"display_name": "ChatGPT Free", "source_name": "ChatGPT Free",
                   "last_stock": 2, "display_price_idr": 15100,
                   "availability": "AVAILABLE", "approval_status": "APPROVED",
                   "description": description}
        for rendered in (product_text([product], 1), admin_product_text(product)):
            self.assertIn("Akses GPT selama 30 hari.", rendered)
            self.assertIn("api.abellabrouter.web.id/v1", rendered)
            self.assertNotIn("Abelstore", rendered)
            self.assertNotIn("Abel Store", rendered)
            self.assertNotIn("Redeem code button", rendered)
        self.assertEqual(visible_product_name("AbelStore ChatGPT Free"),
                         "GPT-Z store ChatGPT Free")
        self.assertEqual(visible_product_name("ABEL STORE GPT"), "GPT-Z store")

    def test_brand_only_description_uses_fallback(self):
        product = {"display_name": "ChatGPT Free", "last_stock": 2,
                   "display_price_idr": 15100, "description": "ABEL_STORE"}
        self.assertIn("Deskripsi supplier belum tersedia.", product_text([product], 1))

    def test_pending_stock_preview_is_admin_only(self):
        rows = [{"source_name": "ChatGPT Legal CDK", "last_stock": 15,
                 "availability": "AVAILABLE", "approval_status": "PENDING",
                 "last_verified_at": datetime.now(timezone.utc)}]
        with patch("app.bot.main.monitored_products", return_value=rows) as query, \
             patch("app.bot.main.approved_products", return_value=[]):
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
                                            "from": {"id": 17}, "text": "/preview"}},
                          "unused", 600, frozenset({17}))
            handle_update(api, {"message": {"chat": {"id": 18, "type": "private"},
                                            "from": {"id": 18}, "text": "/preview"}},
                          "unused", 600, frozenset({17}))
        self.assertIn("Ketuk tombol", api.sent[0][1]["text"])
        self.assertIn("hanya tersedia untuk admin", api.sent[1][1]["text"])

    def test_admin_catalog_stays_buyer_facing(self):
        rows = [{"source_name": "ChatGPT Legal CDK", "last_stock": 15,
                 "availability": "AVAILABLE", "approval_status": "PENDING",
                 "last_verified_at": datetime.now(timezone.utc)}]
        with patch("app.bot.main.approved_products", return_value=[]), \
             patch("app.bot.main.monitored_products", return_value=rows):
            admin_catalog = response_for("/catalog", "unused", 600, is_admin=True)
            buyer_catalog = response_for("/catalog", "unused", 600)
            self.assertEqual(admin_catalog, buyer_catalog)
            self.assertNotIn("ChatGPT Legal CDK", admin_catalog)
            self.assertIn("ChatGPT Legal CDK", response_for("/preview", "unused", 600,
                                                            is_admin=True))

    def test_admin_stock_command_shows_buyer_category_choice(self):
        api = FakeAPI()
        product = {"source_key": "tg_b51913e5fbe2264e6fc62588",
                   "display_name": "ChatGPT Free", "last_stock": 2,
                   "display_price_idr": 15100}
        with patch("app.bot.main.approved_products", return_value=[product]), \
             patch("app.bot.main.monitored_products") as preview:
            handle_update(api, {"message": {"chat": {"id": 17, "type": "private"},
                                            "from": {"id": 17}, "text": "/stock"}},
                          "unused", 600, frozenset({17}))
        preview.assert_not_called()
        self.assertIn("Pilih kategori", api.sent[0][1]["text"])
        self.assertNotIn("Monitor stok GPT untuk admin", api.sent[0][1]["text"])
        self.assertEqual(api.sent[0][1]["reply_markup"]["inline_keyboard"][0][0]
                         ["callback_data"], "catalog_api")

    def test_monitor_text_has_no_sale_price(self):
        rows = [{"source_name": "ChatGPT Legal CDK", "last_stock": 0,
                 "availability": "SOLD_OUT", "approval_status": "PENDING",
                 "last_verified_at": datetime.now(timezone.utc)}]
        text = monitor_text(rows)
        self.assertNotIn("Sold Out", text)
        self.assertNotIn("XTR", text)
        self.assertNotIn("PENDING", text)
        self.assertNotIn("status review", text)


if __name__ == "__main__":
    unittest.main()
