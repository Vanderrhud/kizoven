# Design

## Context

See `proposal.md` for motivation. Following the F0 clean-wipe (`e3d219d`), `kizoven-app` and `kizoven-web` contain zero legacy ADR-018 UI code and have self-hosted `@fontsource-variable/saira`, `@fontsource/ibm-plex-sans`, `@fontsource/ibm-plex-mono`, MIT `Open Gorton` `.otf` files, and official `shadcn` (`@base-ui/react`) primitives installed. All visual parameters are governed by the founder-approved **Frontend Design Cheatsheet — Kizoven** (Notion) and `FRONTEND_REQUIREMENTS.md`.

## Goals / Non-Goals

**Goals:**
- Establish a single-source-of-truth KZ-02 design token block in `globals.css` shared identically between `kizoven-app` and `kizoven-web`, verified by an automated parity script.
- Wire self-hosted UI fonts with `Saira` variable `wdth=125%` (`font-stretch: 125%`) for display/H1, `Saira` `100%` for H2/H3, `Open Gorton` (`next/font/local`) strictly for short ASCII control labels, and `IBM Plex Sans`/`Mono` for body and tabular readouts.
- Provide extensible cookie-based bilingual (`en` + `id`) i18n with `kizoven_locale` cookie, automated key-parity verification, and backend `error_code` localization mapping.
- Build Tactile Hardware-Hybrid styled primitives + `DisplayPanel`, a dev-only `/design-lab` specimen page, and the Pilot P1 `AppShell` + `Auto Clipper` workspace (`/clipper`) verified by real Playwright screenshots at `1280px` and `375px` across Light/Dark and `EN`/`ID`.

**Non-Goals:**
- Full Phase 2 rollout of `Assets`, `Billing`, `Account`, `Auth`, `Quick-Fix Editor`, `kizoven-web` public pages, or Wave A–C backend API client upgrades (deferred until founder approves Pilot P1).
- Any backend (`kizoven-api`) changes, database migrations, or service restarts.

## Decisions

1. **Shared CSS Tokens + Parity Guard (`scripts/check-css-parity.mjs`)**: Because `kizoven-app` and `kizoven-web` are independent Next.js packages without a shared workspace bundler package, both `globals.css` files carry an identical delimited `/* @kizoven-tokens:start */ ... /* @kizoven-tokens:end */` block checked by a fast Node script so tokens never drift.
   - *Alternative rejected*: Introducing Turborepo/monorepo workspace transpile packages mid-pilot would add build complexity unrelated to visual verification.
2. **Offline-Safe Self-Hosted UI Fonts**: Use `@fontsource-variable/saira`, `@fontsource/ibm-plex-sans`, and `@fontsource/ibm-plex-mono` CSS imports paired with `next/font/local` for `Open Gorton` (`OpenGorton-Regular.otf`, `OpenGorton-Bold.otf`). This guarantees `next build` works offline with zero Google Fonts network dependency and ensures `Saira` variable `wdth=125%` renders reliably.
   - *Alternative rejected*: `next/font/google` for `Saira Expanded` (404 on Google Fonts) and remote build-time font fetches prone to IPv6 timeouts.
3. **Cookie-Based Extensible `next-intl` (`kizoven_locale`)**: Read `kizoven_locale` cookie in `src/i18n/request.ts` with safe fallback to `"en"` and a clean `SUPPORTED_LOCALES = ["en", "id"] as const` array. Adding future languages requires only appending a code and adding `messages/<lang>.json`. Switching locale sets the cookie client-side (`path=/; max-age=31536000; samesite=lax`) and calls `router.refresh()`.
   - *Alternative rejected*: URL prefix routing (`/en/...`, `/id/...`), which would churn existing auth/handoff links and bookmarks.
4. **Pilot P1 Interactive Preview Mode on `/clipper`**: When `/clipper` is inspected without an authenticated live job (such as during unauthenticated Playwright QA or first-time visual review), the workbench still functions cleanly against real APIs when logged in while exposing a clean state switcher in `/design-lab` and honest empty/intake + interactive mode preview states on `/clipper` without faking live backend actions.

## Risks / Trade-offs

- [Open Gorton limited ASCII charset `0x20–0x7E` + `U+2026`] → Restrict `.font-control` (`Open Gorton`) strictly to short ASCII button/badge/nav labels and ensure `IBM Plex Sans` fallback handles any accented/non-ASCII glyphs in Indonesian or future locales.
- [`copy:check` / `cspell` English rules on `messages/id.json`] → Keep `copy:check` anti-jargon active across all locales (skipping English-only spelling checks on non-English catalogs via `spell:check` scoped to `messages/en.json`) while adding strict key-parity validation across `en.json` and `id.json`.
- [Temporary `/design-lab` route in `kizoven-app`] → Mark `robots: { index: false, follow: false }` and remove in Phase F5 before production release.
