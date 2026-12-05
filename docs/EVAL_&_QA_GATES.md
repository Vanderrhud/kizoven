# Evaluasi dan kriteria penerimaan

Pemetaan ini memisahkan bukti yang sudah diperoleh dari pemeriksaan yang masih perlu dijalankan. Lihat [arsitektur](SYSTEM_ARCHITECTURE.md) dan [kontrak](API_CONTRACTS.md) untuk implementasi yang diuji.

## Hasil audit lokal

| Pemeriksaan | Hasil |
| --- | --- |
| OpenSpec induk | Validasi lokal pada 2026-12-05: 21 spesifikasi lulus; `job-orchestrator` menghasilkan warning requirement panjang (>500 karakter), sehingga `openspec validate --all --strict` mengembalikan 1 kegagalan validasi. Spesifikasi tersebut valid saat diperiksa tersendiri, dengan warning yang sama. |
| Suite API penuh (`kizoven-api`) | `.venv/bin/pytest -q` lulus `93 passed` dengan PostgreSQL uji aktif. |
| Quality gates `kizoven-app` dan `kizoven-web` | `npm run check` (`typecheck`, `lint`, `format:check`, `spell:check`, `copy:check`, `prose:check`) lulus dengan `0` error di kedua repo (`1` warning lint non-blocking di `VideoUrlHandoffForm.tsx`). |
| Layanan lokal aktif | `postgresql`, `kizoven-api` (`:8000`), `kizoven-app` (`:3011`), dan `kizoven-web` (`:3012`) aktif dan merespons normal. |
| Browser E2E dari web sampai unduhan video, runtime cloud (E2B/R2) terbaru, dan deployment publik | Belum diuji ulang dalam pemetaan ini. |

## Kriteria penerimaan per alur

| Alur | Bukti yang diperlukan saat alur berubah |
| --- | --- |
| Web ke studio | Buka halaman produk, masukkan URL video, dan pastikan app menerima input di `/clipper`. Cek tautan Upscaler dan signup, serta perbedaan metadata indeks web dan `noindex` studio. |
| Job video | Uji URL sumber dan unggahan media pada mode penyimpanan yang dirilis. Pastikan job dibuat, masuk antrean, menerima progres SSE, dan hasil bisa dibuka atau diunduh. Cek review jika diaktifkan serta respons untuk masukan yang ditolak, pembatalan, dan kegagalan proses. |
| Aset dan editor klip | Buka hasil dari daftar aset dan tautan proyek. Simpan pengaturan satu klip dan pastikan render ulang memperbarui klip yang dipilih. |
| Image Upscaler | Uji file lokal dan poster aset. Pastikan hasil bisa diunduh, riwayat muncul kembali pada browser yang sama, dan input yang gagal dimuat mendapat pesan yang jelas. |
| Auth, akun, kredit, dan pembayaran | Sebelum merilis integrasi, verifikasi login dari penyedia identitas sampai sesi app, akses data tiap akun, pencatatan kredit, dan alur pembayaran di lingkungan uji. Render halaman UI saja belum memenuhi kriteria ini. |

## Pemeriksaan repo

- **OpenSpec** — `openspec validate --all --strict` dari root repositori Kizoven.
- **API** — `.venv/bin/pytest -q` dari `kizoven-api` dengan PostgreSQL uji. Untuk dasar yang bisa diulang tanpa PostgreSQL, jalankan `.venv/bin/pytest -q tests/test_contracts.py tests/test_storage_adapter.py`.
- **App dan web** — `npm run check` dan `npm run build` dari repo yang terdampak. Periksa alur UI di desktop dan lebar `375px` jika perilaku tampilan berubah.

Untuk alur lintas repo, catat versi yang diuji, lingkungan, dan hasil pemeriksaan dari ujung ke ujung di perubahan OpenSpec yang sama. Rilis bisa memakai [runbook](RUNBOOK.md) setelah pemeriksaan yang relevan terpenuhi.
