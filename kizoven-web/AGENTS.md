# AGENTS.md — Prinsip Kerja Agent (`kizoven-web`)

Repositori ini adalah situs marketing & SEO publik **`kizoven.com`** (`index` penuh, berjalan lokal di port `:3012`).

## Rujukan Utama

- Buka `docs/DECISIONS.md` di root monorepo Kizoven untuk ADR-017 tentang rute publik dan ADR-018 tentang desain bersama. ADR-016 mencatat rencana platform dan domain yang ditunda.
- Buat, validasi, dan arsipkan seluruh perubahan OpenSpec di `openspec/` pada root monorepo. Kerjakan kode dan tes situs publik di repo ini.

## Frontend Arsenal Guidance (Wajib Dimaksimalkan)

Saat merancang dan mengimplementasikan UI, manfaatkan seluruh senjata terpasang secara maksimal dan proporsional alih-alih membuat komponen dasar dari nol:

- **Primitif UI**: Gunakan komponen `shadcn/ui` (`@base-ui/react`: `Button`, `DropdownMenu`, `Drawer`, `Card`, `Badge`, `Input`, `Separator`, dll.) yang tersedia di `src/components/ui/`.
- **Motion & Polish (Open Arsenal — Bukan Batas Atas)**: Gunakan komponen asli `@magicui` & `@motion-primitives` yang sudah terpasang di `src/components/ui/` (_Core Effects Kit_: `border-beam`, `border-trail`, `shine-border`, `magic-card`, `spotlight`, `tilt`, `shimmer-button`, `magnetic`, `text-shimmer`, `text-loop`, `animated-shiny-text`, `blur-fade`, `number-ticker`, `sliding-number`, `dot-pattern`, `scroll-progress`, `image-comparison`, `animated-list`, `progressive-blur`) bersama `motion/react` dan `tw-animate-css`. **Kit terpasang bukan batas akhir** — saat merancang halaman atau seksi baru, proaktiflah mengecek katalog (`npx shadcn@latest list @magicui` / `@motion-primitives` / `@react-bits`) dan menarik komponen tambahan yang paling tepat alih-alih terpaku pada file lama atau menulis efek dari nol.
- **UX, Form, & Ikon**: Gunakan `sonner` (toast), `zod` + `react-hook-form`, `lucide-react`, `@icons-pack/react-simple-icons`, dan `next-intl` (`messages/en.json`).
- **Verifikasi Responsif**: Uji `npm run check`, `npm run build`, serta tata letak desktop dan mobile (`375px`) bebas overflow horizontal.

## Quality Gates Wajib

- `npm run check` (`typecheck`, `lint`, `format:check`, `spell:check`, `copy:check`, `prose:check`) lulus dengan `0` error.
- `npm run build` lulus dengan `0` error.
- Seluruh string UI berada di `messages/*.json` (`next-intl`), bebas jargon teknis, dan menjaga halaman marketing tetap ringan serta terindeks SEO.
