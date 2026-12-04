# public-shell Specification

## Purpose
Defines the persistent `PublicShell` layout (`Navbar` and `Footer`), navigation behavior, Smart Auth CTA state, and mobile responsiveness for `kezoven.com` (`kezoven-web`).

## Requirements

### Requirement: Public Navbar with Nested Tools Dropdown (Opsi 1)
The `PublicShell` navbar SHALL display the `kezoven` wordmark linking to `/`, a `Tools` dropdown linking to `/tools/video-clipper`, `/tools/image-upscaler`, and `/tools`, a `Pricing` link to `/pricing`, a `ThemeToggle`, and a Smart Auth CTA area.

#### Scenario: Opening the Tools dropdown on desktop
- **WHEN** a visitor opens the `Tools` menu in the navbar
- **THEN** direct links to `Video Clipper` (`/tools/video-clipper`), `Image Upscaler` (`/tools/image-upscaler`), and `All Tools` (`/tools`) are displayed clearly

### Requirement: Smart Auth CTA Adapter
The navbar SHALL inspect the cross-subdomain session state adapter and adapt its primary authentication actions without blocking static rendering.

#### Scenario: Visitor is logged out vs logged in
- **WHEN** no active session is detected by the auth state adapter
- **THEN** the navbar displays `Sign in` and `Get Started` links targeting `app.kezoven.com` (`/login` and `/signup`)
- **WHEN** an active session is detected by the auth state adapter
- **THEN** the navbar displays a single `Open App` button targeting `app.kezoven.com`

### Requirement: Mobile Responsive Drawer Without Overflow
On viewports narrower than `768px`, the `PublicShell` navbar SHALL collapse navigation links and CTAs into an accessible mobile drawer menu with zero horizontal overflow at `375px` width.

#### Scenario: Mobile menu opens cleanly at 375px viewport
- **WHEN** a mobile visitor taps the menu trigger on a `375px` viewport
- **THEN** a clean drawer opens containing `Tools` links, `Pricing`, `ThemeToggle`, and auth CTAs with zero horizontal page scroll

### Requirement: Three-Column Public Footer and Indexable SEO Baseline
The `PublicShell` footer SHALL organize links into `Tools`, `Product` (`/pricing`, `/contact`), and `Legal` (`/legal/terms`, `/legal/privacy`, `/legal/refund`), while all copy is served through `next-intl` (`messages/en.json`) and passes copy/SEO checks.

#### Scenario: Footer links and index metadata present
- **WHEN** any public page renders inside `PublicShell`
- **THEN** the page keeps search indexing enabled (`index, follow`) and renders the 3-column footer with all required route targets
