# Memori kerja Kizoven

## Titik lanjut

- Pemetaan brownfield dan visi produk sudah tercatat. Mulai dari [peta sistem](SYSTEM_ARCHITECTURE.md) untuk melihat kondisi kode, atau [visi produk](PRODUCT_VISION.md) untuk menilai arah fitur.
- Periksa perubahan OpenSpec aktif dengan `openspec list` dari root repositori Kizoven; daftar dapat berubah sejak catatan ini diperbarui.
- Uji Clipper E2E dari browser sampai unduhan masih terbuka. Catatan verifikasi sebelumnya menyebut suite API penuh (`93 passed`) dan `npm run check` (`kizoven-app` & `kizoven-web`) lulus; status terbaru perlu dikonfirmasi saat perubahan menyentuh area tersebut. Lihat [catatan QA](EVAL_&_QA_GATES.md).
- Sesi lintas subdomain, kredit, dan pembayaran masih perlu integrasi. [Kontrak dan batas saat ini](API_CONTRACTS.md#batas-kontrak-saat-ini)

## Mencatat kelanjutan kerja

Perbarui titik lanjut saat pekerjaan berpindah tahap. Simpan ide dan temuan yang belum dibahas di [inbox](../INBOX.md). Tautkan keputusan, spesifikasi, atau hasil QA di tempat asalnya.

[Memori proyek pra-konsolidasi] dahulu disimpan dalam arsip repo anak; arsip itu tidak tersedia pada checkout monorepo saat ini. Riwayat rencana/keputusan yang dirujuk tetap perlu dibandingkan dengan kode aktual sebelum dianggap berlaku.
