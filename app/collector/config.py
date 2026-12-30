"""Strict configuration for the optional Telegram client; never print the hash."""
import os
import re
import json
from dataclasses import dataclass
from pathlib import Path


FORBIDDEN_MENU = re.compile(r"\b(buy|purchase|order|pay(?:ment)?|invoice|redeem|quantity|checkout|otp|password|api\s*key)\b", re.I)
API_KEY_CATEGORY = "API Key ChatGPT"


def view_only_menu_match(observed: str, allowed: str) -> bool:
    """Match a known menu name despite decorative emoji, never payment actions."""
    if observed.strip().casefold() == allowed.strip().casefold() == API_KEY_CATEGORY.casefold():
        return True
    if FORBIDDEN_MENU.search(observed) or FORBIDDEN_MENU.search(allowed):
        return False
    observed_words = " ".join(re.findall(r"[a-z0-9]+", observed.casefold()))
    allowed_words = " ".join(re.findall(r"[a-z0-9]+", allowed.casefold()))
    return bool(allowed_words) and observed_words == allowed_words


def active_dashboard_session() -> Path | None:
    """Return the active dashboard credential file without exposing its contents."""
    root = Path(os.getenv("TELEGRAM_SESSIONS_DIR", "/secure/sessions"))
    if not root.is_dir():
        return None
    for metadata_path in root.glob("*.json"):
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            if metadata.get("active") is True and metadata.get("status") == "connected":
                session_id = metadata["id"]
                if not re.fullmatch(r"[0-9a-f-]{36}", session_id):
                    continue
                credential = root / f"{session_id}.session"
                if credential.is_file():
                    return credential
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def _integer(name: str, *, required: bool = False) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        if required:
            raise ValueError(f"{name} is required")
        return None
    if not raw.isdecimal() or int(raw) <= 0:
        raise ValueError(f"{name} must be a positive decimal integer")
    return int(raw)


def _flag(name: str) -> bool:
    raw = os.getenv(name, "false").strip().lower()
    if raw not in {"true", "false"}:
        raise ValueError(f"{name} must be true or false")
    return raw == "true"


@dataclass(frozen=True)
class TelegramConfig:
    api_id: int
    api_hash: str
    session_path: Path
    expected_owner_id: int | None
    supplier_peer_id: int | None
    supplier_username: str
    supplier_name: str
    allowed_menu_labels: tuple[str, ...]
    products_menu_text: str
    permission_confirmed: bool
    sync_enabled: bool
    interval_seconds: int

    @classmethod
    def from_env(cls) -> "TelegramConfig":
        api_id = _integer("TELEGRAM_API_ID", required=True)
        api_hash = os.getenv("TELEGRAM_API_HASH", "").strip()
        if not re.fullmatch(r"[0-9a-fA-F]{32}", api_hash):
            raise ValueError("TELEGRAM_API_HASH must be 32 hexadecimal characters")
        configured_session = os.getenv("TELEGRAM_COLLECTOR_SESSION_PATH", "").strip()
        session_path = Path(configured_session) if configured_session else Path.home() / ".stockhub" / "telegram.session"
        if not session_path.is_absolute():
            raise ValueError("TELEGRAM_COLLECTOR_SESSION_PATH must be absolute")
        labels = tuple(s.strip() for s in os.getenv("TELEGRAM_ALLOWED_MENU_LABELS", "").split(",") if s.strip())
        if len(labels) != len({s.casefold() for s in labels}) or any(
                FORBIDDEN_MENU.search(s) and s.casefold() != API_KEY_CATEGORY.casefold()
                for s in labels):
            raise ValueError("menu labels must be unique and view-only")
        products_menu_text = os.getenv("TELEGRAM_PRODUCTS_MENU_TEXT", "").strip()
        if products_menu_text and (not view_only_menu_match(products_menu_text, "Products")
                                   or not any(view_only_menu_match(label, "Products") for label in labels)):
            raise ValueError("TELEGRAM_PRODUCTS_MENU_TEXT must be an allowlisted Products label")
        interval = _integer("SYNC_INTERVAL_SECONDS") or 300
        if interval < 300:
            raise ValueError("SYNC_INTERVAL_SECONDS must be at least 300")
        username = os.getenv("TELEGRAM_SUPPLIER_USERNAME", "").strip().lstrip("@")
        if username and not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
            raise ValueError("TELEGRAM_SUPPLIER_USERNAME must be a Telegram username")
        return cls(
            api_id=api_id,
            api_hash=api_hash,
            session_path=session_path,
            expected_owner_id=_integer("TELEGRAM_EXPECTED_OWNER_ID"),
            supplier_peer_id=_integer("TELEGRAM_SUPPLIER_PEER_ID"),
            supplier_username=username,
            supplier_name=os.getenv("TELEGRAM_SUPPLIER_NAME", "").strip(),
            allowed_menu_labels=labels,
            products_menu_text=products_menu_text,
            permission_confirmed=_flag("SUPPLIER_PERMISSION_CONFIRMED"),
            sync_enabled=_flag("SYNC_ENABLED"),
            interval_seconds=interval,
        )

    def sync_blockers(self) -> list[str]:
        blockers = []
        if not self.session_path.exists() and active_dashboard_session() is None:
            blockers.append("Telegram session has not been paired")
        if self.expected_owner_id is None:
            blockers.append("expected owner ID is not configured")
        if self.supplier_peer_id is None:
            blockers.append("supplier peer ID is not configured")
        if not self.supplier_username:
            blockers.append("supplier username is not configured")
        if not self.permission_confirmed:
            blockers.append("supplier owner permission is not confirmed")
        if not self.allowed_menu_labels:
            blockers.append("view-only menu labels are not configured")
        if not self.sync_enabled:
            blockers.append("automatic sync is disabled")
        return blockers
