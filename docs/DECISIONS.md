# Keputusan lintas repo

## Struktur workspace aktif

- **Satu monorepo Kizoven.** Root repositori `Vanderrhud/kizoven` memuat dokumentasi proyek (`docs/`, `INBOX.md`), OpenSpec (`openspec/`), serta `kizoven-api/`, `kizoven-app/`, dan `kizoven-web/` dalam satu riwayat Git. Setiap aplikasi tetap memiliki dependensi, build, test, dan panduan repo sendiri. [Peta sistem](SYSTEM_ARCHITECTURE.md#workspace-dan-pemilik-komponen)
- **Satu OpenSpec di root repositori.** Perubahan berspesifikasi, baik satu komponen maupun lintas komponen, dikelola dan diarsipkan di `openspec/` pada root Kizoven. Implementasi dan tes tetap dikerjakan di folder aplikasi pemiliknya. [Indeks spesifikasi](../openspec/specs/) · [Konfigurasi OpenSpec](../openspec/config.yaml)
- **Rujukan operasional aktif.** [Visi produk](PRODUCT_VISION.md), [arsitektur](SYSTEM_ARCHITECTURE.md), [kontrak API](API_CONTRACTS.md), [QA](EVAL_&_QA_GATES.md), dan [runbook](RUNBOOK.md) merangkum tujuan, kondisi implementasi, verifikasi, dan operasi yang diketahui.

## Keputusan produk yang masih dipakai

- Situs publik dan studio memiliki peran terpisah: web meneruskan pengguna ke app, dan app memakai API untuk pekerjaan video. Ini adalah arah produk yang masih berlaku; status implementasi aktual ada di [arsitektur](SYSTEM_ARCHITECTURE.md) dan [QA](EVAL_&_QA_GATES.md). Sumber historisnya adalah ADR-017.
- App dan web berbagi arah identitas visual. Ketentuan terkini tiap antarmuka ada di [spesifikasi desain app](../openspec/specs/app-design-system/spec.md) dan [spesifikasi desain web](../openspec/specs/web-design-system/spec.md). Sumber historisnya adalah ADR-018.

## Platform hosting: belum diputuskan

Belum ada keputusan yang memilih platform hosting backend maupun penyedia/layanan database terkelola untuk deployment. AWS (termasuk RDS) dan Cloudflare termasuk kandidat yang pernah dipertimbangkan, bukan pilihan yang disetujui. Rekomendasi, audit, template, atau dukungan provider pada kode tidak menetapkan keputusan. PostgreSQL adalah mesin basis data yang dipakai implementasi backend saat ini; hal itu tidak menentukan tempat database produksi akan di-host. Dukungan Cloudflare R2 pada adapter storage juga tidak berarti hosting backend atau database telah dipilih. Catat keputusan baru di sini setelah disetujui dan diverifikasi.

## Riwayat keputusan dan status rencana

| Dokumen asal | Status dan cakupan |
| --- | --- |
| ADR-016 | **Historis; rencana belum otomatis diimplementasikan.** Mencatat visi platform dan domain. Sesi bersama, data platform, kredit, dan deployment publik memerlukan implementasi serta verifikasi sebelum dianggap tersedia. |
| ADR-017 | **Historis; blueprint, bukan bukti implementasi.** Mencatat rute V1 dan target perilaku produk. Gunakan peta implementasi dan QA untuk status aktual. |
| ADR-018 | **Historis; arah desain.** Mencatat identitas visual dan keputusan desain V1; spesifikasi OpenSpec saat ini adalah rujukan operasional desain. |

Dokumen ADR di atas serta catatan proyek/mockup terdahulu berasal dari arsip pra-konsolidasi. Jalur lama `../../kizoven-archive/` tidak tersedia di checkout monorepo saat ini, sehingga rujukan arsip di dokumentasi lama bukan tautan aktif; isi ADR tidak direkonstruksi atau dihapus dalam pembaruan ini. Riwayat repositori pra-konsolidasi dan OpenSpec anak juga merupakan konteks historis, bukan lokasi kerja aktif.

Bila keputusan berubah, tambahkan keputusan baru dan tautkan keputusan yang digantikannya.
