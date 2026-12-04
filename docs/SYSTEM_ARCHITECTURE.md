# Arsitektur sistem Kezoven

Dokumen ini memetakan implementasi dari kode lokal. Domain produk di bawah ini adalah pembagian peran yang dirancang. Kesiapan deployment dicatat di [QA](EVAL_&_QA_GATES.md).

## Workspace dan pemilik komponen

| Repo | Tanggung jawab dari kode | Domain produk | Port lokal |
| --- | --- | --- | --- |
| [`kezoven-web`](../kezoven-web/AGENTS.md) | Situs publik Next.js. Halaman produk, pricing, legal, dan metadata SEO. Tautan produk mengarahkan pengguna ke studio. | `kezoven.com` | `3012` |
| [`kezoven-app`](../kezoven-app/AGENTS.md) | Studio Next.js. Editor Video Clipper, daftar aset, Image Upscaler, serta halaman akun dan billing. Metadata studio memakai `noindex`. | `app.kezoven.com` | `3011` |
| [`kezoven-api`](../kezoven-api/AGENTS.md) | FastAPI, antrean dan pipeline video, progres, serta artefak. Workbench internal ada di `static/`. | `api.kezoven.com` | `8000` |

Kezoven Desk berada di root workspace (`/root/kezoven` pada checkout ini). Ketiga folder kode berada langsung di bawahnya dan memiliki Git sendiri. Branch lokal API adalah `master`, sedangkan app dan web memakai `main`. Remote anak belum disetel, jadi tautan kode di dokumen ini dan di [kontrak API](API_CONTRACTS.md) merujuk langsung ke checkout lokal. Semua perubahan yang membutuhkan spesifikasi dimulai di [OpenSpec induk](../openspec/specs/).

## Alur yang sudah ada di kode

| Alur | Perpindahan pengguna dan data | Bukti implementasi |
| --- | --- | --- |
| Video Clipper | Web meneruskan URL sumber ke `/clipper` di app. App memeriksa sumber atau mengunggah file, membuat job, dan memasukkannya ke antrean. Halaman proyek membaca progres dan hasil dari API. | [Form web](../kezoven-web/src/components/public/VideoUrlHandoffForm.tsx) · [Workbench app](../kezoven-app/src/components/clipper/ClipperWorkbench.tsx) · [Rute API](../kezoven-api/app/api/routes.py) |
| Aset dan edit klip | App membaca job dan klip hasilnya. Editor bisa menyimpan pengaturan per klip dan meminta render ulang. API menyimpan status klip dan menyediakan artefaknya. | [Daftar aset](../kezoven-app/src/components/assets/AssetsLibraryWorkspace.tsx) · [Editor](../kezoven-app/src/components/clipper/ClipQuickEditDrawer.tsx) |
| Image Upscaler | Web membuka `/upscaler` di app. Input bisa berupa file lokal atau poster dari aset video. Pemrosesan gambar dilakukan di Canvas dan riwayatnya disimpan di browser. Akses poster bisa memakai API video yang sudah ada. | [Halaman web](../kezoven-web/src/app/tools/image-upscaler/page.tsx) · [Pemrosesan Canvas](../kezoven-app/src/lib/canvas-upscaler.ts) · [Penyimpanan browser](../kezoven-app/src/lib/upscaler-store.ts) |
| Auth, akun, dan billing | App menyediakan formulir dan halaman callback sementara. Akun dan saldo kredit memakai data placeholder. Tab Usage mengambil riwayat job video. | [Form auth](../kezoven-app/src/components/auth/AuthFormCard.tsx) · [Data workspace](../kezoven-app/src/lib/workspace-adapter.ts) · [Billing](../kezoven-app/src/components/billing/BillingWorkspace.tsx) |

## Data dan proses backend

- PostgreSQL menyimpan job, status tiap blok, antrean, dan klip melalui `jobs`, `job_blocks`, `job_queue`, dan `job_clips`. [Implementasi penyimpanan](../kezoven-api/app/storage/db.py)
- Orkestrator menjalankan ingestor, transcriber, curator, clip fetcher, reframer, dan renderer. Mode review dapat berhenti untuk pemilihan klip sebelum melanjutkan render. API mengirim pembaruan job melalui SSE. [Orkestrator](../kezoven-api/app/orchestrator/runner.py) · [Kontrak](API_CONTRACTS.md)
- Penyimpanan mendukung filesystem lokal dan Cloudflare R2. Compute mendukung proses lokal dan E2B. Pipeline yang menggunakan provider transkripsi atau kurasi memerlukan konfigurasi providernya. [Konfigurasi API](../kezoven-api/app/config.py) · [Panduan menjalankan](RUNBOOK.md)

## Integrasi yang masih direncanakan

Sesi lintas subdomain, identitas akun dan workspace, ledger kredit, pembayaran, serta layanan upscale eksternal masih perlu integrasi. [Keputusan dan rencana terkait](DECISIONS.md)
