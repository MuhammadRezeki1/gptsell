# Telegram integration — step by step

## 1. Model akses (tanpa API khusus supplier)
Ada dua koneksi berbeda:
A. Collector Telegram client milik admin (Telethon/MTProto) untuk membaca menu katalog supplier yang mengizinkan otomasi, termasuk label tombol, pesan dan perubahan pesan. Ini API/platform resmi Telegram, bukan API REST supplier. QR login membuat sesi akun admin.
B. Customer bot Telegram (Bot API) untuk melayani pembeli, menerima event pembayaran dan mengirim notifikasi. Token bot berbeda dari sesi akun collector.

Bot-to-bot langsung dapat dipilih jika kedua bot mengaktifkan fitur tersebut, supplier memberikan respons katalog yang kompatibel dan mengizinkan request. Jangan mengasumsikan bot dapat menjalankan semua tombol interaktif sebagaimana user client.

Otomatisasi klik UI Telegram Web bukan pilihan utama: rapuh saat tampilan berubah, berisiko pada browser cookies, dan sulit memisahkan aksi baca/beli. Jangan mengambil cookie/session browser, OTP, atau token bot supplier.

## 2. Tahap awal: persetujuan dan pilot
1. Minta izin tertulis supplier untuk membaca informasi katalog/stock/price melalui akun Anda sendiri setiap 5 menit. Sepakati volume, waktu, penghentian, menu yang boleh digunakan, dan format.
2. Buka bot supplier dari akun Telegram admin sendiri secara manual. Catat username yang benar dan verifikasi peer ID, bukan hanya display name.
3. Catat menu yang membawa ke katalog/detail tanpa melakukan transaksi: misalnya menu Products dan detail informasi. Verifikasi tombol detail benar-benar hanya menampilkan informasi.
4. Tandai menu sensitif: Buy, quantity, redeem code, pay, OTP, password, API key atau informasi customer. Jangan jalankan melalui collector.
5. Ambil contoh teks metadata yang boleh diproses (tanpa informasi rahasia) untuk fixture parser. Gambar contoh saja tidak cukup untuk mengetahui callback/struktur asli.
6. Uji satu kali mode read-only; cek bahwa akun tidak membuat pesanan atau melakukan tindakan yang tidak diizinkan.

## 3. Buat Telegram customer bot
1. Buka @BotFather asli di Telegram.
2. /newbot, masukkan nama (mis. StockHub), buat username unik berakhiran bot.
3. Simpan token hanya di secret manager atau .env lokal; jangan kirim ke chat.
4. Atur /setcommands: start, catalog, stock, orders, help. Admin routes ditutup dengan allowlist user ID.
5. Implementasi read-only saat ini memakai Bot API long polling langsung dalam satu container profil `bot`. Simpan `TELEGRAM_BOT_TOKEN` dan `ADMIN_TELEGRAM_IDS` (ID numerik admin, dipisah koma) di `.env`, lalu jalankan `docker compose --profile bot up -d --build bot`. Webhook dan polling tidak boleh aktif bersamaan. `/preview` dan `/stock` pada chat privat admin membaca stok supplier segar, termasuk produk `PENDING`; ketika katalog pelanggan belum memiliki produk yang lolos review, `/catalog` admin menampilkan preview berlabel review. `/catalog` publik hanya mengambil produk `APPROVED` yang diaktifkan. Bot membaca database saat menerima perintah, sehingga tidak memerlukan push dari collector untuk memperbarui jawaban.
6. Gunakan bot test terpisah untuk staging, test /start dan katalog fixture lokal.
7. Pembayaran digital Telegram: Stars XTR, diuji di test environment resmi Telegram, tidak aktif sampai produk disetujui dan alur pembayaran tervalidasi.

## 4. Pairing collector dengan QR
1. Daftar aplikasi milik sendiri di https://my.telegram.org > API development tools untuk mendapatkan api_id dan api_hash. Jangan memakai key publik orang lain.
2. Simpan TELEGRAM_API_ID dan TELEGRAM_API_HASH secara lokal. Gunakan akun milik Anda yang diizinkan supplier.
3. Buka menu **Telegram sessions** di dashboard lokal yang dilindungi login. Buat QR pairing; perintah `python -m app.collector.pair` tetap tersedia sebagai alternatif CLI.
4. API menghubungkan TelegramClient dengan sesi sementara, memanggil qr_login(), menampilkan QR di dashboard, dan menunggu qr.wait(). QR bersifat sensitif dan sementara; jangan dibagikan.
5. Dari Telegram HP milik Anda, gunakan Settings > Devices > Link Desktop Device (label dapat berbeda menurut versi), scan QR. Bila diperlukan 2FA, masukkan hanya ke form dashboard yang dilindungi.
6. Setelah authorized, cocokkan ID akun yang tampil dan ketik ulang untuk mengonfirmasi. Sesi disimpan di volume privat mode 0600. Untuk internet, wajib HTTPS dan kontrol akses yang kuat.
7. Pilih sesi aktif. Tombol uji read-only meminta username bot supplier, memverifikasi peer ID dan membaca maksimal lima pesan target tanpa klik. Setelah menu dan detail view-only tervalidasi, isi `TELEGRAM_PRODUCTS_MENU_TEXT` dengan teks persis tombol Products yang sudah terbukti hanya membuka katalog. Worker profil `telegram` mengirim teks menu tersebut setiap 300 detik, membaca metadata GPT, dan menyimpannya di database tanpa menekan tombol pembelian. Tanpa nilai ini, worker mencoba menemukan tombol Products yang aman di riwayat chat terbatas.
8. Jika sesi dicabut atau tidak sah, hapus melalui dashboard untuk mencabut login di Telegram, atau revoke lewat Devices pada aplikasi Telegram.

Referensi: docs.telethon.dev/en/stable/modules/client.html bagian qr_login; core.telegram.org/api/obtaining_api_id.

## 5. Pemetaan menu & collector
Konfigurasi contoh (nilai nyata wajib diisi setelah pilot):
```yaml
supplier:
  name: supplier-pilot
  peer_id: SET_AFTER_VERIFICATION
  permission_confirmed: false
  allowed_menu_labels: ["Products", "List All Products"]
  category_allowlist: ["GPT"]
  max_pages: 5
  max_detail_reads_per_run: 20
  timeout_seconds: 240
  interval_seconds: 300
```
Jangan mengasumsikan teks menu di screenshot sama persis dengan live. Set permission_confirmed hanya setelah izin diverifikasi.

Workflow adapter:
- validate peer → request katalog fresh melalui aksi yang disetujui → tunggu pesan baru/edited dari peer itu → normalisasi daftar → filter GPT → buka detail view-only yang sudah dipetakan → parse Stock dan Price → kembali menu → simpan.
- Bila pesan tidak sesuai expected state, berhenti. Jangan menebak callback button atau menekan tombol berbasis posisi.
- Data harga/stock hanya berasal dari label valid saat itu; jangan menggunakan menu lama sebagai fresh.
- Parser mengambil metadata saja, tidak membaca pesan lain di akun.

## 6. Run otomatis 5 menit
- Worker menunggu 300 detik setelah start, lalu menjalankan satu sinkronisasi tiap 300 detik. Satu lock mencegah proses ganda; batas setiap run 240 detik. Pilot pertama dilakukan satu run on demand.
- FloodWait, timeout, atau perubahan format menghentikan run tersebut dan dicatat di log collector; worker mencoba lagi pada interval berikutnya. Run gagal sebelum impor tidak menambahkan snapshot baru.
- Jangan klik tombol pembelian. Tidak ada saldo supplier atau otomatisasi transfer.
- Stok dan harga ditampilkan sebagai snapshot, beserta jam update. Stale threshold 10 menit.
- Kirim admin alert hanya bila valid 0→positif; jangan mengirim ulang pada nilai sama.

## 7. Uji sebelum production
- Replay fixture Python ( tanpa koneksi Telegram ) lalu satu kali pilot live dengan izin.
- Cocokkan hasil dashboard dengan tampilan supplier secara manual.
- Uji menu berubah, pesan edited, tombol sold out, detail tanpa harga, sesi revoked, FloodWait, dan non-GPT.
- Bila supplier tidak mengizinkan otomasi atau format tidak stabil, gunakan input admin/manual import dari katalog yang boleh dibagikan. Jangan bypass pembatasan.
