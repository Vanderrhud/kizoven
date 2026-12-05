# Runbook Kizoven

Gunakan [arsitektur](SYSTEM_ARCHITECTURE.md#workspace-dan-pemilik-komponen) untuk menemukan checkout. Gunakan [kriteria QA](EVAL_&_QA_GATES.md) untuk memilih verifikasi berdasarkan alur yang berubah.

## Lingkungan pengembangan

1. **API, port `8000`.** Dari `kizoven-api`, siapkan virtualenv, instal `requirements.txt`, dan isi `.env` berdasarkan `.env.example`. Siapkan PostgreSQL dan isi `DATABASE_URL`. Untuk penyimpanan dan compute lokal, set `STORAGE_BACKEND=local` dan `COMPUTE_BACKEND=local`. Untuk memproses media, siapkan FFmpeg/FFprobe dan konfigurasi provider yang dipakai pipeline. Jalankan `.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000`.
2. **App, port `3011`.** Dari `kizoven-app`, jalankan `npm ci` dan `npm run dev`. Untuk konfigurasi lokal, gunakan `.env.example` sebagai acuan `.env.local`. Set `NEXT_PUBLIC_API_URL` dan URL app serta web sesuai alamat yang dibuka di browser.
3. **Web, port `3012`.** Dari `kizoven-web`, jalankan `npm ci` dan `npm run dev`. Set `NEXT_PUBLIC_APP_URL` di `.env.local` agar tautan produk membuka studio yang sama.
4. **CORS.** Cocokkan `CORS_ALLOW_ORIGINS` di API dengan origin browser, misalnya `http://127.0.0.1:3011` untuk app lokal. Template `.env.example` API sudah mencakup port `3011` dan `3012`; pastikan nilai di `.env` aktif selaras dengan origin browser yang dipakai.

```bash
curl -fsS http://127.0.0.1:8000/api/health
curl -fsS http://127.0.0.1:8000/openapi.json -o /dev/null
curl -fsS http://127.0.0.1:3011/ -o /dev/null
curl -fsS http://127.0.0.1:3012/ -o /dev/null
```

Gunakan database uji khusus `autoclipper_test` untuk suite API dengan PostgreSQL. Beberapa fixture mengosongkan data uji. Selaraskan `DATABASE_URL` saat menjalankan suite dengan koneksi uji di `tests/test_api.py` dan `tests/test_db_queue.py`.

## Diagnostik

| Gejala | Yang diperiksa |
| --- | --- |
| API gagal menyala atau health gagal | Status PostgreSQL, `DATABASE_URL`, dan log API. API membuka koneksi saat inisialisasi. |
| App gagal mengambil job atau membuka stream progres | `NEXT_PUBLIC_API_URL`, origin browser di `CORS_ALLOW_ORIGINS`, dan event `job_update` pada SSE. |
| Job tertahan | Metrik antrean di `/api/health`, status job, log runner, dan konektivitas compute yang dipilih. |
| Artefak gagal ditampilkan | Mode storage, keberadaan artefak, dan respons mode lokal atau redirect R2. |

## Rilis dan pemulihan

1. Catat revisi setiap repo terdampak, konfigurasi yang berubah, urutan rilis, dan revisi yang bisa dipakai untuk pemulihan pada perubahan OpenSpec. Jika kompatibel, rilis API yang masih melayani frontend lama sebelum merilis frontend yang memakai kontrak baru.
2. Build frontend target dengan `npm run build`. Catatan VPS pengembangan menyebut unit `kizoven-api.service`, `kizoven-app.service`, dan `kizoven-web.service`. Konfirmasi unit di host tujuan sebelum restart. Gunakan `systemctl status` dan `journalctl -u <unit> -n 100 --no-pager` untuk memeriksa status serta log.
3. Jalankan pemeriksaan health dan alur pengguna yang terdampak. Untuk Video Clipper, cek perpindahan web ke studio, job, progres, dan akses hasil.
4. Bila gagal, rilis ulang revisi dan konfigurasi terakhir yang diketahui kompatibel. Jika rilis mengubah data, konfirmasi prosedur pemulihan database untuk perubahan tersebut sebelum mengembalikan versi aplikasi. Ulangi QA setelah pemulihan.

[Catatan operasi API pra-konsolidasi] dahulu disimpan di arsip repo anak. Arsip tersebut tidak tersedia pada checkout monorepo ini; gunakan panduan lokal di atas dan verifikasi konfigurasi host, DNS, serta prosedur rollback di lingkungan sasaran sebelum operasi produksi.
