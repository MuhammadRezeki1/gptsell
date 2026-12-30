"""Offline shape and readiness check. It never contacts Telegram or prints secrets."""
from app.collector.config import TelegramConfig


def main():
    try:
        config = TelegramConfig.from_env()
    except ValueError as exc:
        raise SystemExit(f"Telegram configuration invalid: {exc}") from None
    print("Telegram API credential format: valid")
    print(f"Supplier peer ID configured: {config.supplier_peer_id is not None}")
    print(f"Read-only menu labels configured: {len(config.allowed_menu_labels)}")
    print(f"Sync interval: {config.interval_seconds} seconds")
    blockers = config.sync_blockers()
    print(f"Automatic sync configuration gates clear: {not blockers}")
    print("Live authorization and supplier responses: not checked by this offline command")
    for blocker in blockers:
        print(f"- {blocker}")


if __name__ == "__main__":
    main()
