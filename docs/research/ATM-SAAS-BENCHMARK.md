# Riset ATM (Amati–Tiru–Modifikasi): Benchmark 5 SaaS AI Video Clipper

- **Tanggal Riset**: 2026-11-28
- **Metode**: Inspeksi langsung via Playwright MCP (viewport `1440×900`, screenshot permanen) + penelusuran dokumentasi resmi / *help center* / spesifikasi API publik
- **Target Benchmark (5 SaaS)**:
  1. **Klipers** (`https://klipers.pro`) — SaaS lokal Indonesia
  2. **OpusClip** (`https://www.opus.pro` & `https://help.opus.pro`) — Tolok ukur global alur cepat, *virality score*, & *Clip Editor*
  3. **Vizard.ai** (`https://vizard.ai`) — Tolok ukur upload ultra-bersih & *Edit by Text*
  4. **Klap** (`https://klap.app` & `https://docs.klap.app`) — Tolok ukur kecepatan minimal-konfigurasi & model arsitektur `Task → Project → Export`
  5. **Submagic** (`https://www.submagic.co`) — Tolok ukur *preset* gaya subtitle & panel poles 3-tab
- **Lokasi Screenshot Permanen**: [`docs/research/atm-screenshots/`](atm-screenshots/) *(seluruh screenshot disimpan permanen sebagai referensi visual desain UI/UX)*.
- **Memicu ADR**:
  - `ADR-007` — Blueprint UI/UX SaaS (`auto-clipper-web` Next.js)
  - `ADR-014` — Kontrak API Poles Klip & Kesiapan SaaS di `auto-clipper` Engine

  Kedua ADR itu adalah sumber historis dari arsip repo anak pra-konsolidasi. Arsip tersebut tidak tersedia di checkout monorepo ini; lihat [ringkasan status keputusan](../DECISIONS.md#riwayat-keputusan-dan-status-rencana) untuk konteks yang dipertahankan.

---

## 1. Inventaris Bukti Screenshot & Temuan Empiris per SaaS

### 1.1 Klipers (`klipers.pro`) — SaaS Lokal Indonesia
- **Bukti Screenshot**:
  - [01-landing-viewport.png](atm-screenshots/klipers/01-landing-viewport.png) — Hero *command-box* ala ChatGPT
  - [02-landing-full.png](atm-screenshots/klipers/02-landing-full.png) — Showcase hasil 9:16, harga kredit sekali bayar, & FAQ
  - [03-mode-dropdown.png](atm-screenshots/klipers/03-mode-dropdown.png) — Interaksi tombol mode di dalam *command-box*
  - [04-docs.png](atm-screenshots/klipers/04-docs.png), [05-changelog.png](atm-screenshots/klipers/05-changelog.png), [06-tutorial.png](atm-screenshots/klipers/06-tutorial.png) — Dokumentasi, changelog fitur (Brand Kit, Sidebar pencarian fitur, Auto Pilot), & panduan 4 langkah
  - [07-auth-modal.png](atm-screenshots/klipers/07-auth-modal.png) — Modal registrasi *(terdapat verifikasi Cloudflare Turnstile; Playwright berhenti sopan di sini tanpa melewati anti-bot)*
- **Pola Menarik yang Diamati**:
  - **Pintu masuk super rendah friksi**: satu *command-box* terpusat (*"Tempel link video atau tulis ide kontenmu..."*) dengan tombol lampirkan file + pil mode (`Auto Viral`) + tombol kirim.
  - **Kategorisasi mode kerja jelas**: *Quick Process*, *Atur Manual*, *Split-Cam* (gaming/podcast), *Konten Tempel*.
  - **Alur panduan ringkas (4 langkah)**: *Input URL → Select Duration → AI Analysis → Export (edit subtitle jika perlu)*.

### 1.2 OpusClip (`opus.pro` & `help.opus.pro`) — Benchmark Utama Industri
- **Bukti Screenshot**:
  - [01-landing-viewport.png](atm-screenshots/opus/01-landing-viewport.png) & [02-landing-full.png](atm-screenshots/opus/02-landing-full.png) — Hero input link/file + 6 tab kapabilitas (*AI clipping, AI captioning, AI reframe, AI B-Roll, AI audio enhance, AI voice-over*)
  - [03-help-intro.png](atm-screenshots/opus/03-help-intro.png) & [04-opus4-overview.png](atm-screenshots/opus/04-opus4-overview.png) — Perubahan arsitektur alur OpusClip 4.0 berbasis **Recipes**
  - [08-recipes-preflight.png](atm-screenshots/opus/08-recipes-preflight.png) — Pola **Recipe** (preset sekali pilih yang dapat disimpan & dipakai ulang) + validasi *Summary guardrail* sebelum tombol `Create` aktif
  - [09-results-virality-score.png](atm-screenshots/opus/09-results-virality-score.png) — **Tampilan Halaman Hasil**: toggle **Grid View ↔ List View**, kartu skor `0–99`, urutan tertinggi ke terendah, judul klip bernomor, durasi, teks *Auto hook*, dan tombol aksi cepat
  - [05-editor-layouts.png](atm-screenshots/opus/05-editor-layouts.png), [06-editor-trim.png](atm-screenshots/opus/06-editor-trim.png), [07-editor-captions.png](atm-screenshots/opus/07-editor-captions.png), [10-manual-reframe.png](atm-screenshots/opus/10-manual-reframe.png) — **Tangkapan layar internal Clip Editor**:
    - Kiri: panel transkrip interaktif (*klik kata untuk koreksi typo*, *blok teks lalu Delete untuk memotong klip*, tombol `+ Add a section` di awal & akhir untuk memperluas dari transkrip penuh).
    - Tengah: kanvas 9:16 + toolbar mengambang (`Layout`, `Crop`, `Tracker: ON/OFF`).
    - Bawah: timeline opsional yang bisa dilipat (`Hide timeline`) + *Split* + *waveform*.

### 1.3 Vizard.ai (`vizard.ai`) — Benchmark Upload Bersih & *Edit by Text*
- **Bukti Screenshot**:
  - [01-landing-viewport.png](atm-screenshots/vizard/01-landing-viewport.png) — Hero 2 tab (*Clip a long video* vs *Create with Vizard Agent*) + input link / tombol `Upload`
  - [03-upload-page.png](atm-screenshots/vizard/03-upload-page.png) — Halaman `/upload` ultra-bersih: 1 bar link di atas, 1 kotak *drag & drop* besar di tengah, tanpa distraksi
  - [03-knowledge-base.png](atm-screenshots/vizard/03-knowledge-base.png) & [04-ai-video-editor.png](atm-screenshots/vizard/04-ai-video-editor.png) — Struktur edukasi & showcase *Edit by Text* + switch rasio aspek (`9:16`, `1:1`, `16:9`)

### 1.4 Klap (`klap.app` & `docs.klap.app`) — Benchmark Kecepatan & Model Entitas API
- **Bukti Screenshot**:
  - [01-landing-viewport.png](atm-screenshots/klap/01-landing-viewport.png) & [02-landing-full.png](atm-screenshots/klap/02-landing-full.png) — Hero minimalis 1 input (`Drop a file or paste a link` + `Generate`)
  - [03-docs.png](atm-screenshots/klap/03-docs.png), [04-tasks-api.png](atm-screenshots/klap/04-tasks-api.png), [05-exports-api.png](atm-screenshots/klap/05-exports-api.png), [06-projects-api.png](atm-screenshots/klap/06-projects-api.png), [07-styling-api.png](atm-screenshots/klap/07-styling-api.png), [08-captions-social-api.png](atm-screenshots/klap/08-captions-social-api.png)
- **Pola Arsitektur Penting yang Diamati**:
  - Pemisahan entitas yang sangat bersih: **Task** (memproses video sumber menjadi kumpulan kandidat) → **Project** (tiap klip individual lengkap dengan `virality_score` & `virality_score_explanation`) → **Export** (render ulang klip individual dengan preset gaya/watermark tanpa mengulang proses video sumber).
  - Parameter `transcription_context` untuk memberi tahu mesin STT/AI konteks topik & ejaan nama pembicara sejak awal.

### 1.5 Submagic (`submagic.co`) — Benchmark Estetika & Panel Poles Ringkas
- **Bukti Screenshot**:
  - [01-landing-viewport.png](atm-screenshots/submagic/01-landing-viewport.png) — Demo interaktif pemilih gaya subtitle bernama jelas (`Hormozi 4`, `Leon`, `Lewis`, `Adrian`, `Dan 2`, `William`) dengan pratinjau langsung
  - [02-landing-full.png](atm-screenshots/submagic/02-landing-full.png) — Alur 4 langkah dengan panel kontrol poles super ringkas 3 tab (**Style** | **Captions** | **Music**), kartu template (`Paprika`, `Velvet`, `Hush`, `Cinnabar`), *Highlight color*, dan slider *Caption size*
  - [03-magic-clips.png](atm-screenshots/submagic/03-magic-clips.png) — Showcase pemotongan podcast ke shorts

---

## 2. Matriks Kurasi Final ATM (Keputusan Bersama untuk v1 "Layak Digunakan")

Kompas produk yang disepakati: **Dinamis — default bisa super cepat (1-klik), tetapi pengguna punya ruang poles ringan terhadap hasil AI sebelum mengunduh**.

| Dimensi | Keputusan | Sumber ATM | Modifikasi Spesifik untuk Produk Kita |
| :--- | :--- | :--- | :--- |
| **Pintu Masuk & Upload** | **Adopsi + Modifikasi** | Klipers + Vizard | 1 *command-box* terpusat (paste URL atau drag-and-drop video), auto-`Probe` di latar belakang → tampilkan **Kartu Preview Video** (thumbnail, judul, channel, durasi) + 1 tombol **"Buat Klip"**. |
| **Opsi Sebelum Proses** | **Adopsi + Modifikasi** | Klap + OpusClip Recipes | Default siap jalan 1-klik (*progressive disclosure*). Drawer opsional *"Atur Gaya & Brief"* membuka: `angle_preset`, `custom_brief`, `keyterms` (istilah/nama khusus ala `transcription_context`), rentang jumlah & durasi klip dinamis dari `Probe`, mode `Langsung Render` vs `Pilih Klip Dulu`, `framing_mode`, `subtitle_preset`, `output_resolution` (`720p`/`1080p`), plus simpan favorit sebagai **Preset Saya**. |
| **Progress & Antrean** | **Modifikasi** | Semua SaaS | Terjemahkan 6 blok Lego backend menjadi **4 tahap ramah manusia** (*Mengambil Media → Menyimak & Transkrip → Memilih Momen → Merender Klip*) via SSE real-time. Seluruh detail blok & JSON tetap terpisah di internal workbench `:8000`. |
| **Galeri Hasil & Skor** | **Adopsi + Modifikasi** | OpusClip + Klap | Toggle **Grid / List**, player 9:16, **1 Skor Total (`0–100`) + Hook + 1 Alasan Konkret AI** *(menolak sub-skor semu `Hook/Flow/Value/Trend` karangan LLM)*, diganti dengan **Badge Fakta Nyata `🔥 Puncak Replay`** jika klip beririsan dengan `heatmap_peaks` asli video. Dilengkapi tombol **Copy Caption & Hashtags** 1-klik, **Download MP4**, tombol **"Poles Klip"**, dan halaman **History Klip** lintas job (`GET /api/clips`). |
| **Ruang Poles Klip (v1)** | **Adopsi Ringan + Modifikasi** | Submagic + OpusClip + Klap | Drawer/halaman *"Poles Klip"* 2 tab ringkas (tanpa NLE multi-track & tanpa manual crop box X-axis):<br>1. **Tab Gaya**: ubah `subtitle_preset`, `framing_mode` (`single_smart` ↔ `fit_blur`), `output_resolution` (`720p`/`1080p`).<br>2. **Tab Teks & Potong**: koreksi typo kata subtitle & geser batas `start`/`end` (± beberapa detik) lewat teks transkrip.<br>1 tombol **"Terapkan & Render Ulang Klip Ini"** yang hanya menjalankan ulang blok hilir yang terdampak untuk 1 `clip_id`. |
| **Identitas Merek** | **Modifikasi Fleksibel** | — | Seluruh nama produk, logo, tagline, & metadata ditaruh di **1 file konfigurasi tunggal** (`src/config/brand.ts`) agar dapat diganti kapan saja sebelum live. |

### Fitur yang Sengaja **Ditolak / Diparkir** (Bukan Scope v1)
- **Manual Crop Box X-axis per-shot** *(ditunda karena struktur `CropPlanArtifact` bersifat multi-shot; `fit_blur` menjadi penyelamat 1-klik untuk kasus frame lebar/screen-share, dan akurasi `single_smart` akan dikalibrasi lewat uji lintas genre terlebih dulu)*.
- **Sub-skor LLM 4 dimensi (`Hook / Flow / Value / Trend`)** *(ditolak agar tidak menciptakan ilusi angka presisi tanpa sinyal tren real-time)*.
- **Lapisan Komersial / Live Publik**: halaman pricing, sistem kredit/billing, QRIS/Mayar/Stripe, auth multi-tenant kompleks, team workspace.
- **Fitur Bloat / Ekspansi Lanjutan**: AI Avatar, AI Voiceover/Dubbing, Auto-Scheduler ke TikTok/IG/YouTube, Auto-Pilot pantau channel, AI B-Roll Stock Generator penuh, XML Export Premiere/DaVinci, dan NLE multi-track di browser.
