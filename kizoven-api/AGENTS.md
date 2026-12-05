# AGENTS.md — Prinsip Kerja Agent (`kizoven-api`)

Dokumen ini berisi aturan kerja, batasan sistem, dan verifikasi untuk repositori backend Kizoven.

---

## 1. Rujukan

Peta sistem, kontrak API, dan prosedur operasional tercantum di `docs/SYSTEM_ARCHITECTURE.md`, `docs/API_CONTRACTS.md`, dan `docs/RUNBOOK.md` di root monorepo Kizoven. Buat, validasi, dan arsipkan seluruh perubahan OpenSpec di `openspec/` pada root monorepo. Kerjakan kode dan tes API di repo ini.

---

## 2. Prinsip Kerja Agent

1. **Proporsional terhadap Skala Perubahan**. Kerjakan dan verifikasi langsung perbaikan bug lokal atau typo. Ikuti panduan `AGENTS.md` dan OpenSpec di root monorepo bila perubahan arsitektur, skema, kontrak API, atau fitur perlu spesifikasi.
2. **Kunci *Apa* & *Batasannya*, Bebaskan *Bagaimana*-nya**: Jangan mengunci implementasi secara kaku bila ada solusi teknis yang lebih bersih dan tetap memenuhi kontrak.
3. **Kedaulatan Keputusan Produk & Bisnis**: Parameter bisnis (harga, kredit, kuota, pemilihan vendor permanen) lahir dari diskusi manusia—dilarang menyelundupkan asumsi bisnis atau fallback vendor legacy yang tidak disepakati.
4. **Batasan Nyata Produk & Infrastruktur (Wajib Dijaga)**:
   - **VPS Pure Control-Plane**: Zero-Disk media lokal pada mode `STORAGE_BACKEND=r2` (`E2B ↔ R2` langsung).
   - **Paksa IPv4**: VPS ini memiliki IPv6 egress blackhole (`R2_FORCE_IPV4=True`, `--force-ipv4` di `yt-dlp`, `AF_INET` di HTTP stack).
   - **Keamanan & Agnostik**: Anti-SSRF DNS untuk universal URL; netral-provider; agnostik bahasa & jenis konten pada STT dan Curator; komentar kode dalam Bahasa Inggris.
   - **Pisahkan UI User vs Debug Developer**: `static/` adalah workbench internal developer, bukan UI SaaS user.

---

## 3. Quality Gates (Wajib Sebelum Klaim "Selesai")

- `.venv/bin/pytest -q` seluruhnya lulus setelah edit terakhir.
- Cek endpoint `/api/...` atau pipeline nyata bila mengubah perilaku runtime/API.
- Nol API key/secret ter-hardcode (seluruh secret hanya dari `.env`).

---

## 4. Protokol Anti-Basi (*Anti-Drift*)

1. **Pointer Over Copy**: Detail mikro tetap di *Source of Truth* kode (`app/storage/db.py`, `app/contracts/schemas.py`, `app/config.py`, `app/api/routes.py`, `/openapi.json`)—jangan diduplikasi manual di Markdown.
2. **Code Wins, Doc Must Catch Up**: Selalu verifikasi kode sumber sebelum mengedit. Perbarui dokumentasi root monorepo yang terdampak bila perubahan memengaruhi alur data, kontrak, atau cara pengoperasian API yang didokumentasikan.
