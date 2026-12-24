# Spec Delta

## Purpose

Defines the shared KZ-02 visual token system, dual-theme behavior, self-hosted typography boundaries, tactile control primitives, and cross-app parity guarantees across `kizoven-app` and `kizoven-web`.

## ADDED Requirements

### Requirement: Shared Dual-Theme and Recessed Display Tokens
Both `kizoven-app` and `kizoven-web` SHALL define an identical set of CSS design tokens implementing Warm Stone Ceramic Light as default, Obsidian Dark via manual theme toggle persisted in `localStorage`, and a theme-invariant Recessed Obsidian Display layer for media and telemetry surfaces.

#### Scenario: Default ceramic light theme on first visit
- **WHEN** a user visits `kizoven-app` or `kizoven-web` without a stored theme preference
- **THEN** the application renders in Warm Stone Ceramic Light mode while media and telemetry display panels remain in the Recessed Obsidian palette

#### Scenario: Manual dark theme toggle persists across reload
- **WHEN** a user toggles the theme switch to Dark mode and reloads the page
- **THEN** the application restores Obsidian Dark mode from `localStorage` without changing layout geometry

#### Scenario: Cross-app design token parity check
- **WHEN** the CSS parity verification script runs against `kizoven-app` and `kizoven-web`
- **THEN** both apps declare identical shared KZ-02 token blocks and zero banned legacy ADR-018 classes or colors exist

### Requirement: Self-Hosted KZ-02 Typography Separation
UI text SHALL use self-hosted `Saira` variable (`125%` width for wordmark/display/H1 and `100%` width for H2/H3), `Open Gorton` restricted to short ASCII control/button/badge/navigation labels, `IBM Plex Sans` for body copy, and `IBM Plex Mono` with `tabular-nums` for numeric readouts, keeping export subtitle fonts isolated.

#### Scenario: Tabular numeric readouts
- **WHEN** credit balances, durations, or timecodes are displayed in the UI
- **THEN** they render in monospace with `tabular-nums` alignment so values do not jitter on updates

#### Scenario: Export subtitle font isolation
- **WHEN** UI typography tokens are loaded in either frontend app
- **THEN** the UI font stack never substitutes or alters the pinned export subtitle font assets under `kizoven-app/public/fonts/`

### Requirement: Tactile Hardware-Hybrid Primitives and Reduced Motion
Shared interactive primitives SHALL expose deterministic tactile states (`hover`, `active`, `focus-visible`, `disabled`, `invalid`) with selective Electric Violet primary and Cyber Lime accent emphasis, and MUST honor `prefers-reduced-motion: reduce`.

#### Scenario: Keyboard focus visibility
- **WHEN** a user navigates interactive controls via keyboard
- **THEN** a visible `2px` focus ring with `2px` offset renders unclipped around the active control

#### Scenario: Reduced motion preference respected
- **WHEN** the user environment enables `prefers-reduced-motion: reduce`
- **THEN** keycap travel translations and non-essential transitions are disabled while all controls remain functional
