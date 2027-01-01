# StockHub GPT — Development Blueprint

## Implementasi lokal yang tersedia

Repo ini sekarang memiliki aplikasi **monitor stok** yang bisa dijalankan dengan Docker Compose: PostgreSQL, FastAPI, dan dashboard statis yang dilayani Nginx. Halaman admin dilindungi HTTP Basic Auth; API admin juga memerlukan token internal yang hanya disuntikkan oleh Nginx atau dikirim oleh collector. `scripts/init-local.ps1` membuat token itu di `.env` lokal, termasuk saat kredensial lama sudah ada. Nginx hanya bind ke `127.0.0.1:8097`, sehingga belum menjadi situs internet publik. Label **System Online Secure** menandakan dashboard berhasil memuat API lokal dengan pengamanan ini; untuk akses internet tetap perlu HTTPS di depan Nginx. Folder `public/` berisi berkas dashboard yang dapat diserahkan atau dipasang di server Anda.

Fungsi yang berjalan: tambah supplier dengan peer ID dan konfirmasi izin, impor metadata katalog secara manual, parser stok/harga deterministik, snapshot PostgreSQL, label fresh/stale/unknown, alert restock 0→positif, ringkasan dashboard, riwayat, serta review katalog. Bot menerima quantity untuk produk yang tersedia, mencatat permintaan dan mengirim log ke admin. Menu Riwayat transaksi memisahkan permintaan dari penjualan yang benar-benar terverifikasi. Tidak ada data contoh dalam dashboard atau database lokal. QRIS baru dapat digunakan setelah gambarnya diunggah admin.

Pada **Inventory → Detail produk**, Riwayat stok ditampilkan 5 snapshot per halaman dengan kontrol halaman yang sama seperti tabel dashboard lain. Semua snapshot tetap dapat dibuka melalui halaman berikutnya.

Dashboard kini memiliki menu **Telegram sessions** untuk membuat QR pairing, memasukkan 2FA bila diperlukan, mengonfirmasi ID akun, melihat dan mengganti nama sesi, memilih sesi aktif, menjalankan uji supplier read-only, serta mencabut sesi. QR dipindai dari aplikasi Telegram pada ponsel. Sesi tersimpan di volume Docker privat dan tidak dikirimkan kembali ke browser. Collector monitor-only membaca menu supplier yang diizinkan setiap 300 detik dan menyimpan stok, harga, serta deskripsi yang tersedia ke database. Bot pelanggan tersedia lewat profil Docker terpisah dan membutuhkan token BotFather. Uji supplier pasif hanya membaca maksimal lima pesan dari bot yang ID-nya cocok; tidak mengirim pesan atau mengklik tombol.

### Jalankan di Windows PowerShell

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/init-local.ps1
docker compose up -d --build
docker compose ps
```

Buka `http://localhost:8097`. Username dan password lokal ada di `.admin-credentials` (file ini diabaikan dari Git). Untuk melihat log: `docker compose logs -f`. Untuk menghentikan container tanpa menghapus data: `docker compose down`. Data PostgreSQL tersimpan di volume Docker; backup sebelum menghapus volume. Jika port 8097 terpakai, ubah `PUBLIC_PORT` di `.env` dan URL dalam `.admin-credentials`.

Dashboard menerima metadata manual setelah supplier dibuat dan izin pemantauannya dikonfirmasi. Source key harus stabil untuk produk yang sama. Produk GPT yang menyebut API key, password, OTP, akun, atau layanan non-GPT ditolak. Ikon kecil di kepala sidebar dapat meringkas menu menjadi deretan ikon dan membukanya kembali; pilihan tersimpan di browser.

Arsip `stockhub-public.zip` berisi hanya aset statis folder `public/`; API dan database tetap memerlukan Docker Compose. Untuk akses internet yang aman, pasang Nginx di host/domain milik Anda dengan TLS dan autentikasi yang sesuai sebelum membuka port publik.

### Stok tersedia dan riwayat pengiriman

Pesanan QRIS baru langsung memesan quantity secara atomik dan mengurangi **stok tersedia** agar dua pembeli tidak dapat mengambil unit yang sama. Admin dapat membatalkan pesanan yang belum disetujui pembayarannya untuk mengembalikan stok yang dipesan. Auto collect menyimpan stok supplier sebagai angka terpisah; kenaikan atau penurunan yang dilaporkan supplier diterapkan sebagai perubahan pada stok tersedia, dengan batas 0 sampai stok supplier. Jika supplier juga mengurangi angka karena penjualan yang sama, perhitungan konservatif ini bisa menampilkan stok lebih rendah; periksa stok supplier sebelum menjual lagi.

Pembayaran QRIS berlaku 30 menit sejak pesanan dibuat; bot menampilkan waktu kedaluwarsa dalam WIB. API memeriksa pesanan tiap 30 detik dan saat riwayat transaksi dibuka. Pesanan yang belum mengirim bukti atau belum dibayar setelah tenggat dihapus dari riwayat dashboard dan stok cadangannya dikembalikan. Bukti yang sudah diterima sebelum tenggat tetap menunggu verifikasi admin; pesanan lunas tidak dihapus. Bukti yang ditolak hanya dapat dikirim ulang sebelum tenggat awal. QRIS statis tidak bisa membatalkan transfer yang dilakukan setelah tenggat, sehingga pembayaran terlambat harus diperiksa manual di luar pesanan yang sudah dihapus.

Pengiriman baru menyimpan teks kredensial dan pesan persis yang dikirim dalam bentuk terenkripsi di database. Detail transaksi menampilkan versi terakhir dan log setiap pengiriman berisi ID buyer, ID pesan Telegram, serta tanggal dan jam WIB. Tombol koreksi mengirim pesan baru ke buyer dan mempertahankan versi sebelumnya dalam log. Isi pengiriman sebelum migrasi `009_stock_and_delivery_history.sql` memang tidak tersimpan sehingga tidak dapat dipulihkan dari database. Kunci `DELIVERY_ENCRYPTION_KEY` dibuat oleh `scripts/init-local.ps1` dalam `.env` lokal; simpan bersama backup database.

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

Harga jual IDR otomatis mengikuti harga rupiah supplier terbaru ditambah Rp10.000 per unit. Dashboard menampilkan deskripsi yang berhasil dibaca dari detail supplier. `/catalog` membuka pilihan **Beli API** dan **Beli Akun GPT**. `/api` hanya menampilkan produk API, sedangkan `/akun` hanya menampilkan akun GPT; keduanya menampilkan status Ready atau Habis. Perintah lama `/stock` membuka pilihan kategori yang sama. Stok internal `PENDING` hanya dapat dilihat admin dengan `/preview`. Detail produk menampilkan gambar, stok, harga per unit, deskripsi, dan contoh total seluruh stok. Tombol quantity cepat hanya menampilkan angka yang tidak melebihi stok; **Custom quantity** meminta angka lewat balasan, sedangkan **Buy all stock** memilih seluruh stok yang masih tersedia saat tombol ditekan. Jika stok berubah, bot meminta buyer membuka detail terbaru. Total QRIS dihitung sebagai quantity × harga jual per unit, lalu bot mengirim gambar QRIS bersama produk, quantity, harga per unit, dan total bayar. Tombol Batal pada detail produk menutup alur sebelum permintaan dibuat. Jika supplier tidak memberikan harga IDR atau deskripsi, kolom tersebut dibiarkan kosong. Diskon jumlah supplier tidak diterapkan pada harga jual tetap ini.

Pembeli menekan **Saya sudah bayar** dan membalas permintaan bot dengan foto atau dokumen JPG, PNG, atau PDF bukti transfer (maksimal 5 MB). Bot menyimpan bukti pada pesanan dan menampilkan status **Menunggu proses**. Di dashboard **Riwayat transaksi**, daftar menampilkan nama produk, status, dan tombol **Lihat detail**. Halaman detail menampilkan ID pembeli, produk, deskripsi, quantity, harga, total, dan screenshot/PDF bukti. Admin mencocokkan dana masuk dan nominal pada akun QRIS, mengisi deskripsi dan kredensial untuk seluruh unit dalam satu kolom, lalu menekan **ACC & kirim ke pembeli**. Setelah diproses, dashboard kembali ke daftar dengan status terbaru. Tombol **Tolak bukti** meminta alasan, memberi tahu pembeli, dan mengizinkan bukti dikirim ulang tanpa menandai transaksi lunas. Bot mengirim pesan tersebut ke ID pembeli dari pesanan yang sama dan mencatat waktu serta ID pesan pengiriman; isi kredensial pengiriman baru disimpan terenkripsi dan dapat dilihat serta dikoreksi di detail transaksi. Jika Telegram menolak pengiriman, dashboard menampilkan kesalahan dan admin perlu memeriksa chat pembeli sebelum mencoba lagi.

Untuk volume database yang sudah ada, jalankan migrasi `004_purchase_requests.sql`, `005_qris_checkout.sql`, `006_bot_proof_fulfillment.sql`, `007_dashboard_payment_fulfillment.sql`, lalu `008_payment_rejection.sql` dan `009_stock_and_delivery_history.sql` sebelum membangun ulang layanan API dan bot. Contoh: `Get-Content -Raw migrations/007_dashboard_payment_fulfillment.sql | docker compose exec -T db psql -U stockhub -d stockhub -v ON_ERROR_STOP=1`. Database baru memperoleh tabel final dari `DATABASE.sql`. Layanan API dan bot memakai `TELEGRAM_BOT_TOKEN` yang sama agar dashboard dapat mengirim detail ke pembeli. Bukti yang dikirim sebelum migrasi hanya memiliki ID pesan Telegram, sehingga screenshot lama tidak dapat ditampilkan di dashboard; pembeli dapat mengirim ulang bukti untuk pesanan yang masih menunggu proses.

Produk GPT di dalam bot adalah produk digital. [Aturan Telegram untuk bot](https://core.telegram.org/bots/payments-stars) mengharuskan transaksi produk digital memakai Telegram Stars, bahkan bila checkout diarahkan ke situs lain. Alur QRIS ini mengikuti permintaan pemilik aplikasi, tetapi berisiko membuat bot tidak tersedia atau dihentikan oleh Telegram. QRIS statis tidak memberi verifikasi pembayaran otomatis; status Lunas bergantung pada pemeriksaan admin.

QR di menu **Telegram sessions** menghubungkan akun Telegram pembaca supplier, sedangkan QRIS di menu **Settings** adalah kode pembayaran pembeli. Untuk membuat bot membalas `/start`, buat bot melalui @BotFather, simpan tokennya sebagai `TELEGRAM_BOT_TOKEN` di `.env` lokal (jangan kirim lewat chat), lalu jalankan `docker compose --profile bot up -d --build api bot`. Bot memakai long polling Bot API; webhook atau proses polling lain untuk token yang sama harus dihentikan lebih dulu. Bot melayani `/start`, `/catalog`, `/api`, `/akun`, `/orders`, dan `/help` di chat privat. Produk dipilih melalui tombol pada daftar kategori; `/product <nomor>` lama mengarahkan pembeli kembali ke pilihan kategori. Nama dan deskripsi profil Telegram disetel untuk buyer sebagai **GPT-Z Store** saat bot dimulai. Katalog buyer menampilkan produk GPT berstatus Ready atau Habis dengan data stok terbaru, supplier aktif, serta produk dan hak distribusi yang sudah disetujui. Produk Habis tidak memiliki tombol checkout. `ADMIN_TELEGRAM_IDS` tetap dipakai untuk `/preview` melihat stok internal hasil collect, termasuk produk `PENDING`; verifikasi pembayaran dan pengiriman kredensial dilakukan di dashboard. Produk `PENDING` tetap tidak tampil di daftar `/api` atau `/akun` sampai review, referensi izin distribusi, dan pengaktifan di Inventory selesai.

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
