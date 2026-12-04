# app-design-system Specification

## Purpose
Defines Kezoven's unified visual design tokens, typography pairing, surface elevation, Light/Dark theme switching, V1 typographic wordmark, and `noindex` metadata policy for the authenticated workspace (`kezoven-app`).

## Requirements

### Requirement: Kezoven 90/10 Signature Brand Palette
The workspace SHALL apply Bright Azure (`#3B82F6`, high-contrast hover `#2563EB`, foreground `#FFFFFF`) strictly as the single signature accent across at most 10% of the viewport (primary CTAs, active navigation state, focus rings, and credit progress bar), keeping 90% of surfaces neutral in both Light and Dark themes.

#### Scenario: Active tool action uses signature Bright Azure
- **WHEN** a user views any workspace screen in Light or Dark mode
- **THEN** primary actions and active navigation items use Bright Azure (`#3B82F6` / `#2563EB`) with crisp contrast while surrounding canvas and elevated panels remain neutral

### Requirement: Typography Pairing and Tabular Numerals
The workspace SHALL render headings using `Syne`, body copy and controls using `Poppins`, and tabular figures/credits/timecodes using `JetBrains Mono` (`tabular-nums`).

#### Scenario: Numeric metrics align in JetBrains Mono
- **WHEN** credit balances, job progress percentages, or clip durations render in the shell
- **THEN** they use `JetBrains Mono` with tabular numeral alignment while headings use `Syne` and labels use `Poppins`

### Requirement: Elevated Surface Geometry, Light/Dark Default, and Noindex
The workspace SHALL style elevated containers with a `14px` (`0.875rem`) border radius and subtle elevation shadow, default to Light mode with an instant Light/Dark toggle, render the `kezoven` V1 wordmark in `Syne`, and enforce `noindex, nofollow` across every route.

#### Scenario: Workspace enforces noindex and switches theme cleanly
- **WHEN** the workspace loads or a user toggles between Light and Dark themes
- **THEN** document metadata instructs `noindex, nofollow` and elevated surface tokens switch cleanly without layout shift
