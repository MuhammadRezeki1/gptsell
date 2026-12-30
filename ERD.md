# ERD — StockHub GPT
Kunci: PK primary, FK foreign, UK unique. Semua waktu timestamptz UTC dan ditampilkan WIB (Asia/Jakarta).

```mermaid
erDiagram
  SUPPLIERS ||--o{ SOURCE_PRODUCTS : has
  SUPPLIERS ||--o{ SYNC_RUNS : scans
  SOURCE_PRODUCTS ||--o{ STOCK_SNAPSHOTS : observed
  SYNC_RUNS ||--o{ STOCK_SNAPSHOTS : records
  SOURCE_PRODUCTS ||--o| CATALOG_PRODUCTS : maps
  SOURCE_PRODUCTS ||--o{ RESTOCK_EVENTS : triggers
  USERS ||--o{ ORDERS : requests
  ORDERS ||--|{ ORDER_ITEMS : contains
  CATALOG_PRODUCTS ||--o{ ORDER_ITEMS : ordered
  ORDERS ||--o{ PAYMENT_EVENTS : receives
  ORDERS ||--o{ ORDER_STATUS_HISTORY : tracks
  USERS ||--o{ AUDIT_LOG : acts
  ORDERS ||--o{ AUDIT_LOG : referenced
  SUPPLIERS {
    uuid id PK
    bigint telegram_peer_id UK
    text display_name
    bool enabled
    jsonb menu_config
  }
  SOURCE_PRODUCTS {
    uuid id PK
    uuid supplier_id FK
    text source_key
    text source_name
    text description
    timestamptz description_verified_at
    text category
    int last_stock
    bigint last_cost_idr
    numeric last_cost_usd
    text availability
    timestamptz last_verified_at
    timestamptz last_seen_at
  }
  SYNC_RUNS {
    uuid id PK
    uuid supplier_id FK
    text status
    timestamptz started_at
    timestamptz ended_at
    int parsed_count
    text error_code
  }
  STOCK_SNAPSHOTS {
    uuid id PK
    uuid run_id FK
    uuid source_product_id FK
    int quantity
    bigint price_idr
    numeric price_usd
    text availability
    bigint source_message_id
    timestamptz observed_at
  }
  CATALOG_PRODUCTS {
    uuid id PK
    uuid source_product_id FK,UK
    text display_name
    text approval_status
    text approval_ref
    bigint display_price_idr
    int sell_price_xtr
    bool enabled
  }
  RESTOCK_EVENTS {
    uuid id PK
    uuid product_id FK
    uuid snapshot_id FK,UK
    int old_qty
    int new_qty
    text delivery_state
  }
  USERS {
    uuid id PK
    bigint telegram_user_id UK
    text role
  }
  ORDERS {
    uuid id PK
    uuid buyer_id FK
    text order_no UK
    text status
    int total_xtr
    timestamptz confirmation_expires_at
    timestamptz payment_expires_at
  }
  ORDER_ITEMS {
    uuid id PK
    uuid order_id FK
    uuid catalog_product_id FK
    int quantity
    int unit_price_xtr
    bigint cost_snapshot_idr
  }
  PAYMENT_EVENTS {
    uuid id PK
    uuid order_id FK
    text event_type
    text provider_event_id UK
    text currency
    int amount
    text provider_charge_id
  }
  ORDER_STATUS_HISTORY {
    uuid id PK
    uuid order_id FK
    text new_status
    timestamptz created_at
  }
  AUDIT_LOG {
    uuid id PK
    uuid actor_id FK
    uuid order_id FK
    text action
    jsonb metadata
  }
```

## Kamus data dan invariants
- suppliers: satu peer terverifikasi per baris; menu_config terbatas pada navigasi read-only dan aturan parser. Tidak menyimpan session/token.
- source_products: stable source_key per supplier; bila tidak ada SKU, buat alias internal yang disetujui setelah pilot. Preserve identitas jika label berubah. last_stock nullable; tidak pernah asumsikan NULL=0. Availability AVAILABLE/SOLD_OUT/UNKNOWN. Stale dihitung dari last_verified_at dan health sumber, bukan pengganti status asli.
- sync_runs: STARTED/SUCCESS/PARTIAL/FAILED/SKIPPED; satu run aktif per supplier. Tidak simpan riwayat chat penuh.
- stock_snapshots: append-only data terstruktur yang diizinkan; tidak menyimpan informasi login/kredensial, teks transaksi, atau screenshot lengkap. Unique run+product; source_message_id untuk audit yang tidak sensitif.
- catalog_products: default PENDING; APPROVED perlu approval_ref non-rahasia yang diverifikasi; BLOCKED disembunyikan. IDR adalah harga estimasi/tampilan opsional, XTR harga transaksi digital. Jangan hitung kurs Stars dinamis tanpa model bisnis teruji.
- restock_events: hanya transisi valid 0 → >0 pada dua observasi berurutan yang terverifikasi; snapshot unique untuk dedup; kirim via outbox/retry terkendali.
- users: Telegram user_id untuk customer/role. Admin web via auth provider terpisah dan mapping internal; jangan percaya role dari client.
- orders & items: jumlah positif; angka integer; harga dikunci di order item; paid hanya dari event diverifikasi. Snapshot stok tidak menjamin reservasi. MVP satu item per order; schema mendukung penambahan.
- payment_events: provider_event_id unik; charge id dipakai untuk refund dan rekonsiliasi; raw event sensitif tidak disimpan.
- status history/audit: status transition tercatat. Audit metadata hanya field non-secret. Diagram tidak menggambarkan autentikasi provider atau job scheduler sebagai tabel.
