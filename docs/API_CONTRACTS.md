# Kontrak API dan integrasi Kizoven

Tabel ini mencatat kontrak yang ditemukan di kode. **Penyedia** membuka rute atau mengirim event. **Pemakai** menautkan rute, membuat permintaan, atau membaca event. Detail tipe dan validasi ada di sumber implementasinya.

## Navigasi web ke app

| Kontrak | Penyedia | Pemakai | Isi pertukaran |
| --- | --- | --- | --- |
| `/clipper?url=…` | `kizoven-app` | `kizoven-web` | Web mengodekan URL video sebagai query `url`. App membacanya untuk mengisi input Clipper. [Pengirim](../kizoven-web/src/components/public/VideoUrlHandoffForm.tsx) · [Penerima](../kizoven-app/src/components/clipper/ClipperWorkbench.tsx) |
| `/upscaler` dan `/signup` | `kizoven-app` | `kizoven-web` | Halaman produk dan pricing menautkan rute app memakai `NEXT_PUBLIC_APP_URL`. [Upscaler](../kizoven-web/src/app/tools/image-upscaler/page.tsx) · [Pricing](../kizoven-web/src/app/pricing/page.tsx) |

## Video Clipper dan aset

`kizoven-api` menyediakan rute FastAPI di `/api`. `kizoven-app` memakainya lewat `NEXT_PUBLIC_API_URL`. Workbench internal API juga memanggil sebagian rute yang sama dari origin API. [Rute dan model permintaan](../kizoven-api/app/api/routes.py) · [Klien app](../kizoven-app/src/lib/clipper-api.ts) · [Tipe app](../kizoven-app/src/types/clipper.ts) · [Workbench internal](../kizoven-api/static/app.js)

| Operasi | Pemakai di app | Isi pertukaran |
| --- | --- | --- |
| `POST /api/probe` | Form Clipper | URL sumber dan opsi durasi klip. API mengembalikan metadata dan pilihan rentang klip atau detail kegagalan. |
| `POST /api/jobs` | Form Clipper | Jenis dan URI sumber serta konfigurasi klip. Job baru mengembalikan `201` dan `job_id`. Dengan `user_id`, duplikat sumber untuk pengguna yang sama ditolak dengan `409` bila job berstatus `queued`, `running`, atau `awaiting_selection`, atau masih `created` dalam 15 detik terakhir. Di luar kondisi `409` itu, lookup dapat mengembalikan job aktif yang cocok dengan `200` dan `deduplicated`: cakupannya hanya `user_id` yang sama (atau anonim bila tidak disertakan), dan job berstatus `created` hanya dicari jika dibuat dalam 600 detik terakhir; status `queued`, `running`, dan `awaiting_selection` tidak dibatasi umur. |
| `POST /api/jobs/{job_id}/upload-url` dan `PUT /api/jobs/{job_id}/upload-local` | Upload file | API memberi URL unggahan sementara untuk R2. Mode lokal menerima file biner melalui API. App baru mengantrekan job setelah unggahan berhasil. |
| `POST /api/jobs/{job_id}/enqueue` | Form dan halaman proyek | App mengirim aksi, biasanya `run_all`. API menerima dengan `202` dan memberi snapshot job. |
| `GET /api/jobs` dan `GET /api/jobs/{job_id}` | Aset, Usage, dan halaman proyek | Daftar job atau snapshot satu job beserta status, blok, dan informasi hasil. |
| `GET /api/jobs/{job_id}/events` | Halaman proyek | API mengirim `text/event-stream` dengan event `job_update`. Payload-nya snapshot job dalam JSON. App membaca event lewat `EventSource`. |
| `POST /api/jobs/{job_id}/select-clips` | Review di halaman proyek | App mengirim `selected_clip_ids` dan `async_mode` untuk melanjutkan pipeline dengan klip yang dipilih. |
| `POST /api/jobs/{job_id}/cancel` dan `DELETE /api/jobs/{job_id}` | Halaman proyek dan aset | API menerima pembatalan job atau menghapus catatan beserta artefaknya. API bisa menolak penghapusan job aktif dengan `409`. |
| `GET /api/jobs/{job_id}/artifacts/{artifact_name}` | Preview, unduhan, dan poster | API melayani artefak lokal atau memberi redirect sementara untuk media di R2. |
| `GET /api/jobs/{job_id}/clips/{clip_id}/editor`, `PATCH /api/jobs/{job_id}/clips/{clip_id}`, dan `POST /api/jobs/{job_id}/clips/{clip_id}/rerender` | Editor klip | API memberi konteks editor, menerima pengaturan per klip, dan mengantrekan render ulang dengan `202`. |

API menghasilkan skema HTTP di `/openapi.json` saat berjalan. Struktur snapshot JSON dan perilaku SSE juga perlu dicek di rute serta klien karena keduanya dipakai langsung oleh UI. Kesehatan API diperiksa lewat `GET /api/health`. Selain tabel di atas, API juga menyediakan `GET /api/clips` (ringkasan klip lintas job) serta rute workbench internal (`GET /api/blocks`, `POST /api/jobs/{job_id}/run/{block_name}`, dan `POST /api/jobs/{job_id}/run-all`).

## Batas kontrak saat ini

- `CORS_ALLOW_ORIGINS` mengatur origin browser yang diizinkan. Default di [konfigurasi](../kizoven-api/app/config.py) dan `.env.example` keduanya sudah mencakup origin app (`:3011`) dan web (`:3012`); sesuaikan nilainya bila memakai origin lain. [Runbook lokal](RUNBOOK.md#lingkungan-pengembangan)
- `user_id` pada API job adalah parameter pengelompokan atau filter. Kontrak sesi pengguna, isolasi data akun berbasis identitas, ledger kredit, pembayaran, dan upscale eksternal belum terintegrasi. Batas kesiapan untuk rilis publik ada di [QA](EVAL_&_QA_GATES.md).
