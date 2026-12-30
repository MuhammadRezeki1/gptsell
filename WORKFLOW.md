# Technical workflow

## A. Sync and restock
```mermaid
flowchart TD
 A[Scheduler tiap 5 menit] --> B{Izin dan sesi valid?}
 B -->|Tidak| X[Pause dan alert admin]
 B -->|Ya| C{Lock supplier didapat?}
 C -->|Tidak| SK[Skip run]
 C -->|Ya| D[Baca katalog supplier yang diizinkan]
 D --> E[Filter varian GPT]
 E --> F[Parse detail stok dan harga]
 F --> G{Valid?}
 G -->|Tidak| H[Unknown atau stale; log]
 G -->|Ya| I[Simpan snapshot dan update latest]
 I --> J{Valid 0 menjadi positif?}
 J -->|Ya| K[Catat restock event unik]
 K --> L[Notifikasi admin]
 J -->|Tidak| M[Update dashboard]
 L --> M
 H --> M
 M --> N[Lepas lock dan tunggu slot berikut]
```

Example: 00:00 Stock 0; 00:05 Stock 15 → alert 1 kali; 00:10 Stock 15 → tidak mengirim alert. Unknown tidak dianggap zero. Timestamp sumber disimpan UTC ditampilkan WIB.

## B. Buyer and order request
```mermaid
sequenceDiagram
 actor Buyer
 participant Bot as Customer bot
 participant DB as Database
 actor Admin
 participant Pay as Telegram Stars
 Buyer->>Bot: Pilih produk dan qty
 Bot->>DB: Validasi approval, harga dan fresh snapshot
 Bot-->>Buyer: Ringkasan permintaan; stok belum dijamin
 Bot->>DB: Buat PENDING_STOCK
 Bot-->>Admin: Request baru
 Admin->>DB: Confirm ketersediaan/komitmen supplier
 alt Tidak bisa dijamin
 DB-->>Bot: CANCELLED / EXPIRED
 Bot-->>Buyer: Tidak tersedia, tanpa tagihan
 else Terkonfirmasi dan produk berizin
 DB-->>Bot: WAITING_PAYMENT + expiry
 Bot-->>Buyer: Invoice XTR
 Buyer->>Pay: Bayar
 Pay->>Bot: pre_checkout_query
 Bot->>DB: Validasi qty, user, price, expiry, confirmation
 Bot->>Pay: answerPreCheckoutQuery
 Pay->>Bot: successful_payment
 Bot->>DB: Idempotent PAID
 Bot-->>Admin: Pesanan dibayar
 Admin->>DB: PROCESSING lalu COMPLETED
 Bot-->>Buyer: Status pemenuhan sah
 end
```

## C. State machine
PENDING_STOCK -> WAITING_PAYMENT | CANCELLED | EXPIRED
WAITING_PAYMENT -> PAID | CANCELLED | EXPIRED | PAYMENT_REVIEW
PAID -> PROCESSING | PAYMENT_REVIEW | REFUND_PENDING
PROCESSING -> COMPLETED | PAYMENT_REVIEW | REFUND_PENDING
PAYMENT_REVIEW -> PAID (verified) | REFUND_PENDING | CANCELLED (only if no payment)
REFUND_PENDING -> REFUNDED upon provider confirmation
Late successful_payment after an expired/cancelled request -> PAYMENT_REVIEW, not auto-complete. If paid and cannot fulfill, refund.
No transition directly from WAITING_PAYMENT to COMPLETED.

## D. Payment notes
Telegram digital goods require Telegram Stars (currency XTR). Only authorized catalog products and compliance-approved checkout can create invoices. IDR supplier cost is informational; selling price XTR configured explicitly. No universal guaranteed fixed conversion.

- sendInvoice with XTR, invoice_payload random opaque signed/mapped order identifier, empty provider token per Telegram Stars docs.
- Pre-checkout must be answered within the platform deadline (10 seconds per docs); reject if order/confirmation/amount/user invalid, no remaining availability or feature disabled.
- Only successful_payment event, with matching user/order/total/currency and unique charge/event, can mark paid. DB transaction with row lock; idempotent per provider event, unique charge for paid.
- get updates/webhook using official Bot API; no trust in screenshots.
- Use refundStarPayment for paid orders per official docs; only mark REFUNDED after confirmed success, reconcile when uncertain.
- No automated supplier purchasing or account credential handoff. Admin marks fulfilled only for authorized delivery mechanism.

### Saweria integration decision
Saweria provides signed HTTP webhook for creator/support transactions (see official docs). It is not assumed as approved digital commerce checkout. Keep SAWERIA_ENABLED=false in MVP; do not label a support payment as a purchase. If Saweria and relevant platform explicitly approve a separate, compatible use case, design a separate integration and security review; verify callback signature with constant-time comparison, event id dedupe, amount and reconciliation. Do not use it to circumvent Telegram Stars. No live Saweria checkout or mock claiming successful settlement.

## E. Manual admin
Dashboard Orders: request details → confirm supplier availability/expiry → issue permitted invoice → verified payment → operator performs legitimate delivery → complete → notification. No emails/passwords/OTP/keys in notes. No “mark paid” button for normal operator. Audit who/when/what without secrets.
