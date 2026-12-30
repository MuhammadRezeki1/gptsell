# Test plan & acceptance gates

## Test data
Synthetic GPT authorized demo, source_key test-gpt-001. Test no actual paid products or credentials. Source formats are inspired by the screenshot, not current inventory.
| Case | Input | Expected |
|---|---|---|
| P01 | Stock: 15; Price: $12.71 / Rp235,000 each | qty=15, IDR=235000, USD=12.71 |
| P02 | GPT Demo · Sold Out | qty=0, price null unless detail verified |
| P03 | label Rp235,000 · ... | price 235000, qty unknown until detail |
| P04 | Stock: unavailable | unknown, no zero/restock |
| P05 | Price: Rp235.000 | IDR 235000 |
| P06 | Price: $12.71; Discount 10+ $12.41 | base 12.71; no discount applied |
| P07 | Gemini Pro 18 Months | exclude |
| P08 | API Key ChatGPT | review/blocked by default; no key access |
| P09 | Stock: -2 / ambiguous price | reject, unknown |
| P10 | product omitted from list | unknown/stale; retain historical |
| P11 | unknown callback label / action | stop; no click |
| P12 | different peer sends response | ignore |

## Collector & sync
- QR session local setup, identity verified, no secrets in logs.
- Trigger once; verify source permission and exactly approved path. No purchase/quantity click, no other dialogs.
- Edited message handled as new observation only after requested state response matched.
- 0→15→15 yields one alert; 0→unknown→15 does not claim a direct confirmed restock; alert separate initial/recovery if configured.
- Concurrent manual sync and scheduler: one lock, second coalesced/skip.
- FloodWait: actual wait honoured; no skip circumvention; status/error visible.
- Failure 10+ min: stale label, unavailable checkout. Recovery restores fresh state.
- Process crash: abandoned STARTED reconciled; no double worker.

## Payment/order (only eligible synthetic sandbox product)
- Unapproved, stale or unknown item cannot request invoice.
- Quantity negative, >stock, tampered callback, mismatched user rejected.
- PENDING_STOCK no invoice until confirmed, expiry respected.
- Precheckout with expired confirmation/user/amount mismatch rejected.
- Duplicate successful_payment event cannot duplicate PAID or fulfillment.
- Different charge for already paid order → exception/reconcile/refund, not second fulfillment.
- Payment after expiry → PAYMENT_REVIEW; refund where appropriate.
- Provider outage or refund uncertain → remain pending/review; do not mark success.
- Order completion only PAID/PROCESSING plus verified fulfillment. Audit entries.
- SAWERIA_ENABLED=false; no alternative external payment link in Telegram digital checkout.

## Dashboard/security
- Auth and role checks server-side, cross-user order access denied.
- QR hanya tersedia melalui endpoint admin yang diautentikasi dengan cache nonaktif; kredensial sesi tidak tampil di respons; permission volume dan pencabutan sesi diverifikasi.
- Mobile/tablet/desktop, no overflow, readable dark theme.
- No sensitive data, unknown labelled explicitly, dates WIB.
- Test with database migration in fresh PostgreSQL then verify all FK/constraints; run isolated staging.
- Review sources/approval before live checkout.

## Release gates
G0: fixtures + unit tests pass, permission verified, no live checkout.
G1: 24h authorized read-only pilot, ≥95% successful runs target, source/actual spot checks, no side effects.
G2: dashboard+customer catalog with synthetic/approved data, RBAC tested.
G3: payment sandbox, idempotency/refund/late payment, verified license/permission and support policy.
G4: live approved checkout only, monitoring, rollback kill switch; otherwise monitor-only.
