# Spec Delta

## Purpose

Defines the clean-slate personal workspace `AppShell`, dev-only In-Repo Design Lab specimen page, and Pilot P1 `Auto Clipper` workbench UI in `kizoven-app` for visual sign-off before Phase 2 rollout.

## ADDED Requirements

### Requirement: Personal Workspace AppShell Geometry
`kizoven-app` workspace routes SHALL render inside a personal `AppShell` featuring a `224px` collapsible desktop sidebar (`>=1280px`) transitioning to a `64px` icon rail (`768px–1279px`) and a mobile navigation drawer (`<=767px`), a `56px` sticky header with integer `CR` credit link, theme toggle, locale toggle, and account menu, exposing only the four real navigation items (`Auto Clipper`, `Assets`, `Billing`, `Account`).

#### Scenario: Desktop sidebar collapse persists locally
- **WHEN** a desktop user collapses the `224px` workspace sidebar into the `64px` rail and reloads
- **THEN** the collapsed rail state is restored from `localStorage` and tooltips label each icon item

#### Scenario: Mobile viewport navigation drawer
- **WHEN** a user opens `kizoven-app` at `375px` width and taps the navigation trigger
- **THEN** the mobile drawer opens with at least `44px` row touch targets, closes upon navigation, and causes zero horizontal page overflow

### Requirement: Dev-Only In-Repo Design Lab Specimen
`kizoven-app` SHALL expose a temporary `/design-lab` specimen route in non-production inspection builds displaying the full Warm Stone Ceramic / Obsidian palette, typography scale, tactile primitives, and Recessed Obsidian `DisplayPanel` anatomy.

#### Scenario: Visual specimen inspection across themes and locales
- **WHEN** `/design-lab` is loaded in Light or Dark theme and in `EN` or `ID` locale
- **THEN** all surface layers, keycap button variants, form inputs, status badges, and recessed obsidian display frames render cleanly at both `1280px` and `375px`

### Requirement: Clean-Slate Auto Clipper Pilot Workbench
The `/clipper` workspace route SHALL present a clean-slate KZ-02 Auto Clipper intake, configuration, and recessed obsidian 2-Engine monitor honoring backend enums, `Auto`/`Review` mode defaults, collapsed-by-default 9-option advanced settings, separate analysis vs clip export cost estimation, and truthful status states without fabricated ETAs or unsupported options.

#### Scenario: Advanced settings default disclosure
- **WHEN** a user loads `/clipper` before submitting a job
- **THEN** primary source intake, `Auto`/`Review` mode, and main preset controls are visible while the 9 advanced configuration options remain collapsed inside a disclosure panel summarizing active choices

#### Scenario: Recessed obsidian two-engine monitor representation
- **WHEN** the workspace displays active processing telemetry on `/clipper`
- **THEN** Engine 1 sequential analysis stages and Engine 2 parallel per-clip export summary render inside a Recessed Obsidian `DisplayPanel` without fabricated ETAs or unsupported features
