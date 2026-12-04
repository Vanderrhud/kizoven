# Keputusan lintas repo

## Struktur workspace aktif

- **Satu monorepo di root.** `/root/kizoven` (`Vanderrhud/kizoven`) adalah monorepo tunggal yang menyatukan Kizoven Desk (`docs/`, `openspec/`) bersama `kizoven-api/`, `kizoven-app/`, dan `kizoven-web/` dalam satu riwayat Git. Setiap folder aplikasi tetap menjaga dependensi, build, test, dan `AGENTS.md` masing-masing agar isolasi runtime dan deployment tetap bersih. [Peta sistem](SYSTEM_ARCHITECTURE.md#workspace-dan-pemilik-komponen)
- **Satu OpenSpec aktif.** Pekerjaan satu komponen maupun lintas komponen yang butuh spesifikasi dimulai dan diarsipkan di root Desk. Implementasi serta tes dikerjakan di folder aplikasi pemiliknya. [Panduan OpenSpec](../AGENTS.md#openspec)
- **Visi produk dan rujukan brownfield.** [Visi produk](PRODUCT_VISION.md) menjelaskan hasil yang dituju bagi kreator. Arsitektur, kontrak, keputusan, QA, dan runbook menjadi rujukan untuk memetakan dan mengerjakan sistem yang sudah ada. Catatan dan `.git` anak pra-konsolidasi disimpan sebagai arsip historis lokal di [arsip riwayat anak](../../kizoven-archive/child-repos-git/).

## Keputusan produk yang masih dipakai

- Situs publik dan studio tetap memiliki peran terpisah. Web meneruskan pengguna ke app, dan app menggunakan API untuk pekerjaan video. [Arsitektur](SYSTEM_ARCHITECTURE.md) · [ADR-017](../../kizoven-archive/docs/adr/ADR-017-kizoven-pages-routes-and-workspace-ia.md)
- App dan web berbagi arah identitas visual. Ketentuan tiap antarmuka berada di [spesifikasi desain app](../openspec/specs/app-design-system/spec.md) dan [spesifikasi desain web](../openspec/specs/web-design-system/spec.md). [ADR-018](../../kizoven-archive/docs/adr/ADR-018-kizoven-brand-and-design-system.md)

## Riwayat keputusan

| Dokumen asal | Cakupan dan cara membacanya |
| --- | --- |
| [ADR-016](../../kizoven-archive/docs/adr/ADR-016-kizoven-platform-vision-domain-and-repo-architecture.md) | Visi platform dan rencana domain. Rencana sesi bersama, data platform, kredit, dan deployment publik masih perlu implementasi dan verifikasi. |
| [ADR-017](../../kizoven-archive/docs/adr/ADR-017-kizoven-pages-routes-and-workspace-ia.md) | Cetak biru rute V1 dan target perilaku produk. Gunakan peta implementasi dan QA untuk melihat status aktual. |
| [ADR-018](../../kizoven-archive/docs/adr/ADR-018-kizoven-brand-and-design-system.md) | Catatan identitas visual dan keputusan desain V1. |

[Catatan proyek dan mockup terdahulu](../../kizoven-archive/docs/reference/kizoven-api/) serta [indeks sebelum konsolidasi](../../kizoven-archive/docs/REPOSITORIES-before-mapping.md) disimpan sebagai riwayat. Indeks lama mencatat revisi Git untuk membuka arsip OpenSpec anak dan riwayat workspace lama.

Bila keputusan berubah, tambahkan keputusan baru dan tautkan keputusan yang digantikannya.
