# web-design-system Specification

## Purpose
Defines Kezoven's unified visual design tokens, typography pairing, surface elevation, Light/Dark theme switching, and V1 typographic wordmark for the public marketing site (`kezoven-web`).

## Requirements

### Requirement: Kezoven 90/10 Signature Brand Palette
The site SHALL apply Bright Azure (`#3B82F6`, high-contrast hover `#2563EB`, foreground `#FFFFFF`) strictly as the single signature accent across at most 10% of the viewport (primary CTAs, active indicators, focus rings, and subtle accent badges), keeping 90% of surfaces neutral in both Light and Dark themes.

#### Scenario: Primary call-to-action uses signature Bright Azure
- **WHEN** a user views any public page in Light or Dark mode
- **THEN** primary action buttons render with the Bright Azure signature accent (`#3B82F6` / `#2563EB`) and crisp `#FFFFFF` foreground contrast, while background and card surfaces remain neutral

### Requirement: Typography Pairing and Tabular Numerals
The site SHALL render headings and display titles using `Syne`, body copy and UI controls using `Poppins`, and tabular figures/timecodes using `JetBrains Mono` (`tabular-nums`).

#### Scenario: Font variables applied cleanly at root
- **WHEN** the application loads any public route
- **THEN** heading elements resolve to `Syne`, body text resolves to `Poppins`, and monospaced numeric elements resolve to `JetBrains Mono` without fallback flicker

### Requirement: Elevated Surface Geometry and Light/Dark Toggle
The site SHALL style primary cards and elevated containers with a `14px` (`0.875rem`) border radius and subtle elevation shadow paired with crisp borders, defaulting to Light mode while supporting an instant Light/Dark toggle.

#### Scenario: Switching between Light and Dark theme
- **WHEN** a visitor toggles the theme control in the public navigation
- **THEN** the root theme switches cleanly between Light and Dark elevated surface tokens without horizontal overflow or layout shift

### Requirement: V1 Typographic Wordmark
The site SHALL render the `kezoven` brand mark in `Syne` with clean spacing and optional subtle `#3B82F6` accent indicator without requiring external image logo assets.

#### Scenario: Brand mark renders in header and footer
- **WHEN** a visitor inspects the navbar or footer in either Light or Dark mode
- **THEN** the `kezoven` wordmark remains crisp, high-contrast, and links to `/`
