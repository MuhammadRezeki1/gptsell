# Product Requirements Document — StockHub GPT

## 1. Ringkasan
Admin ingin memantau semua varian produk GPT yang ditampilkan bot supplier Telegram, lalu mengelola katalog dan pesanan melalui dashboard web dan bot customer miliknya. Supplier tidak menyediakan API khusus. Sistem menggunakan collector berbasis pesan/menu dengan izin pemilik supplier dan sesi client Telegram milik admin. Pemantauan 5 menit; harga jual bisa diatur sendiri. Nama tampilan supplier bukan identitas yang terverifikasi; username/ID numerik wajib dikonfigurasi setelah pilot.

Dari screenshot referensi: beberapa item ChatGPT Plus UPI/Gopay, Free dan Team/Business ditandai Sold Out; satu detail CDK menunjukkan Stock: 15 dan harga Rp235.000 pada saat screenshot. Itu contoh format sumber, bukan verifikasi stok saat ini, produk resmi atau hak distribusi. Item API key, Gemini, Claude, proxy, email, OTP dan non-GPT tidak masuk katalog default. Variasi GPT yang terlihat tetap dipantau sebagai metadata; tidak otomatis dijual. Submenu API hanya jika merupakan layanan GPT yang sah dan secara eksplisit diizinkan, bukan resale API key.

## 2. Aktor
- Admin owner: pairing, konfigurasi sumber/menu, harga, review izin produk, status order, laporan.
- Operator: cek stok, konfirmasi pemenuhan sah, proses order; tidak melihat secrets.
- Buyer: katalog yang lolos review, jumlah, permintaan order, status dan bantuan.
- Collector: service akun admin yang hanya membuka menu katalog/detail yang diizinkan; tidak membeli.
- Customer bot: Bot API, terpisah dari collector.

## 3. Lingkup dan prioritas
| ID | Requirement | Prioritas |
|---|---|---|
| FR-01 | Pairing collector dengan QR di admin lokal; cek identitas sesi; putuskan/revoke | P0 |
| FR-02 | Supplier allowlist berdasarkan peer ID dan konfigurasi menu manual | P0 |
| FR-03 | Sampling katalog tiap 300 detik, non-overlap, retry/backoff | P0 |
| FR-04 | Baca tombol katalog dan teks detail termasuk edited messages; filter nama GPT dengan mapping yang dikonfirmasi | P0 |
| FR-05 | Simpan jumlah, harga IDR/USD terpisah bila tersedia, updated_at, source provenance | P0 |
| FR-06 | Sold Out = 0 bila eksplisit; data tak terbaca = unknown; pisahkan stale | P0 |
| FR-07 | Dashboard inventory, summary, trend, last-sync, failure, sumber | P0 |
| FR-08 | Restock/downgrade alert, deduplikasi per transisi | P0 |
| FR-09 | Katalog tidak terpublikasi kecuali admin menyetujui hak distribusi dan harga jual | P0 |
| FR-10 | Customer bot /start, katalog, detail quantity, status dan help | P1 |
| FR-11 | Order request; review supplier sebelum invoice, batas waktu, amount snapshot | P1 |
| FR-12 | Checkout XTR memakai event resmi payment; refund; no duplicate fulfillment. Feature flag default OFF | P1 |
| FR-13 | Notifikasi manual fulfillment ke admin dan status selesai untuk hak akses/produk sah | P1 |
| FR-14 | Audit log, RBAC, session revoke, data minimization | P0 |
| FR-15 | Export CSV snapshot dan laporan order; filter periode | P2 |
| FR-16 | Multi-supplier dedupe berdasarkan mapping eksplisit, bukan nama serupa; tidak dihitung dua kali | P2 |

## 4. Out of scope
- Pembelian otomatis dari supplier, pembacaan transaksi pribadi, pemindaian pesan lain, akses database supplier, bypass pembatasan, scraping AI untuk training.
- Penyimpanan atau penyerahan email/password/OTP/API key pribadi.
- Menyatakan produk “official/legal” tanpa bukti; transaksi produk tanpa izin.
- Menjual digital di bot melalui pembayaran luar Stars; integrasi Saweria live tidak termasuk MVP.
- Meniru tampilan investasi referensi secara identik; tidak ada metrik investasi yang tidak relevan.

## 5. User stories
1. Admin melihat jumlah unit GPT yang diketahui, produk tersedia dan sold out, serta usia data; stok unknown tidak dihitung sebagai 0.
2. Admin menerima 1 alert saat stok dari 0 menjadi >0; jika job gagal, tidak ada alert palsu.
3. Admin mengatur harga jual per produk dengan mata uang dan aturan biaya; harga supplier tidak diedit oleh operator.
4. Buyer melihat stok terakhir, disclaimer lag 5 menit, harga; barang stale atau belum review tidak bisa checkout.
5. Buyer memilih quantity, mendapatkan nomor permintaan; admin mengonfirmasi stok supplier sebelum invoice.
6. Admin melihat status pesanan masuk dan menandai pemenuhan sah selesai, dengan audit.
7. Buyer menerima update pembayaran dan order tanpa perlu mengirim login akun pribadi.

## 6. Acceptance criteria MVP
- Semua produk GPT yang teridentifikasi dari fixture dipetakan, non-GPT tidak terpublikasi.
- 0→15 pada fixture menghasilkan satu restock alert; polling sama tidak menggandakan alert.
- Bila parser menemukan price/stock ambigu, data dipertahankan sebagai last-known berlabel stale/unknown, checkout ditutup.
- Polling 300 detik target; jika run > interval atau FloodWait, lewati jadwal dan nyatakan stale, jangan paralel.
- Timestamp data terlihat di dashboard dan customer bot.
- Produk approval pending/blocked tidak pernah muncul dalam katalog jual.
- Pengguna tanpa role tidak bisa pairing, edit harga, akses laporan admin.
- Pesanan tidak pernah PAID berdasarkan screenshot atau pemberitahuan teks buyer.
- Checkout berizin di sandbox XTR: satu payment event menghasilkan satu perubahan status; refund teruji.
- Jika supplier tidak menjamin stok, invoice tidak dibuat atau dibatalkan sesuai kebijakan; kasus pembayaran telah diterima → review/refund.

## 7. Metrik
- Persentase run sukses; target pilot ≥95% dalam 24 jam (bukan jaminan).
- Usia snapshot p95; target ≤10 menit ketika sumber sehat.
- Parser success berdasarkan produk detail; unknown harus terlihat.
- Dedupe restock; oversell dan mismatch pembayaran ditargetkan 0.
- Order SLA manual ditentukan admin berdasarkan kemampuan supplier, tampilkan sebelum checkout.
