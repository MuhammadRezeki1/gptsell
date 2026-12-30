# Technical Specification — StockHub GPT

## 1. Architecture
Stack rekomendasi: Python 3.12, Telethon (client MTProto collector), aiogram (customer bot Bot API), FastAPI (dashboard/backend), PostgreSQL, Next.js/React dashboard, Tailwind CSS, scheduler 300s + PostgreSQL advisory lock, Docker Compose. Pin versi saat implementasi setelah uji kompatibilitas. Satu instance collector aktif per sesi. API internal bukan API supplier.

```mermaid
flowchart LR
  S[Bot supplier diizinkan] <--> C[Read-only collector / Telethon]
  C --> P[Parser dan validasi]
  P --> D[(PostgreSQL)]
  D --> W[FastAPI admin]
  W --> UI[Dashboard web]
  D --> B[Customer bot / aiogram]
  B --> U[Buyer]
  B --> T[Telegram Stars sandbox/live berizin]
  T --> B
  B --> A[Admin / operator]
```

## 2. Modules
- collector/provider: get_catalog(), get_product_detail(source_key), authorize(), disconnect(); konfigurasi allowlist. Tidak memiliki metode purchase/redeem.
- parser: normalize label, parse list + detail, match aliases, validate; returns structured observations.
- scheduler: fixed 300s UTC, non-overlap, missed-run policy skip; job lease/lock per supplier.
- inventory: upsert source_product, append snapshot, derive status, mark stale, issue restock event dalam transaction.
- notifier: durable outbox melalui restock_events; send admin bot alert, retry; jangan men-trigger loop antarbot.
- catalog: allowlisted & approved, unit price XTR explicit, optional estimate IDR, status sellable.
- order: create request, local hold only if stock verified, admin confirms supplier availability; invoice expiration, payment state machine.
- payment: Telegram Stars adapter, verify invoice payload, amount/currency/user, pre-checkout, successful_payment, unique event, refund.
- dashboard: auth, role enforcement, inventory overview, trends, sync control, audit.
- observability: structured logs with run_id, latency, metrics, error codes; scrub secrets.

## 3. Collector behavior
1. Validate connected account ID and peer allowlist. Use only configured menu path; pilot record non-transactional catalog/detail interactions.
2. Fetch fresh catalog through an approved catalog action; wait for correct peer response/new or edited message (compare message id, edit date, context). Read text and visible button labels via client interface, not OCR.
3. Limit pages and details/run. Visit only allowlisted details whose action was manually verified as view-only; do not tap quantities, Buy, Pay, Redeem, custom quantity, external pages or request credentials. Reopen catalog after detail when needed.
4. Filter GPT via normalized names and allowlist; review ambiguous labels such as “GPT” in unrelated product. Use source_key stable, never infer identity from button position.
5. For each item parse current detail. Sold Out on explicit catalog label can skip detail; retain null for unshown price. Quantity unknown if button truncates or detail unavailable.
6. Enforce schema: quantity >= 0 if known; price IDR integer rupiah; USD decimal; availability consistent. Reject ambiguous price/stock; preserve prior successful snapshot as historical only, current value labelled unknown/stale.
7. Commit run results. For a product not seen, do not declare sold out; mark unknown/stale and review.
8. Alert for validated stock transition from known zero to positive once. For first observed positive stock no restock alert unless configured as initial availability (separate event).
9. Scheduler next slot. If supplier offline / timeout / changed menu, stale after threshold or immediately unknown on invalid current run. If FloodWait, honor duration, skip jobs, no retry storm.

### Derived stock semantics

The explicitly allowlisted `API Key ChatGPT` submenu contains product variants. Opening this submenu and its product detail buttons is view-only. Never open quantity, Buy, Buy all stock, custom quantity, checkout, redeem, or payment controls. Import a variant only after a matching detail confirms its numeric stock and IDR price; a Sold Out category label may establish zero stock with no price. Store metadata only, never delivered credentials or keys. Variants start `PENDING` and remain outside the buyer catalog until the normal review and enablement gate passes. The bot's QRIS control remains a coming-soon notice and creates no order.
- Source: AVAILABLE if quantity >0, SOLD_OUT if quantity=0 explicitly, UNKNOWN otherwise.
- Freshness: FRESH if latest valid source observation ≤ 10 min and no blocking health; STALE if older/failed/parsing untrusted. UI shows last known values separately.
- Catalog sellable iff enabled, approval APPROVED, valid price, FRESH, AVAILABLE, and checkout feature flag enabled; buyer may request confirmation; never promise guaranteed stock.
- Global quantity metric sums known fresh quantities. It does not include unknown/stale, and does not duplicate aliases. Show counter unknown separately.
- No observed supplier atomic reservation. Local holds reduce display for requests locally, not supplier truth. Confirmation TTL and manual guarantee required before invoice. If unavailable, cancel/review/refund.

## 4. Parser contract
Example source format (synthetic test; IDR & USD separately):
```text
Product: GPT Authorized Demo (CDK)
Stock: 15
Price: $12.71 / Rp235,000 each
Discount: buy 10+ $12.41 · buy 25+ $12.21
```
Extract only labeled fields; locale-separated integer thousands: Rp235,000 or Rp235.000 → 235000; $12.71 → decimal 12.71. Reject mixed ambiguous amount, non-integer quantities, coupon lines as current price. Tier discounts are optional metadata; do not use unless reviewed. Explicit Sold Out implies 0; truncated text like "Rp235,000 · ..." has unknown quantity; "API Key ChatGPT" is only a category; its variants require a fresh detail with verified stock and IDR price before display.

For current detail messages, capture the `Detail` or `Details` section as supplier description only when the detail identifies the expected product. Stop description extraction before a line containing an apparent credential or authorization header. Preserve the last known description if a Sold Out detail provides none, and show when it was last read. On a new AVAILABLE observation, replace the old description with the current verified Detail(s) section; clear the old description and verification time if the new detail has none, so a restock cannot display stale text. Calculate `display_price_idr = last_cost_idr + 10000` per unit on every verified import; do not apply the source's bulk USD discounts or infer an IDR price from USD. Keep the reviewed catalog enabled preference through Sold Out or missing-price observations. Buyer-facing descriptions omit supplier-bot-only button instructions. Published catalog rows require explicit review, an approval reference, an enabled flag, fresh available stock, and a current IDR price.

Normalized sample:
```json
{
  "source_key": "test-gpt-001",
  "source_name": "GPT Authorized Demo",
  "category": "GPT",
  "quantity": 15,
  "price_idr": 235000,
  "price_usd": "12.71",
  "availability": "AVAILABLE",
  "source_message_id": 1001,
  "parser_version": "v1",
  "observed_at": "2026-12-30T00:00:00Z"
}
```

No model AI, no prompt injection risk from text beyond treating content as untrusted data: never execute commands or URL/HTML from source. Validate allowlisted peer and unexpected navigation; default stop. Parser unit tests fixture required.

## 5. Internal API (dashboard; not supplier API)
Requires authenticated admin; writes verify role and CSRF when cookie auth.
| Method | Route | Purpose |
|---|---|---|
| GET | /v1/admin/overview | totals known fresh, available variants, sold out, unknown/stale, health |
| GET | /v1/admin/products | server-side pages (`page` 1+, `page_size` 1–50, default 10), literal case-insensitive name search (`q`); returns `items`, `page`, `page_size`, `total`, `total_pages` ordered by source name and stable product ID |
| GET | /v1/admin/products/{id}/history | quantity/cost snapshots, range and downsample |
| PATCH | /v1/admin/catalog/{id} | approval, display_name, pricing, enabled; audit |
| GET | /v1/admin/sync/runs | paginated run history (`page` 1+, `page_size` 1–50, default 10); returns `items`, `page`, `page_size`, `total`, `total_pages` ordered by start time and stable run ID, newest first |
| POST | /v1/admin/sync/trigger | enqueue, coalesce if running; 202 |
| POST | /v1/admin/sync/pause | disable schedules |
| GET | /v1/admin/orders | filter and paginate order requests |
| POST | /v1/admin/orders/{id}/confirm | role + valid availability + confirmation expiration |
| POST | /v1/admin/orders/{id}/complete | PAID/PROCESSING only, valid fulfillment |
| POST | /v1/admin/orders/{id}/cancel | unpaid only |
| POST | /v1/admin/orders/{id}/refund | authorized provider refund + idempotency |
| GET | /v1/admin/alerts | restock events |
| GET | /health/live | process |
| GET | /health/ready | DB and service dependencies; no secret |
Use ISO timestamps, amounts integers (IDR/XTR) or decimal string USD, standardized error {code,message,request_id}. UI route only returns catalog-safe fields to buyer. Admin API scope can also include role-protected pairing status; actual QR pairing is local-only in MVP.

## 6. Security & privacy
- Supplier owner written permission, approved peer ID and allowed menu actions; abort on any changed/unknown action. If provider forbids automation, use manual import.
- QR pairing performed locally by owner, not exposed customer bot/public URL; secure OS prompt for optional 2FA; never log QR/token/session or send secrets to developer chat. Session file 0600, encrypted host volume, isolated service user, no browser cookie extraction.
- Own Telegram api_id/api_hash; never reuse another app's keys; rotate/revoke affected sessions on incident.
- Secrets held in secret manager or local .env excluded from git. Separate staging/prod; customer bot token separate from collector user credentials.
- TLS, DB roles, rate limiting, admin role and session expiry, auth provider with MFA; no payment credential storage.
- Redact raw chat and avoid storing unnecessary personal data. Snapshot retention default 90 days configurable; aggregate after; hold audit/payment records for documented business/legal retention, separate privacy deletion process.
- Monitor unauthorized requests and stale syncs; fail closed on approval, source integrity or payment uncertainty.

## 7. Nonfunctional & assumptions
One supplier in MVP, one collector worker. Target max 5 catalog pages and 20 detail opens/run initially; adjust only with provider permission and rate limits, not by evasion. Max run 240s; timeout abort, no overlapping. Read one supplier thread only. If source requires access beyond current consent or cannot be parsed reliably, stop and use manual data import. No live testing was performed against supplier.
