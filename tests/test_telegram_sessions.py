"""Offline lifecycle checks; no Telegram connection is made."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from app import telegram_sessions as service


class FakeQr:
    url = "tg://login?token=offline"

    async def wait(self, timeout=None):
        return None


class FakeClient:
    def __init__(self, session, api_id, api_hash, **kwargs):
        self.session = SimpleNamespace(save=lambda: "")
        self.connected = False
        self.authorized = True
        self.revoked = False

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.connected = False

    def is_connected(self):
        return self.connected

    async def qr_login(self):
        return FakeQr()

    async def get_me(self):
        return SimpleNamespace(id=123456, username="owner")

    async def is_user_authorized(self):
        return self.authorized

    async def log_out(self):
        self.revoked = True
        return True

    async def get_entity(self, username):
        assert username == "@supplier_bot"
        return SimpleNamespace(id=4242424242, bot=True, username="supplier_bot")

    async def get_messages(self, entity, limit=None):
        return [SimpleNamespace(id=42, out=False, message="ChatGPT Team\nStock: 15\nPrice: Rp235.000", buttons=[
            [SimpleNamespace(text="📋 Products"), SimpleNamespace(text="Buy")],
            [SimpleNamespace(text="ChatGPT Team")],
        ])]


class SessionLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.old_root = service.ROOT
        service.ROOT = self.root
        service._pending.clear()
        self.addCleanup(setattr, service, "ROOT", self.old_root)
        self.env = patch.dict(os.environ, {"TELEGRAM_API_ID": "12345", "TELEGRAM_API_HASH": "a" * 32, "TELEGRAM_EXPECTED_OWNER_ID": ""})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.client_patch = patch.object(service, "TelegramClient", FakeClient)
        self.client_patch.start()
        self.addCleanup(self.client_patch.stop)

    async def test_pair_confirm_edit_and_revoke(self):
        started = await service.create_session(service.NewSession(label="Admin utama"))
        session_id = UUID(started["id"])
        self.assertTrue(started["qr_image"].startswith("data:image/svg+xml;base64,"))
        await asyncio.sleep(0)
        pending = await service.get_session(session_id)
        self.assertEqual(pending["status"], "awaiting_confirmation")
        self.assertEqual(pending["owner_id"], 123456)
        saved = await service.confirm_session(session_id, service.ConfirmSession(owner_id=123456))
        self.assertTrue(saved["active"])
        self.assertEqual(len(await service.list_sessions()), 1)
        changed = await service.edit_session(session_id, service.EditSession(label="Kolektor", active=False))
        self.assertEqual(changed["label"], "Kolektor")
        self.assertFalse(changed["active"])
        changed = await service.edit_session(session_id, service.EditSession(active=True))
        self.assertTrue(changed["active"])
        with patch.dict(os.environ, {"SUPPLIER_PERMISSION_CONFIRMED": "true", "TELEGRAM_SUPPLIER_PEER_ID": "4242424242", "TELEGRAM_ALLOWED_MENU_LABELS": "Products"}):
            report = await service.supplier_check(session_id, service.SupplierCheckIn(username="@supplier_bot"))
        self.assertEqual(report["verified_peer_id"], 4242424242)
        self.assertEqual(report["catalog_labels_seen"], ["📋 Products"])
        self.assertEqual(report["gpt_detail_candidates"], ["ChatGPT Team"])
        self.assertEqual(report["observation_previews"][0]["quantity"], 15)
        self.assertEqual(report["observation_previews"][0]["price_idr"], 235000)
        self.assertEqual(report["buttons_clicked"], 0)
        await service.delete_session(session_id)
        self.assertEqual(await service.list_sessions(), [])
        self.assertFalse(service._path(session_id, "session").exists())

    async def test_wrong_owner_id_does_not_persist(self):
        started = await service.create_session(service.NewSession(label="Admin utama"))
        await asyncio.sleep(0)
        session_id = UUID(started["id"])
        with self.assertRaises(Exception):
            await service.confirm_session(session_id, service.ConfirmSession(owner_id=999))
        self.assertFalse(service._path(session_id, "session").exists())
        await service.delete_session(session_id)
