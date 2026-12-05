# AGENTS.md — Prinsip Kerja Agent (`kizoven-app`)

Repositori ini adalah frontend aplikasi terautentikasi **`app.kizoven.com`** (`noindex` penuh, berjalan lokal di port `:3011`).

## Rujukan Utama

- Buka `docs/DECISIONS.md` di root monorepo Kizoven untuk ADR-017 tentang rute studio dan ADR-018 tentang desain bersama. ADR-016 mencatat rencana platform dan domain yang ditunda.
- Kontrak API Backend Live: `http://127.0.0.1:8000/openapi.json` (`kizoven-api`)
- Buat, validasi, dan arsipkan seluruh perubahan OpenSpec di `openspec/` pada root monorepo. Kerjakan kode dan tes studio di repo ini.

## Frontend Arsenal Guidance (Wajib Dimaksimalkan)

Saat merancang dan mengimplementasikan UI, manfaatkan seluruh senjata terpasang secara maksimal dan proporsional alih-alih membuat komponen dasar dari nol:

- **Primitif UI**: Gunakan komponen `shadcn/ui` (`@base-ui/react`: `Button`, `DropdownMenu`, `Drawer`, `Dialog`, `Tabs`, `Tooltip`, `Popover`, `Card`, `Badge`, `Switch`, `Slider`, `Select`, `Skeleton`, dll.) di `src/components/ui/`.
- **Motion & Rasa Hidup (Open Arsenal — Bukan Batas Atas)**: Gunakan komponen asli `@magicui` & `@motion-primitives` yang sudah terpasang di `src/components/ui/` (_Core Effects Kit_: `border-beam`, `border-trail`, `shine-border`, `magic-card`, `spotlight`, `tilt`, `shimmer-button`, `magnetic`, `text-shimmer`, `text-loop`, `animated-shiny-text`, `blur-fade`, `number-ticker`, `sliding-number`, `dot-pattern`, `scroll-progress`, `image-comparison`, `animated-list`, `progressive-blur`), serta `motion/react`, `tw-animate-css`, dan `@lottiefiles/dotlottie-react`. **Kit terpasang bukan batas akhir** — setiap kali merancang layar atau interaksi baru, proaktiflah mengecek katalog (`npx shadcn@latest list @magicui` / `@motion-primitives` / `@react-bits`) dan menarik komponen tambahan yang paling cocok alih-alih terpaku hanya pada file yang sudah ada atau menulis efek dari nol.
- **UX Power-Tools**: Gunakan `sonner` (toast), `cmdk` (`Cmd+K`), `react-hotkeys-hook`, `nuqs` (URL state), `zod` + `react-hook-form`, `recharts` + `@tanstack/react-table` + `@tanstack/react-virtual`, `react-resizable-panels`, `lucide-react`, `@icons-pack/react-simple-icons`, dan `next-intl`.
- **Verifikasi Responsif**: Uji `npm run check`, `npm run build`, serta tata letak desktop dan mobile (`375px`) bebas overflow horizontal.

## Quality Gates Wajib

- `npm run check` (`typecheck`, `lint`, `format:check`, `spell:check`, `copy:check`, `prose:check`) lulus dengan `0` error.
- `npm run build` lulus dengan `0` error.
- Seluruh string UI berada di `messages/*.json` (`next-intl`), bebas jargon teknis, dan menjaga `0 MB` MP4 preload di daftar klip/aset.
