# Proposal

## Why

The legacy ADR-018 frontend visual layer has been clean-wiped in F0 so Kizoven can reconstruct its UI from a blank canvas without inheriting old visual patterns. Before building all workspace and public pages in Phase 2, Kizoven needs its shared KZ-02 design foundation, extensible bilingual i18n layer, tactile component primitives, a dev-only specimen lab (`/design-lab`), and a single representative Pilot P1 screen (`AppShell` + `Auto Clipper` workspace) verified visually via Playwright so the founder can approve the visual craft before full rollout.

## What Changes

- Introduce the shared KZ-02 design foundation (`globals.css`, Warm Stone Ceramic Light / Obsidian Dark / Recessed Obsidian Display tokens, elevation `E0–E4`, motion with `prefers-reduced-motion`, and cross-app CSS token parity verification) in both `kizoven-app` and `kizoven-web`.
- Wire self-hosted UI typography (`Saira` variable `wdth=125%`/`100%`, `Open Gorton` via `next/font/local` strictly for short control/keycap/nav/badge labels, `IBM Plex Sans`, and `IBM Plex Mono`) plus new KZ-02 brand mark (`KizovenLogo`) while keeping export subtitle fonts (`Lato-Black`, `NotoSans`) strictly separate.
- Implement extensible cookie-based bilingual (`en` + `id`) internationalization (`next-intl`) with `kizoven_locale` persistence, automated locale key-parity validation, and a frontend `error_code` localization map.
- Restyle shared `shadcn` (`@base-ui/react`) primitives into the Tactile Hardware-Hybrid language (`Button` keycap variants, `Input`, `Textarea`, `Select`, `Checkbox`, `Switch`, `Slider`, `Tabs`, `Badge`, `Progress`, `Alert`, `Card`, `Collapsible`, `Dialog`, `AlertDialog`, `Drawer`, `Tooltip`) and add a reusable `DisplayPanel` component for recessed obsidian telemetry and media surfaces.
- Add a dev-only In-Repo Design Lab (`/design-lab`) in `kizoven-app` showcasing all tokens, typography scales, tactile controls, and recessed display anatomy.
- Build the Pilot P1 workspace screens in `kizoven-app`: personal `AppShell` (`224px` collapsible desktop sidebar / `64px` rail / mobile drawer, `56px` sticky header with integer `CR` credit link, theme switcher, locale switcher, and account menu) and the clean-slate `Auto Clipper` workbench (`/clipper`) covering URL/upload intake, `Auto`/`Review` mode selection, collapsible 9-option advanced configuration, credit breakdown summary, and recessed obsidian 2-Engine pipeline monitor.

## Capabilities

### New Capabilities

- `frontend-design-system`: Shared Warm Stone Ceramic Light / Obsidian Dark / Recessed Display CSS tokens, self-hosted KZ-02 typography, tactile hardware-hybrid primitives, and cross-app token parity guards across `kizoven-app` and `kizoven-web`.
- `frontend-i18n`: Extensible cookie-based bilingual (`en` + `id`) locale resolution, message key-parity checks, and frontend `error_code` localization mapping across `kizoven-app` and `kizoven-web`.
- `workspace-clipper-pilot`: Personal workspace `AppShell`, dev-only `/design-lab` specimen page, and clean-slate `Auto Clipper` workbench pilot screen in `kizoven-app`.

### Modified Capabilities

<!-- None: existing backend and tool-availability requirements remain unchanged. -->

## Impact

- `kizoven-app/`: `src/app/globals.css`, `src/app/layout.tsx`, `src/app/(workspace)/layout.tsx`, `src/app/(workspace)/clipper/page.tsx`, `src/app/design-lab/page.tsx`, `src/i18n/`, `messages/{en,id}.json`, `src/lib/error-messages.ts`, `src/components/brand/`, `src/components/layout/`, `src/components/ui/`, `src/components/clipper/`, `scripts/`.
- `kizoven-web/`: `src/app/globals.css`, `src/app/layout.tsx`, `src/i18n/`, `messages/{en,id}.json`, `src/components/brand/`, `src/components/ui/`, `scripts/`.
- Backend (`kizoven-api/`) and `main` branch are untouched; full rollout of remaining `kizoven-app` and `kizoven-web` routes remains gated on founder approval after Pilot P1 visual inspection.
