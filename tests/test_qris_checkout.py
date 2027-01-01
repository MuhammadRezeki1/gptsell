"""Payment confirmation and QRIS asset checks against a rolled-back transaction."""

import base64
import os
import unittest
from contextlib import nullcontext
from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

import psycopg
from fastapi import HTTPException
from psycopg.rows import dict_row


@unittest.skipUnless(os.getenv("DATABASE_URL"), "requires PostgreSQL")
class QrisCheckoutTests(unittest.TestCase):
    def test_unpaid_requests_expire_after_30_minutes_and_restore_stock(self):
        from app.main import PaymentConfirmationIn, confirm_qris_payment
        from app.bot.main import save_payment_proof
        from app.purchase_expiry import expire_purchase_requests

        conn = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)
        try:
            supplier_id = conn.execute(
                """INSERT INTO suppliers(telegram_peer_id,display_name,permission_confirmed,enabled)
                   VALUES(%s,'Expiry test',true,true) RETURNING id""",
                (uuid4().int % 10**15,),
            ).fetchone()["id"]
            source_id = conn.execute(
                """INSERT INTO source_products(supplier_id,source_key,source_name,last_stock,
                                               supplier_stock,availability)
                   VALUES(%s,%s,'Expiry test',7,10,'AVAILABLE') RETURNING id""",
                (supplier_id, "test-" + uuid4().hex),
            ).fetchone()["id"]
            catalog_id = conn.execute(
                "INSERT INTO catalog_products(source_product_id,display_name) VALUES(%s,'Expiry test') RETURNING id",
                (source_id,),
            ).fetchone()["id"]
            buyer_id = uuid4().int % 10**15
            expired = []
            for message_id, status, quantity in ((1, "WAITING_PAYMENT", 2), (2, "REJECTED", 1)):
                expired.append(conn.execute(
                    """INSERT INTO purchase_requests
                       (telegram_user_id,telegram_message_id,catalog_product_id,product_name,
                        quantity,unit_price_idr,total_idr,status,stock_debited,created_at)
                       VALUES(%s,%s,%s,'Expiry test',%s,1000,%s,%s,true,
                              now()-interval '31 minutes') RETURNING id""",
                    (buyer_id, message_id, catalog_id, quantity, quantity * 1000, status),
                ).fetchone()["id"])
            review_id = conn.execute(
                """INSERT INTO purchase_requests
                   (telegram_user_id,telegram_message_id,catalog_product_id,product_name,
                    quantity,unit_price_idr,total_idr,status,created_at,proof_message_id,proof_received_at)
                   VALUES(%s,3,%s,'Expiry test',1,1000,1000,'PAYMENT_REVIEW',
                          now()-interval '31 minutes',30,now()-interval '30 minutes') RETURNING id""",
                (buyer_id, catalog_id),
            ).fetchone()["id"]
            paid_id = conn.execute(
                """INSERT INTO purchase_requests
                   (telegram_user_id,telegram_message_id,catalog_product_id,product_name,
                    quantity,unit_price_idr,total_idr,status,created_at,paid_at,payment_reference)
                   VALUES(%s,4,%s,'Expiry test',1,1000,1000,'PAID',
                          now()-interval '31 minutes',now(),%s) RETURNING id""",
                (buyer_id, catalog_id, "TEST-" + uuid4().hex),
            ).fetchone()["id"]
            recent_id = conn.execute(
                """INSERT INTO purchase_requests
                   (telegram_user_id,telegram_message_id,catalog_product_id,product_name,
                    quantity,unit_price_idr,total_idr,status)
                   VALUES(%s,5,%s,'Expiry test',1,1000,1000,'WAITING_PAYMENT') RETURNING id""",
                (buyer_id, catalog_id),
            ).fetchone()["id"]
            with patch("app.bot.main.psycopg.connect", return_value=nullcontext(conn)):
                self.assertIsNone(save_payment_proof("unused", expired[0], buyer_id, 10,
                                                      "image/jpeg", b"\xff\xd8\xffproof"))
            with patch("app.main.db", return_value=nullcontext(conn)):
                with self.assertRaises(HTTPException) as late:
                    confirm_qris_payment(expired[0], PaymentConfirmationIn(
                        payment_reference="TEST-" + uuid4().hex))
            self.assertEqual(late.exception.status_code, 409)
            with patch("app.purchase_expiry.psycopg.connect", return_value=nullcontext(conn)):
                self.assertGreaterEqual(expire_purchase_requests("unused"), 2)
                self.assertEqual(expire_purchase_requests("unused"), 0)
            remaining = {row["id"] for row in conn.execute(
                "SELECT id FROM purchase_requests WHERE telegram_user_id=%s", (buyer_id,)
            ).fetchall()}
            self.assertEqual(remaining, {review_id, paid_id, recent_id})
            self.assertEqual(conn.execute(
                "SELECT last_stock FROM source_products WHERE id=%s", (source_id,)
            ).fetchone()["last_stock"], 10)
        finally:
            conn.rollback()
            conn.close()

    def test_qris_image_and_paid_history_require_admin_confirmation(self):
        from app.main import (PaymentConfirmationIn, QrisImageIn,
                              confirm_qris_payment, purchase_request, purchase_requests,
                              qris_image, qris_status, sales, upload_qris,
                              FulfillmentIn, PaymentRejectionIn, approve_and_deliver,
                              purchase_proof, reject_payment, correct_delivery,
                              cancel_purchase_request)
        from app.bot.main import (approve_payment_proof, buyer_request_text,
                                  get_fulfillment_request,
                                  mark_request_fulfilled, record_purchase_request,
                                  save_payment_proof, StockUnavailableError)

        conn = psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)
        key_patch = patch.dict(os.environ, {"DELIVERY_ENCRYPTION_KEY": "test-delivery-key-for-integration"})
        key_patch.start()
        self.addCleanup(key_patch.stop)
        try:
            supplier_id = conn.execute(
                "INSERT INTO suppliers(telegram_peer_id,display_name,permission_confirmed,enabled) VALUES(%s,'QRIS test',true,true) RETURNING id",
                (uuid4().int % 10**15,),
            ).fetchone()["id"]
            product_id = conn.execute(
                """INSERT INTO source_products(supplier_id,source_key,source_name)
                   VALUES(%s,%s,'GPT QRIS test') RETURNING id""",
                (supplier_id, "test-" + uuid4().hex),
            ).fetchone()["id"]
            conn.execute(
                """UPDATE source_products SET last_stock=100,supplier_stock=100,
                          availability='AVAILABLE',last_verified_at=now(),last_cost_idr=5100
                   WHERE id=%s""", (product_id,),
            )
            catalog_id = conn.execute(
                """INSERT INTO catalog_products(source_product_id,display_name)
                   VALUES(%s,'GPT QRIS test') RETURNING id""", (product_id,),
            ).fetchone()["id"]
            conn.execute(
                """UPDATE catalog_products SET approval_status='APPROVED',approval_ref='test',
                          enabled=true,display_price_idr=15100 WHERE id=%s""", (catalog_id,),
            )
            buyer_id = uuid4().int % 10**15
            request_id = conn.execute(
                """INSERT INTO purchase_requests
                     (telegram_user_id,telegram_message_id,catalog_product_id,
                      product_name,quantity,unit_price_idr,total_idr,status)
                   VALUES(%s,1,%s,'GPT QRIS test',2,15100,30200,'WAITING_PAYMENT')
                   RETURNING id""", (buyer_id, catalog_id),
            ).fetchone()["id"]
            product = {"catalog_id": catalog_id, "display_name": "GPT QRIS test",
                       "display_price_idr": 15100}
            with patch("app.bot.main.psycopg.connect", return_value=nullcontext(conn)):
                first = record_purchase_request("unused", buyer_id, 2, product, 2)
                retried = record_purchase_request("unused", buyer_id, 2, product, 2)
                quick = record_purchase_request("unused", buyer_id, -43, product, 13)
                with self.assertRaises(StockUnavailableError):
                    record_purchase_request("unused", buyer_id, -44, product, 99)
            self.assertTrue(first["created"])
            self.assertFalse(retried["created"])
            self.assertEqual(first["id"], retried["id"])
            self.assertEqual((quick["quantity"], quick["unit_price_idr"], quick["total_idr"]),
                             (13, 15100, 196300))
            self.assertEqual(conn.execute("SELECT last_stock FROM source_products WHERE id=%s",
                                          (product_id,)).fetchone()["last_stock"], 85)
            class RollbackConnection:
                def execute(self, sql, params=None):
                    if sql.startswith("SET TRANSACTION"):
                        return None
                    return conn.execute(sql, params)

            with patch("app.main.db", return_value=nullcontext(RollbackConnection())):
                cancelled = cancel_purchase_request(quick["id"])
                self.assertEqual(cancelled["status"], "CANCELLED")
                self.assertEqual(conn.execute("SELECT last_stock FROM source_products WHERE id=%s",
                                              (product_id,)).fetchone()["last_stock"], 98)
                with self.assertRaises(HTTPException) as duplicate_cancel:
                    cancel_purchase_request(quick["id"])
                self.assertEqual(duplicate_cancel.exception.status_code, 409)
                with self.assertRaises(HTTPException) as invalid:
                    upload_qris(QrisImageIn(media_type="image/png", image_base64="%%%"))
                self.assertEqual(invalid.exception.status_code, 422)
                image = b"\xff\xd8\xff" + b"x" * 100
                status = upload_qris(QrisImageIn(
                    media_type="image/jpeg", image_base64=base64.b64encode(image).decode()))
                self.assertTrue(status["configured"])
                self.assertTrue(qris_status()["configured"])
                self.assertEqual(qris_image().body, image)
                self.assertFalse(any(item["order_no"] == str(request_id)
                                     for item in sales(1, 50)["items"]))
                paid = confirm_qris_payment(request_id, PaymentConfirmationIn(
                    payment_reference="TEST-" + uuid4().hex))
                self.assertEqual(paid["status"], "PAID")
                self.assertEqual(paid["total_idr"], 30200)
                sale = next(item for item in sales(1, 50)["items"]
                            if item["order_no"] == str(request_id))
                self.assertEqual((sale["quantity"], sale["total"], sale["currency"]),
                                 (2, 30200, "IDR"))
                self.assertIsNone(sale["proof_received_at"])
                self.assertIsNone(sale["approved_by_admin_id"])
                self.assertIsNone(sale["fulfilled_at"])
                with self.assertRaises(HTTPException) as repeated:
                    confirm_qris_payment(request_id, PaymentConfirmationIn(
                        payment_reference="TEST-" + uuid4().hex))
                self.assertEqual(repeated.exception.status_code, 409)

            bot_request_id = conn.execute(
                """INSERT INTO purchase_requests
                     (telegram_user_id,telegram_message_id,catalog_product_id,
                      product_name,quantity,unit_price_idr,total_idr,status)
                   VALUES(%s,3,%s,'GPT QRIS test',2,15100,30200,'WAITING_PAYMENT')
                   RETURNING id""", (buyer_id, catalog_id),
            ).fetchone()["id"]
            with patch("app.bot.main.psycopg.connect", return_value=nullcontext(conn)):
                self.assertIsNone(save_payment_proof("unused", bot_request_id, buyer_id + 1, 10,
                                                      "image/jpeg", b"\xff\xd8\xffproof"))
                proof = save_payment_proof("unused", bot_request_id, buyer_id, 10,
                                           "image/jpeg", b"\xff\xd8\xffproof")
                self.assertEqual(proof["quantity"], 2)
                with patch("app.main.db", return_value=nullcontext(RollbackConnection())):
                    review = next(item for item in purchase_requests(1, 50)["items"]
                                  if item["id"] == str(bot_request_id))
                self.assertEqual(review["status"], "PAYMENT_REVIEW")
                self.assertIsNotNone(review["proof_received_at"])
                self.assertIsNone(review["approved_by_admin_id"])
                self.assertIsNone(review["fulfilled_at"])
                with patch("app.main.db", return_value=nullcontext(RollbackConnection())):
                    detail = purchase_request(bot_request_id)
                self.assertEqual(detail["id"], review["id"])
                self.assertEqual(detail["product_name"], review["product_name"])
                self.assertEqual(detail["status"], "PAYMENT_REVIEW")
                with patch("app.main.db", return_value=nullcontext(RollbackConnection())):
                    with self.assertRaises(HTTPException) as missing_detail:
                        purchase_request(uuid4())
                self.assertEqual(missing_detail.exception.status_code, 404)
                with patch("app.main.db", return_value=nullcontext(RollbackConnection())):
                    with self.assertRaises(HTTPException) as manual_approval:
                        confirm_qris_payment(bot_request_id, PaymentConfirmationIn(
                            payment_reference="TEST-" + uuid4().hex))
                self.assertEqual(manual_approval.exception.status_code, 409)
                self.assertIsNone(approve_payment_proof("unused", bot_request_id, 11, 99))
                accepted = approve_payment_proof("unused", bot_request_id, 10, 99)
                self.assertEqual(accepted["telegram_user_id"], buyer_id)
                with patch("app.main.db", return_value=nullcontext(RollbackConnection())):
                    approved = next(item for item in purchase_requests(1, 50)["items"]
                                    if item["id"] == str(bot_request_id))
                self.assertEqual(approved["status"], "PAID")
                self.assertEqual(approved["approved_by_admin_id"], 99)
                self.assertIsNotNone(approved["paid_at"])
                self.assertIsNone(approved["fulfilled_at"])
                self.assertIsNone(approve_payment_proof("unused", bot_request_id, 10, 99))
                self.assertFalse(mark_request_fulfilled("unused", bot_request_id, 98, 20))
                self.assertTrue(mark_request_fulfilled("unused", bot_request_id, 99, 20))
                self.assertFalse(mark_request_fulfilled("unused", bot_request_id, 99, 20))
                self.assertIsNotNone(get_fulfillment_request("unused", bot_request_id)["fulfilled_at"])
                with patch("app.main.db", return_value=nullcontext(RollbackConnection())):
                    fulfilled = next(item for item in purchase_requests(1, 50)["items"]
                                     if item["id"] == str(bot_request_id))
                    delivered_sale = next(item for item in sales(1, 50)["items"]
                                          if item["order_no"] == str(bot_request_id))
                self.assertIsNotNone(fulfilled["fulfilled_at"])
                self.assertEqual(delivered_sale["fulfilled_at"], fulfilled["fulfilled_at"])
                history = buyer_request_text("unused", buyer_id)
                self.assertIn("Detail terkirim", history)
                self.assertIn("Lunas, menunggu detail", history)
            stored = conn.execute(
                """SELECT status,payment_reference,proof_message_id,approved_by_admin_id,
                          fulfillment_message_id FROM purchase_requests WHERE id=%s""",
                (bot_request_id,),
            ).fetchone()
            self.assertEqual(stored["status"], "PAID")
            self.assertEqual(stored["payment_reference"], "TG-ACC-" + str(bot_request_id))
            self.assertEqual((stored["proof_message_id"], stored["approved_by_admin_id"],
                              stored["fulfillment_message_id"]), (10, 99, 20))

            dashboard_id = conn.execute(
                """INSERT INTO purchase_requests
                     (telegram_user_id,telegram_message_id,catalog_product_id,
                      product_name,quantity,unit_price_idr,total_idr,status)
                   VALUES(%s,4,%s,'GPT QRIS test',2,15100,30200,'WAITING_PAYMENT')
                   RETURNING id""", (buyer_id, catalog_id),
            ).fetchone()["id"]
            proof_bytes = b"\xff\xd8\xffdashboard proof"
            with patch("app.bot.main.psycopg.connect", return_value=nullcontext(conn)):
                save_payment_proof("unused", dashboard_id, buyer_id, 40,
                                   "image/jpeg", proof_bytes)
            with patch("app.main.db", return_value=nullcontext(RollbackConnection())), \
                 patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test:token"}), \
                 patch("app.main.BotAPI") as bot:
                self.assertEqual(purchase_proof(dashboard_id).body, proof_bytes)
                telegram_sent_at = int(datetime(2027, 1, 1, 13, 21, tzinfo=timezone.utc).timestamp())
                bot.return_value.call.return_value = {"message_id": 77, "date": telegram_sent_at}
                delivered = approve_and_deliver(dashboard_id, FulfillmentIn(
                    credentials="Akses dua unit\nUnit 1: A\nUnit 2: B"))
                self.assertTrue(delivered["delivered"])
                self.assertEqual(bot.return_value.call.call_args.args[1]["chat_id"], buyer_id)
                self.assertIn("Unit 2: B", bot.return_value.call.call_args.args[1]["text"])
                self.assertTrue(bot.return_value.call.call_args.args[1]["protect_content"])
                self.assertIn("Deskripsi dan kredensial:\nAkses dua unit\nUnit 1: A\nUnit 2: B",
                              bot.return_value.call.call_args.args[1]["text"])
                with self.assertRaises(HTTPException) as duplicate:
                    approve_and_deliver(dashboard_id, FulfillmentIn(credentials="again"))
                self.assertEqual(duplicate.exception.status_code, 409)
                self.assertEqual(bot.return_value.call.call_count, 1)
                dashboard_row = conn.execute(
                    "SELECT status,fulfillment_message_id FROM purchase_requests WHERE id=%s",
                    (dashboard_id,),
                ).fetchone()
                self.assertEqual(dashboard_row["status"], "PAID")
                self.assertEqual(dashboard_row["fulfillment_message_id"], 77)
                logged = purchase_request(dashboard_id)
                self.assertEqual(logged["latest_credentials"], "Akses dua unit\nUnit 1: A\nUnit 2: B")
                self.assertEqual(len(logged["delivery_events"]), 1)
                self.assertEqual(logged["delivery_events"][0]["recipient_telegram_id"], buyer_id)
                self.assertEqual(logged["delivery_events"][0]["telegram_message_id"], 77)
                self.assertEqual(datetime.fromisoformat(logged["delivery_events"][0]["sent_at"]).timestamp(),
                                 telegram_sent_at)
                bot.return_value.call.return_value = {"message_id": 79}
                correction = correct_delivery(dashboard_id, FulfillmentIn(credentials="Unit 1: fixed"))
                self.assertEqual(correction["revision"], 2)
                revised = purchase_request(dashboard_id)
                self.assertEqual(revised["latest_credentials"], "Unit 1: fixed")
                self.assertEqual([e["telegram_message_id"] for e in revised["delivery_events"]], [77, 79])
                self.assertIn("Koreksi detail pembelian", revised["delivery_events"][1]["message"])
                with self.assertRaises(HTTPException) as same_correction:
                    correct_delivery(dashboard_id, FulfillmentIn(credentials="Unit 1: fixed"))
                self.assertEqual(same_correction.exception.status_code, 409)
                self.assertEqual(bot.return_value.call.call_count, 2)

            rejected_id = conn.execute(
                """INSERT INTO purchase_requests
                     (telegram_user_id,telegram_message_id,catalog_product_id,
                      product_name,quantity,unit_price_idr,total_idr,status)
                   VALUES(%s,5,%s,'GPT QRIS test',1,15100,15100,'WAITING_PAYMENT')
                   RETURNING id""", (buyer_id, catalog_id),
            ).fetchone()["id"]
            with patch("app.bot.main.psycopg.connect", return_value=nullcontext(conn)):
                save_payment_proof("unused", rejected_id, buyer_id, 50,
                                   "image/jpeg", proof_bytes)
            with patch("app.main.db", return_value=nullcontext(RollbackConnection())), \
                 patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "test:token"}), \
                 patch("app.main.BotAPI") as bot:
                bot.return_value.call.return_value = {"message_id": 78}
                rejected = reject_payment(rejected_id, PaymentRejectionIn(
                    reason="Nominal tidak sesuai"))
                self.assertEqual(rejected["status"], "REJECTED")
                self.assertEqual(bot.return_value.call.call_args.args[1]["chat_id"], buyer_id)
                self.assertIn("Nominal tidak sesuai", bot.return_value.call.call_args.args[1]["text"])
                with self.assertRaises(HTTPException) as duplicate:
                    reject_payment(rejected_id, PaymentRejectionIn(reason="Lagi"))
                self.assertEqual(duplicate.exception.status_code, 409)
                self.assertEqual(bot.return_value.call.call_count, 1)
            with patch("app.bot.main.psycopg.connect", return_value=nullcontext(conn)):
                resubmitted = save_payment_proof("unused", rejected_id, buyer_id, 51,
                                                 "image/jpeg", proof_bytes)
            self.assertIsNotNone(resubmitted)
            reset = conn.execute(
                "SELECT status,rejected_at,rejection_reason FROM purchase_requests WHERE id=%s",
                (rejected_id,),
            ).fetchone()
            self.assertEqual(reset["status"], "PAYMENT_REVIEW")
            self.assertIsNone(reset["rejected_at"])
            self.assertIsNone(reset["rejection_reason"])
        finally:
            conn.rollback()
            conn.close()


if __name__ == "__main__":
    unittest.main()
