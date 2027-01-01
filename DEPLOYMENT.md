# Implementation & deployment guide (planned repository)

## Current runnable monitor

The monitor-only implementation now exists in this repository. From PowerShell, run `scripts/init-local.ps1`, then `docker compose up -d --build`. The local Nginx endpoint is `http://localhost:8097`; credentials are generated in ignored `.admin-credentials`. The database schema is applied automatically by PostgreSQL only when its Docker volume is first created. Dashboard menu **Telegram sessions** performs QR pairing, 2FA, account-ID confirmation, session CRUD, and a passive supplier identity/menu check. The dashboard has no demo seed endpoint or synthetic rows; a compact icon in the sidebar header collapses it to an icon rail. The `telegram` profile runs a singleton collector every 300 seconds after `SYNC_ENABLED=true`, owner ID, supplier identity, permission, and view-only labels are configured; use `docker compose --profile telegram up -d --build collector`. The `bot` profile replies to customer `/start` after `TELEGRAM_BOT_TOKEN` is added to the local `.env` and `docker compose --profile bot up -d --build bot` is run. Set `ADMIN_TELEGRAM_IDS` to the admin's numeric Telegram ID: `/preview` and `/stock` in that private chat show fresh supplier observations, including `PENDING` products. Public `/catalog` only shows approved, enabled, fresh products; it updates from the database when a command arrives. Customer orders and payments remain inactive. The static dashboard is in `public/` and can be packaged as `stockhub-public.zip`.

The local endpoint binds only to loopback. For an internet deployment, supply a real domain and TLS certificate, place the auth gateway behind HTTPS, configure backups and restore checks, and follow the release gates in `TEST_PLAN.md`. Never publish `.env`, `.htpasswd`, `.admin-credentials`, database volume, or Telegram session.

The admin API requires `ADMIN_API_TOKEN` in addition to Nginx Basic Auth. Run `scripts/init-local.ps1` once on an existing installation to add a random token to the ignored `.env`, then recreate `api`, `nginx`, and `collector`. Nginx renders `nginx/default.conf.template` at startup and injects the token into proxied admin requests. The collector sends the same token for its internal supplier import. Do not expose the API container port directly. The bot limits bursts per Telegram user, and buyer credential messages use Telegram's protected-content option.

Existing PostgreSQL volumes require the one-time migration below before rebuilding the API. Fresh volumes already use the updated `DATABASE.sql`.

For dashboard payment review and automatic buyer delivery, apply `migrations/007_dashboard_payment_fulfillment.sql` after migrations 004–006. Apply `migrations/008_payment_rejection.sql` for rejection and resubmission, then rebuild both `api` and `bot`. The API needs the same `TELEGRAM_BOT_TOKEN` as the bot. Back up the database before applying the migration.

```powershell
Get-Content -Raw migrations/002_descriptions_and_idr_pricing.sql | docker compose exec -T db psql -U stockhub -d stockhub -v ON_ERROR_STOP=1
Get-Content -Raw migrations/003_preserve_catalog_intent_on_restock.sql | docker compose exec -T db psql -U stockhub -d stockhub -v ON_ERROR_STOP=1
Get-Content -Raw migrations/004_purchase_requests.sql | docker compose exec -T db psql -U stockhub -d stockhub -v ON_ERROR_STOP=1
Get-Content -Raw migrations/005_qris_checkout.sql | docker compose exec -T db psql -U stockhub -d stockhub -v ON_ERROR_STOP=1
Get-Content -Raw migrations/006_bot_proof_fulfillment.sql | docker compose exec -T db psql -U stockhub -d stockhub -v ON_ERROR_STOP=1
Get-Content -Raw migrations/007_dashboard_payment_fulfillment.sql | docker compose exec -T db psql -U stockhub -d stockhub -v ON_ERROR_STOP=1
Get-Content -Raw migrations/008_payment_rejection.sql | docker compose exec -T db psql -U stockhub -d stockhub -v ON_ERROR_STOP=1
docker compose --profile telegram --profile bot up -d --build api collector bot
```

The collector reads the `Details` section from each verified GPT detail view. When the supplier gives no description, the dashboard says so rather than inventing one. The IDR sale price is calculated per unit as the latest verified supplier IDR price plus Rp10,000; USD-only or unpriced items have no IDR sale price. Supplier discount tiers do not change this fixed per-unit price. Inventory shows the source description and calculated price. Customer `/catalog` lists approved, enabled, fresh products, and `/product <number>` shows the full buyer-facing description and current IDR unit price. Supplier-only instructions such as “tap Redeem in this bot” are omitted from the buyer message. The buyer bot reads the same database on each command; orders and checkout remain inactive.

When the customer catalog has no approved products, `/catalog` in the configured admin's private chat shows a clearly labeled preview of monitored stock. The customer response remains empty until review and distribution approval are complete.

The collector opens current GPT product details every five minutes and updates stock, IDR price, and safe `Detail` or `Details` text in one database transaction. Description extraction stops before any line containing an apparent credential or authorization header. On restock, an AVAILABLE detail with no usable description clears the previous description, so stale text cannot remain visible. A Sold Out detail without a description keeps its last known description and timestamp. Reviewed `enabled` status remains set through Sold Out and missing-price observations; the buyer bot still hides products until fresh available stock and an IDR price return. The dashboard refreshes while visible every minute, including the stock, price, and description of an open product detail. The buyer bot reads current database values on each product request.

The collector respects Telegram `FloodWaitError` by delaying the next poll for at least the required wait period while retaining the normal minimum five-minute interval.

## Buyer bot product cards

Product lists use six items per Telegram page. Previous and Next edit the same list message; each product button retains its stable source key. The dashboard Inventory uses server-side pages of ten items and a debounced name search. The Overview product table uses five items per page, and Sync history uses ten runs per page. Each table has an accessible page navigator. `GET /v1/admin/products` and `GET /v1/admin/sync/runs` return page metadata and clamp a page beyond the current last page after data changes.

The buyer bot has an inline menu for GPT catalog, stock, and help. Catalog and stock messages show numbered full product names; the matching inline buttons use short, distinct labels so mobile Telegram clients do not truncate long variants. Neither list shows quantities or prices. Each button is tied to a stable supplier product key. Selecting a buyer row rechecks approval, supplier permission, stock freshness, and the current IDR price before sending its product card. The detail card shows the current product name, unit price, stock, update time (WIB), and supplier description; instructions specific to the supplier bot are removed. The admin's `/stock` and `/preview` lists may show `PENDING` or Sold Out products in an explicitly labeled private preview. Detail screens have QRIS (coming soon), Cancel, Back, and Menu buttons. QRIS only displays an unavailable notice; Cancel closes the flow without creating an order or charge. Sold Out preview details have no QRIS button. No purchase, payment, quantity, or redemption action is active.

Six GPTSellerZ product illustrations for the six currently monitored variants are bundled in `app/bot/product_images/`. Each PNG is named after its `source_key`; new variants need a matching approved illustration before they can have an image card. A product without a matching file still has its text detail. After changing these assets or bot code, run `docker compose --profile bot up -d --build bot`. Products still marked `PENDING` remain visible only in the admin preview until their distribution reference and approval are recorded in Inventory.

The collector service forwards `TELEGRAM_PRODUCTS_MENU_TEXT` from `.env`. This is the previously verified read-only Products reply label. It lets the worker reopen the supplier catalog even when the original reply keyboard message is no longer among recent messages. Keep the label within `TELEGRAM_ALLOWED_MENU_LABELS`; the collector still refuses purchase, quantity, redemption, and payment actions.

For supplier API variants, include the exact `API Key ChatGPT` category in `TELEGRAM_ALLOWED_MENU_LABELS`. The collector opens that category and its product detail buttons to read stock, IDR price, and safe description. It retries a rejected detail button once using a fresh category page; a variant that still cannot be verified is skipped and any older row becomes stale. It never presses numeric quantity, Buy, custom quantity, or payment buttons. New API variants enter the dashboard as `PENDING`; an approved, enabled variant may appear in the buyer bot only while its stock and IDR price are fresh. QRIS remains a coming-soon notice. Sold Out variants show `Habis` in admin buttons and use text-only detail so a product illustration cannot suggest that stock is ready.

## Scope
The sections below describe the planned extensions beyond the runnable monitor and read-only bot described above.

## Repository plan
```text
stockhub/
  app/
    collector/  # client pairing, read-only menu adapter, parser
    inventory/  # snapshot/upsert, freshness, alerts
    bot/        # customer and admin handlers, invoice state
    orders/     # order service, state machine, reconciliation
    payments/   # stars adapter, provider events
    api/        # FastAPI auth + admin routes
    workers/    # scheduler, outbox notifier
  dashboard/    # Next.js components/pages
  migrations/
  tests/
    fixtures/   # sanitized source menu text
    unit/
    integration/
  docs/
  docker-compose.yml
  Dockerfile
  .env.example
  .gitignore
```

## Step by step
1. Create private git repository, add docs, ignore .env, *.session*, logs, local QR artefacts, dumps; never commit secrets.
2. Create Python venv, install and pin telethon, aiogram, fastapi, uvicorn, sqlalchemy/asyncpg, alembic, APScheduler, pydantic-settings, pytest. Use package lockfile. Dashboard Next + Tailwind, typed API client.
3. Provision PostgreSQL staging, run reviewed migration equivalent to DATABASE.sql. Set app DB role with minimum privileges; database not public.
4. Build fake supplier fixtures + parser before live connection. Implement normalized observation contract and tests.
5. Build CLI pairing locally with own Telegram account. Authorize via QR only on a trusted host; verify identity, restrict session to collector service.
6. Configure peer ID/menu allowlist with written consent and run single pilot read-only. Review manual spot-check; stop on unsupported actions.
7. Add sync scheduling 300s, PG advisory lock, stale status, restock outbox. Poll for 24h with monitoring.
8. Build Admin API and auth provider RBAC; dashboard on data API; display empty and error states correctly.
9. Create customer bot with @BotFather, configure aiogram routing, query database for approved catalogue. Keep order and checkout flags disabled initially.
10. Implement manual stock confirmation flow and Stars test env, event idempotency and refund. Review allowed product distribution and platform compliance. Enable real checkout only on signoff.
11. Deploy separate containers: API, dashboard, collector singleton, customer bot singleton (polling), notifier/scheduler, DB managed or isolated. TLS for dashboard and payment webhook if used. Secrets via protected injection. Session on encrypted persistent volume mode 0600, not shared across workers.
12. Add nightly backup DB, test restore, log retention, metrics and alerts. No session file backup unless encrypted and necessary, revoke on incident. Health probes and restart policy.
13. Verify kill switch: pause collector independently; disable checkout on source risk, preserve status/refunds/support. Run TEST_PLAN before release.

## Example local commands (after code exists)
```bash
cp ENV.example .env
# fill local secrets privately, not in chat
docker compose up -d db
# run migration with developer's Alembic configuration
alembic upgrade head
pytest -q
python -m app.collector.pair
python -m app.collector.run --once
docker compose up -d
```
Pair command and --once are specified interfaces to implement; no preexisting code in this deliverable.
