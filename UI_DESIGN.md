# UI/UX Design Specification — StockHub GPT

## Direction
Dark premium operations dashboard, inspired by the provided reference's charcoal surfaces, muted pink/lavender gradient, soft corners and restrained data visualization. Create an original layout for stock operations, not a visually indistinguishable investment app copy. No Helios branding, investment copy, market/watchlist logos or decorative filler. Brand provisional: StockHub GPT (not an official OpenAI product).

## Visual tokens
- Page bg #101014; sidebar #151519; surface #1C1B22; raised #25232D
- Primary lavender #C6A8DC; soft highlight #AA8BBE; neutral text #F5F2F7; secondary #ACA7B5
- Positive #6ED3A4; warning #E4BD77; negative #F08D99; info #9DB8EF
- Border #3B3745; radius 16-20px cards, 12px controls; restrained gradient/glow on one focal card.
- Font Inter / system sans; heading 24-28px, metric 28-34, table 13-14; tabular numerals.
- Minimum contrast AA for normal text; status not color-only, pair label/icon. Avoid too much blur. Keyboard and focus visibility.
- Layout desktop 1440px: sidebar 220px, content fluid max 1500px, gutters 24px, responsive 2/4-column grid. Mobile collapsible nav and stacked cards.

## Pages and wireframe
```text
StockHub GPT | Dashboard                       [Sync now] [Account]
-------------------------------------------------------------------
Overview
[Known fresh stock] [Available SKUs] [Sold out] [Stale / unknown]
[Sync health / next run / last valid data] [Restock activity]
[Stock history: qty over time, selected product] [Cost trend]
[Inventory table: product | stock | cost | updated | status | review]
-------------------------------------------------------------------
Sidebar: Overview, Inventory, Orders, Alerts, Sync history, Settings
```
- Overview: four KPIs only if directly useful; known fresh stock excludes unknown. Last update timestamp + next schedule + sync state, chart stock movement not revenue speculation.
- Inventory: search by GPT variant, supplier, availability/freshness, approval; show last observed stock, IDR cost, optional USD, timestamp; data source and review. Product detail: snapshots + editable display name/price/approval note.
- Orders: tabs request / payment / processing / completed / exceptions; detail panel, buyer ID masked outside need, amount XTR and status timeline. Actions only if state allows.
- Alerts: list restock, sync failure, stale; state + time; acknowledgment and opt-in notification config.
- Sync history: runs timestamp, duration, parser count, errors; readable failure code; no raw chat.
- Telegram sessions: QR pairing dalam dashboard lokal, verifikasi 2FA dan ID akun, daftar/ubah nama/aktifkan/hapus sesi, dan uji supplier read-only. QR dan token hanya muncul dalam respons admin yang dilindungi; kredensial sesi tidak tampil.
- Settings: supplier verification, enable/disable jobs, price and approval policies.
- Empty state: no configured supplier → connect instructions; no available product → show sold out; unknown/stale → last-known labeled, block checkout.
- Loading: skeleton for tables/cards. Error: clear message + retry. No fictional data after production.

## Customer bot (native Telegram menus; not custom webpage)
- /start: Katalog GPT • Stok • Pesanan Saya • Bantuan.
- Katalog only lists approved products; filter available.
- Detail: product name, known quantity and freshness, price XTR + optional indicative IDR, confirmation pending note, fulfillment SLA.
- Qty buttons 1/2/3/5/10 only when valid, custom qty input, back; server validates every callback.
- Request order: create pending confirmation, show order_no; no payment when stock stale or unapproved.
- Notifications: request confirmed → invoice Stars; paid → processing; completed or refund with support contact.
- Admin Telegram alerts include event_id, product label, stock, last observed time; no personally-identifying or secret fields.

## Usability acceptance
- All KPIs and chart labels readable at 360/768/1440px.
- No text overflow; full product name accessible; price and status clear.
- Inventory filters persist while navigating, invalid actions disabled with reason.
- Pairing and payment never collect account login credentials in customer UI.
- UI mock not connected to actual supplier until implementation; use demo badge and synthetic fixtures.
