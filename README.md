# StockHub GPT — Development Blueprint

## Implementasi lokal yang tersedia

Repo ini sekarang memiliki aplikasi **monitor stok** yang bisa dijalankan dengan Docker Compose: PostgreSQL, FastAPI, dan dashboard statis yang dilayani Nginx. Halaman dan API admin dilindungi HTTP Basic Auth. Nginx hanya bind ke `127.0.0.1:8097`, sehingga belum menjadi situs internet publik. Folder `public/` berisi berkas dashboard yang dapat diserahkan atau dipasang di server Anda.

Fungsi yang berjalan: tambah supplier dengan peer ID dan konfirmasi izin, impor metadata katalog secara manual, parser stok/harga deterministik, snapshot PostgreSQL, label fresh/stale/unknown, alert restock 0→positif, ringkasan dashboard, riwayat, serta review katalog. Tidak ada data contoh dalam dashboard atau database lokal. Pembayaran/checkout selalu nonaktif.

Dashboard kini memiliki menu **Telegram sessions** untuk membuat QR pairing, memasukkan 2FA bila diperlukan, mengonfirmasi ID akun, melihat dan mengganti nama sesi, memilih sesi aktif, menjalankan uji supplier read-only, serta mencabut sesi. QR dipindai dari aplikasi Telegram pada ponsel. Sesi tersimpan di volume Docker privat dan tidak dikirimkan kembali ke browser. Collector monitor-only membaca menu supplier yang diizinkan setiap 300 detik dan menyimpan stok, harga, serta deskripsi yang tersedia ke database. Bot pelanggan read-only tersedia lewat profil Docker terpisah dan membutuhkan token BotFather. Order dan pembayaran belum diaktifkan. Uji supplier pasif hanya membaca maksimal lima pesan dari bot yang ID-nya cocok; tidak mengirim pesan atau mengklik tombol.

### Jalankan di Windows PowerShell

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/init-local.ps1
docker compose up -d --build
docker compose ps
```

Buka `http://localhost:8097`. Username dan password lokal ada di `.admin-credentials` (file ini diabaikan dari Git). Untuk melihat log: `docker compose logs -f`. Untuk menghentikan container tanpa menghapus data: `docker compose down`. Data PostgreSQL tersimpan di volume Docker; backup sebelum menghapus volume. Jika port 8097 terpakai, ubah `PUBLIC_PORT` di `.env` dan URL dalam `.admin-credentials`.

Dashboard menerima metadata manual setelah supplier dibuat dan izin pemantauannya dikonfirmasi. Source key harus stabil untuk produk yang sama. Produk GPT yang menyebut API key, password, OTP, akun, atau layanan non-GPT ditolak. Ikon kecil di kepala sidebar dapat meringkas menu menjadi deretan ikon dan membukanya kembali; pilihan tersimpan di browser.

Arsip `stockhub-public.zip` berisi hanya aset statis folder `public/`; API dan database tetap memerlukan Docker Compose. Untuk akses internet yang aman, pasang Nginx di host/domain milik Anda dengan TLS dan autentikasi yang sesuai sebelum membuka port publik.

### Persiapan Telegram read only

Nilai `TELEGRAM_API_ID` dan `TELEGRAM_API_HASH` disimpan hanya di `.env` lokal dan diberikan ke API untuk membuat QR serta ke container `collector`. `TELEGRAM_SUPPLIER_PEER_ID`, `TELEGRAM_SUPPLIER_USERNAME`, `TELEGRAM_EXPECTED_OWNER_ID`, label menu, dan interval juga ada di `.env`. `TELEGRAM_PRODUCTS_MENU_TEXT` dapat berisi teks persis tombol Products yang sudah diverifikasi (termasuk emoji); worker mengirim teks ini untuk membuka katalog pada setiap run, sehingga tidak bergantung pada pesan keyboard lama. Nilainya wajib tetap cocok dengan allowlist Products dan tidak boleh mengandung tindakan pembelian. Template `ENV.example` tetap memakai `SYNC_ENABLED=false`; aktifkan hanya setelah identitas supplier, izin, tombol baca saja, dan parser teruji.

```powershell
docker compose --profile telegram run --rm --build collector python -m app.collector.check
docker compose --profile telegram run --rm -it collector python -m app.collector.pair
docker compose --profile telegram run --rm collector python -m app.collector.pilot
docker compose --profile telegram run --rm collector python -m app.collector.worker --once
docker compose --profile telegram up -d --build collector
```

Pairing tanpa terminal dilakukan melalui menu **Telegram sessions** di dashboard: buat QR, scan lewat Telegram di ponsel, lalu ketik ulang ID akun yang tampil. Pilih sesi aktif. Untuk tombol **Uji read-only**, masukkan username bot supplier; aplikasi mencocokkan ID bot dengan peer ID di konfigurasi dan membaca lima pesan terakhir tanpa klik. Hasilnya menunjukkan tombol yang terlihat, arah pesan, dan preview stok/harga yang berhasil diparse tanpa menampilkan teks penuh. Emoji dekoratif pada label menu, misalnya `📋 Products`, dikenali sebagai `Products`; tombol pembelian tetap ditolak. Worker mengirim pilihan menu Products yang sudah diizinkan, membaca daftar GPT, lalu membuka detail callback produk GPT untuk membaca deskripsi dan mengonfirmasi stok/harga. Varian Sold Out tetap memakai label katalog bila detail tidak menyediakan metadata yang valid. Semua produk baru berstatus review; tidak otomatis dijual. Jika sumber dinonaktifkan di Settings, worker tidak mengimpor run baru. Jangan salin QR atau file sesi ke chat.

### Bot StockHub untuk pelanggan

Harga jual IDR otomatis mengikuti harga rupiah supplier terbaru ditambah Rp10.000 per unit. Dashboard menampilkan deskripsi yang berhasil dibaca dari detail supplier. `/catalog` dan `/stock` menampilkan nama produk lengkap dalam daftar bernomor dan tombol bernomor dengan label ringkas agar terbaca di ponsel; jumlah stok dan harga baru muncul setelah produk diketuk. Detail menampilkan gambar GPTSellerZ, stok, harga per unit, deskripsi, dan waktu sinkronisasi. Instruksi tombol yang hanya ada pada bot supplier tidak diteruskan ke pembeli. Tombol QRIS hanya menampilkan pesan "segera hadir"; tombol Batal menutup alur tanpa membuat pesanan atau pembayaran. Jika supplier tidak memberikan harga IDR atau deskripsi, kolom tersebut dibiarkan kosong. Diskon jumlah supplier tidak diterapkan pada harga jual tetap ini.

QR di dashboard menghubungkan akun Telegram pembaca supplier, bukan bot pelanggan. Untuk membuat bot StockHub membalas `/start`, buat bot melalui @BotFather, simpan tokennya sebagai `TELEGRAM_BOT_TOKEN` di `.env` lokal (jangan kirim lewat chat), lalu jalankan `docker compose --profile bot up -d --build bot`. Lihat `docker compose --profile bot logs --tail 30 bot` untuk status. Bot memakai long polling Bot API; webhook atau proses polling lain untuk token yang sama harus dihentikan lebih dulu. Bot melayani `/start`, `/catalog`, `/product <nomor>`, `/stock`, `/orders`, dan `/help` di chat privat. Katalog pelanggan hanya menampilkan produk GPT yang tersedia, datanya masih segar, supplier aktif, serta produk dan hak distribusinya sudah disetujui. Isikan `ADMIN_TELEGRAM_IDS` dengan ID numerik akun admin agar `/preview` dan `/stock` pada chat privat admin menampilkan stok hasil collect, termasuk produk `PENDING`. Jika katalog pelanggan masih kosong, `/catalog` pada chat admin menampilkan preview hasil collect dengan label review yang jelas. Hasil collect terbaca langsung dari database saat perintah dikirim; tidak perlu trigger terpisah. Produk `PENDING` tetap tidak tampil di `/catalog` pelanggan sampai review, referensi izin distribusi, dan pengaktifan di Inventory selesai. Order dan pembayaran tetap nonaktif.

Versi 1.0 • 30 Desember 2026 • Bahasa Indonesia
Status: implementasi monitor lokal berjalan; bagian di bawah menjelaskan rancangan fitur lanjutan.

## Tujuan
Dashboard admin untuk memonitor harga dan stok produk bertema GPT dari Telegram supplier milik teman dengan persetujuan pemiliknya. Collector berjalan setiap 5 menit, memakai client Telegram yang diotorisasi oleh admin sendiri. Tidak membutuhkan REST API khusus supplier dan tidak mengakses database supplier. Telegram customer bot menampilkan katalog yang disetujui, membuat permintaan order dan, hanya jika produk serta metode pembayaran berizin, melakukan checkout. Pemenuhan produk/hak akses yang sah tetap manual.

**Batas penting:** pemantauan bukan bukti bahwa produk resmi atau boleh dijual. Jangan menjual/menyerahkan akun pribadi, password, OTP, session, API key milik pihak lain atau akses yang tidak memiliki izin distribusi. Semua produk baru masuk ke review, tidak otomatis dijual. Pembayaran produk digital di bot Telegram memakai Stars (XTR); Saweria tidak menjadi checkout aktif tanpa persetujuan platform dan alur yang sesuai. Sumber dan asumsi ada di SOURCES.md.

## Isi paket
| File | Fungsi |
|---|---|
| PRD.md | Lingkup, user stories, requirement, metrik, acceptance criteria |
| ERD.md | Diagram relasi dan kamus data |
| SPEC.md | Arsitektur, kontrak internal, parsing, formula, error handling |
| TELEGRAM_INTEGRATION.md | Setup @BotFather, QR pairing, pemetaan menu, sync |
| WORKFLOW.md | Alur sinkronisasi, restock, order, pembayaran dan admin |
| UI_DESIGN.md | Brief dashboard admin dan pengalaman customer |
| DATABASE.sql | DDL PostgreSQL awal |
| TEST_PLAN.md | Skenario pengujian dan release gate |
| DEPLOYMENT.md | Urutan coding, environment dan deployment |
| ENV.example | Variabel environment contoh; tanpa secret nyata |
| SOURCES.md | Referensi dokumentasi dan batasan |

## Urutan developer
1. Baca PRD → SPEC → TELEGRAM_INTEGRATION.
2. Setup database berdasarkan DATABASE.sql; gunakan migration terkelola.
3. Implementasikan collector + parser pada fixture lokal, kemudian pilot read-only dengan supplier yang memberikan izin.
4. Buat dashboard dan Telegram customer bot dengan katalog review.
5. Uji sinkronisasi, parser, status, notifikasi restock sebelum mengaktifkan order.
6. Aktifkan pemesanan dan checkout hanya untuk produk distribusi berizin dan metode pembayaran platform yang sesuai.
7. Jalankan TEST_PLAN dan deployment checklist.

## Keputusan desain
- Tidak menggunakan model AI/LLM untuk ekstraksi. Parser deterministik, mudah diaudit dan murah.
- QR mengotorisasi client Telegram, bukan menghubungkan bot customer; keduanya terpisah.
- Sumber stok tidak punya reservasi karena tidak ada integrasi supplier transaksional; admin harus mengonfirmasi/menjamin ketersediaan sebelum invoice dan diberi tenggat. Bila konfirmasi tidak dapat dijamin, jangan mengenakan pembayaran.
- Data supplier snapshot tiap 5 menit, bukan real-time.
- Desain dashboard orisinal dark charcoal dengan aksen lavender, terinspirasi mood referensi, bukan replika Helios.
- Koneksi Telegram aktif hanya untuk membaca metadata supplier dan melayani perintah katalog bot pelanggan. Transaksi dan pembayaran belum aktif.
