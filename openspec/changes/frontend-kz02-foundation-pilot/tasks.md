# Tasks

## 1. Shared KZ-02 Global CSS, Fonts & Parity Guards

- [x] 1.1 Write identical KZ-02 Hard Spec design tokens (`globals.css`) in both `kizoven-app` and `kizoven-web` (Warm Stone Ceramic Light, Obsidian Dark, Recessed Display Layer, Electric Violet `#6325E8`, Cyber Lime `#BCF000`, `E0–E4` elevation, `prefers-reduced-motion`) and add `scripts/check-css-parity.mjs` verifying cross-app token equality.
- [x] 1.2 Wire self-hosted UI fonts (`@fontsource-variable/saira` with `wdth=125%`/`100%`, `Open Gorton` via `next/font/local`, `@fontsource/ibm-plex-sans`, `@fontsource/ibm-plex-mono`) in `kizoven-app/src/app/layout.tsx` and `kizoven-web/src/app/layout.tsx`, plus build the shared KZ-02 `KizovenLogo` component; verify `npm run legacy:check && npm run typecheck` passes in both apps.

## 2. Extensible Bilingual i18n (`EN` + `ID`) & Error Localization

- [x] 2.1 Upgrade `src/i18n/request.ts` in `kizoven-app` and `kizoven-web` to resolve `kizoven_locale` cookie against `SUPPORTED_LOCALES = ["en", "id"]` with `"en"` fallback, create matching `messages/en.json` and `messages/id.json` catalogs, and add `scripts/check-i18n-parity.mjs` verifying identical key trees plus anti-jargon `copy:check`.
- [x] 2.2 Implement `kizoven-app/src/lib/error-messages.ts` mapping known backend `error_code` values to localized translation keys and add unit test coverage verifying `en` and `id` resolution.

## 3. Shared Tactile Hardware-Hybrid Primitives & In-Repo Design Lab

- [x] 3.1 Restyle shared `shadcn` (`@base-ui/react`) primitives (`button`, `input`, `textarea`, `select`, `checkbox`, `switch`, `slider`, `tabs`, `badge`, `progress`, `alert`, `card`, `collapsible`, `dialog`, `alert-dialog`, `drawer`, `tooltip`) to KZ-02 Tactile Hardware-Hybrid specs and add reusable `DisplayPanel` (`Recessed Obsidian Display`) in `kizoven-app` and `kizoven-web`.
- [x] 3.2 Build the temporary dev-only `/design-lab` specimen page in `kizoven-app` showcasing Warm Stone/Obsidian surfaces, typography scale, interactive keycaps, form controls, badges/progress, and a Recessed Obsidian Display specimen, and verify `typecheck` & `lint` pass.

## 4. Pilot P1: Workspace AppShell & Clean-Slate Auto Clipper

- [x] 4.1 Build the clean-slate personal `AppShell` (`224px` collapsible desktop sidebar / `64px` rail / mobile drawer `<=767px`, 4 menus `Auto Clipper`/`Assets`/`Billing`/`Account`, `56px` sticky header with integer `CR` link, Theme Switcher, `EN`/`ID` Locale Switcher, Account menu) and wire it into `kizoven-app/src/app/(workspace)/layout.tsx`.
- [x] 4.2 Build the clean-slate Pilot P1 `Auto Clipper` workbench at `kizoven-app/src/app/(workspace)/clipper/page.tsx` (`Source` URL + resumable upload intake UI, `Auto`/`Review` segmented keycaps, primary preset, collapsed 9-option Advanced Settings disclosure, separate analysis vs clip export credit estimation, and Recessed Obsidian 2-Engine monitor & candidate preview states) and verify `typecheck`, `lint`, `legacy:check`, `css:parity`, `i18n:parity`, and sequential `next build` pass in both apps.

## 5. Real Visual Verification (Playwright Desktop & 375px)

- [x] 5.1 Run a local Next.js server for `kizoven-app`, capture real Playwright screenshots of `/design-lab` and `/clipper` across `1280px` desktop and `375px` mobile, Light and Dark themes, and `EN` and `ID` locales, inspect every screenshot for proportion, contrast, zero nested-box clutter, and zero horizontal overflow, fix any visual defects found, and save final proof screenshots in the conversation artifact directory.

## Workflow follow-up

- Stop after Task 5.1 and await founder approval before starting Phase 2 (Full Rollout) or archiving this OpenSpec change.
