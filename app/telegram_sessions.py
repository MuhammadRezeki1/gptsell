"""Dashboard pairing and lifecycle for private Telegram user sessions."""
import asyncio
import base64
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID, uuid4

import qrcode
from qrcode.image.svg import SvgPathImage
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, SecretStr
from telethon import TelegramClient, errors
from telethon.sessions import StringSession
from app.collector.config import FORBIDDEN_MENU, view_only_menu_match
from app.parser import eligible_name, parse_detail

router = APIRouter(prefix="/v1/admin/telegram/sessions", tags=["telegram"])
ROOT = Path(os.getenv("TELEGRAM_SESSIONS_DIR", "/secure/sessions"))
_pending = {}
_lock = asyncio.Lock()


class NewSession(BaseModel):
    label: str = Field(min_length=2, max_length=80)


class EditSession(BaseModel):
    label: str | None = Field(default=None, min_length=2, max_length=80)
    active: bool | None = None


class ConfirmSession(BaseModel):
    owner_id: int = Field(gt=0)


class PasswordIn(BaseModel):
    password: SecretStr


class SupplierCheckIn(BaseModel):
    username: str = Field(pattern=r"^@?[A-Za-z0-9_]{5,32}$")


def _config():
    raw_id = os.getenv("TELEGRAM_API_ID", "").strip()
    api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
    if not raw_id.isdecimal() or int(raw_id) <= 0 or len(api_hash) != 32 or any(c not in "0123456789abcdefABCDEF" for c in api_hash):
        raise HTTPException(503, "Telegram API ID/hash belum dikonfigurasi dengan benar")
    return int(raw_id), api_hash


def _path(session_id: UUID, suffix: str) -> Path:
    return ROOT / f"{session_id}.{suffix}"


def _read(session_id: UUID):
    try:
        return json.loads(_path(session_id, "json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise HTTPException(404, "Sesi tidak ditemukan") from None


def _write(path: Path, data: str):
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(ROOT, 0o700)
    temporary = ROOT / f".{uuid4().hex}.tmp"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _save_meta(data):
    _write(_path(UUID(data["id"]), "json"), json.dumps(data, separators=(",", ":")))


def _list_saved():
    if not ROOT.exists():
        return []
    result = []
    for path in ROOT.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if _path(UUID(data["id"]), "session").is_file():
                result.append(data)
        except (ValueError, KeyError, OSError):
            continue
    return sorted(result, key=lambda item: item["created_at"], reverse=True)


def _qr_image(url: str) -> str:
    markup = qrcode.make(url, image_factory=SvgPathImage, border=3).to_string()
    return "data:image/svg+xml;base64," + base64.b64encode(markup).decode("ascii")


def _public_pending(item):
    result = {
        "id": item["id"], "label": item["label"], "status": item["status"],
        "created_at": item["created_at"], "owner_id": item.get("owner_id"),
        "username": item.get("username"), "active": False,
    }
    if item["status"] == "scanning":
        result["qr_image"] = _qr_image(item["qr"].url)
    return result


async def _wait_for_scan(item):
    client = item["client"]
    try:
        for _ in range(5):
            try:
                await item["qr"].wait(timeout=60)
                break
            except asyncio.TimeoutError:
                if item["status"] != "scanning":
                    return
                await item["qr"].recreate()
        else:
            item["status"] = "expired"
            return
        if item["status"] != "scanning":
            return
        me = await client.get_me()
        if not me:
            raise RuntimeError("Identitas akun Telegram tidak tersedia")
        expected = os.getenv("TELEGRAM_EXPECTED_OWNER_ID", "").strip()
        if expected and (not expected.isdecimal() or me.id != int(expected)):
            item["status"] = "owner_mismatch"
            await client.log_out()
            return
        item["owner_id"] = me.id
        item["username"] = me.username
        item["status"] = "awaiting_confirmation"
    except errors.SessionPasswordNeededError:
        item["status"] = "password_required"
    except asyncio.CancelledError:
        raise
    except Exception:
        item["status"] = "failed"
    finally:
        if item["status"] not in {"awaiting_confirmation", "password_required"}:
            await client.disconnect()


@router.get("")
async def list_sessions():
    return _list_saved() + [_public_pending(item) for item in _pending.values()]


@router.post("", status_code=201)
async def create_session(body: NewSession):
    api_id, api_hash = _config()
    async with _lock:
        if _pending:
            raise HTTPException(409, "Selesaikan atau batalkan pairing yang sedang berjalan")
        session_id = str(uuid4())
        client = TelegramClient(StringSession(), api_id, api_hash, flood_sleep_threshold=0, receive_updates=False)
        try:
            await client.connect()
            qr = await client.qr_login()
        except Exception:
            await client.disconnect()
            raise HTTPException(503, "Gagal terhubung ke Telegram untuk membuat QR") from None
        item = {
            "id": session_id, "label": body.label.strip(), "status": "scanning",
            "created_at": datetime.now(timezone.utc).isoformat(), "client": client,
            "qr": qr,
        }
        _pending[session_id] = item
        item["task"] = asyncio.create_task(_wait_for_scan(item))
        return _public_pending(item)


@router.get("/{session_id}")
async def get_session(session_id: UUID):
    item = _pending.get(str(session_id))
    return _public_pending(item) if item else _read(session_id)


@router.post("/{session_id}/password")
async def submit_password(session_id: UUID, body: PasswordIn):
    item = _pending.get(str(session_id))
    if not item or item["status"] != "password_required":
        raise HTTPException(409, "Sesi tidak sedang menunggu password 2FA")
    try:
        await item["client"].sign_in(password=body.password.get_secret_value())
        me = await item["client"].get_me()
    except errors.PasswordHashInvalidError:
        raise HTTPException(422, "Password 2FA salah") from None
    except Exception:
        raise HTTPException(503, "Verifikasi 2FA gagal") from None
    if not me:
        raise HTTPException(503, "Identitas akun Telegram tidak tersedia")
    expected = os.getenv("TELEGRAM_EXPECTED_OWNER_ID", "").strip()
    if expected and (not expected.isdecimal() or me.id != int(expected)):
        await item["client"].log_out()
        item["status"] = "owner_mismatch"
        raise HTTPException(409, "ID akun tidak sesuai dengan TELEGRAM_EXPECTED_OWNER_ID")
    item["owner_id"] = me.id
    item["username"] = me.username
    item["status"] = "awaiting_confirmation"
    return _public_pending(item)


@router.post("/{session_id}/confirm")
async def confirm_session(session_id: UUID, body: ConfirmSession):
    async with _lock:
        item = _pending.get(str(session_id))
        if not item or item["status"] != "awaiting_confirmation":
            raise HTTPException(409, "Sesi belum siap dikonfirmasi")
        if body.owner_id != item["owner_id"]:
            raise HTTPException(422, "ID akun tidak cocok")
        saved = _list_saved()
        meta = {
            "id": item["id"], "label": item["label"], "owner_id": item["owner_id"],
            "username": item["username"], "status": "connected",
            "active": not any(row["active"] for row in saved),
            "created_at": item["created_at"],
        }
        try:
            _write(_path(session_id, "session"), item["client"].session.save())
            _save_meta(meta)
        except OSError:
            _path(session_id, "session").unlink(missing_ok=True)
            raise HTTPException(503, "Gagal menyimpan sesi Telegram") from None
        finally:
            await item["client"].disconnect()
        del _pending[str(session_id)]
        return meta


@router.patch("/{session_id}")
async def edit_session(session_id: UUID, body: EditSession):
    async with _lock:
        meta = _read(session_id)
        if body.label is None and body.active is None:
            raise HTTPException(422, "Tidak ada perubahan")
        if body.label is not None:
            meta["label"] = body.label.strip()
        if body.active is True and not meta["active"]:
            api_id, api_hash = _config()
            secret = _path(session_id, "session").read_text(encoding="utf-8")
            client = TelegramClient(StringSession(secret), api_id, api_hash, flood_sleep_threshold=0, receive_updates=False)
            try:
                await client.connect()
                if not await client.is_user_authorized():
                    raise HTTPException(409, "Sesi sudah tidak sah; hubungkan ulang")
                me = await client.get_me()
                if not me or me.id != meta["owner_id"]:
                    raise HTTPException(409, "Identitas akun sesi berubah")
            except HTTPException:
                raise
            except Exception:
                raise HTTPException(503, "Tidak dapat memvalidasi sesi Telegram") from None
            finally:
                await client.disconnect()
            for other in _list_saved():
                if other["active"]:
                    other["active"] = False
                    _save_meta(other)
            meta["active"] = True
        elif body.active is False:
            meta["active"] = False
        _save_meta(meta)
        return meta


@router.delete("/{session_id}", status_code=204)
async def delete_session(session_id: UUID):
    async with _lock:
        item = _pending.get(str(session_id))
        if item:
            previous_status = item["status"]
            item["status"] = "cancelled"
            item["task"].cancel()
            try:
                await item["task"]
            except asyncio.CancelledError:
                pass
            try:
                if previous_status in {"awaiting_confirmation", "revocation_failed"} and not item["client"].is_connected():
                    await item["client"].connect()
                if item["client"].is_connected() and await item["client"].is_user_authorized():
                    await item["client"].log_out()
            except Exception:
                item["status"] = "revocation_failed"
                raise HTTPException(503, "Gagal mencabut pairing Telegram; coba lagi") from None
            await item["client"].disconnect()
            del _pending[str(session_id)]
            return
        _read(session_id)
        api_id, api_hash = _config()
        secret = _path(session_id, "session").read_text(encoding="utf-8")
        client = TelegramClient(StringSession(secret), api_id, api_hash, flood_sleep_threshold=0, receive_updates=False)
        try:
            await client.connect()
            if await client.is_user_authorized() and not await client.log_out():
                raise HTTPException(503, "Telegram belum mengonfirmasi pencabutan sesi")
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(503, "Pencabutan sesi Telegram gagal; coba lagi") from None
        finally:
            await client.disconnect()
        _path(session_id, "session").unlink(missing_ok=True)
        _path(session_id, "json").unlink(missing_ok=True)


@router.post("/{session_id}/supplier-check")
async def supplier_check(session_id: UUID, body: SupplierCheckIn):
    """Passive identity/menu check: no messages sent and no buttons clicked."""
    meta = _read(session_id)
    if not meta["active"]:
        raise HTTPException(409, "Jadikan sesi ini aktif terlebih dahulu")
    if os.getenv("SUPPLIER_PERMISSION_CONFIRMED", "false").lower() != "true":
        raise HTTPException(403, "Izin pemilik supplier belum dikonfirmasi")
    raw_peer = os.getenv("TELEGRAM_SUPPLIER_PEER_ID", "").strip()
    if not raw_peer.isdecimal():
        raise HTTPException(503, "Peer ID supplier belum dikonfigurasi")
    api_id, api_hash = _config()
    secret = _path(session_id, "session").read_text(encoding="utf-8")
    client = TelegramClient(StringSession(secret), api_id, api_hash, flood_sleep_threshold=0, receive_updates=False)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise HTTPException(409, "Sesi Telegram sudah tidak sah")
        me = await client.get_me()
        if not me or me.id != meta["owner_id"]:
            raise HTTPException(409, "Identitas akun sesi berubah")
        entity = await client.get_entity("@" + body.username.lstrip("@"))
        if entity.id != int(raw_peer) or not getattr(entity, "bot", False):
            raise HTTPException(409, "Username bot tidak cocok dengan peer ID supplier")
        messages = await client.get_messages(entity, limit=5)
        labels = [button.text for message in messages if not message.out and message.buttons
                  for row in message.buttons for button in row]
        allowed = [value.strip() for value in os.getenv("TELEGRAM_ALLOWED_MENU_LABELS", "").split(",") if value.strip()]
        observations = []
        for message in messages:
            message_text = getattr(message, "message", None)
            if message.out or not message_text:
                continue
            parsed = parse_detail(message_text)
            if not parsed.valid or (parsed.quantity is None and parsed.price_idr is None and parsed.price_usd is None):
                continue
            names = [line.strip()[:120] for line in message_text.splitlines()
                     if len(line.strip()) <= 120 and eligible_name(line.strip())]
            observations.append({
                "source_message_id": message.id,
                "name_candidates": names[:2],
                "quantity": parsed.quantity,
                "price_idr": parsed.price_idr,
                "price_usd": str(parsed.price_usd) if parsed.price_usd is not None else None,
                "availability": parsed.availability,
            })
        return {
            "verified_peer_id": entity.id,
            "verified_username": getattr(entity, "username", None),
            "incoming_messages": sum(not message.out for message in messages),
            "outgoing_messages": sum(message.out for message in messages),
            "observed_button_labels": list(dict.fromkeys(labels))[:40],
            "catalog_labels_seen": [label for label in labels if any(view_only_menu_match(label, item) for item in allowed)],
            "gpt_detail_candidates": [label for label in labels if eligible_name(label) and not FORBIDDEN_MENU.search(label)],
            "observation_previews": observations,
            "messages_read": len(messages),
            "buttons_clicked": 0,
            "messages_sent": 0,
        }
    except HTTPException:
        raise
    except errors.FloodWaitError as exc:
        raise HTTPException(429, f"Telegram meminta jeda {exc.seconds} detik") from None
    except Exception:
        raise HTTPException(503, "Pemeriksaan supplier gagal") from None
    finally:
        await client.disconnect()
