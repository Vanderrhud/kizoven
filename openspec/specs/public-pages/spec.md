# public-pages Specification

## Purpose
Defines the V1 public marketing, SEO, Early Access pricing, contact, legal, technical crawl, and branded error routes for `kezoven.com` (`kezoven-web`).

## Requirements

### Requirement: Nested Tools Hub and Tool SEO Landing Pages
The site SHALL provide `/tools` as a lightweight hub linking to `/tools/video-clipper` and `/tools/image-upscaler`, where `/tools/video-clipper` offers a direct URL handoff to `${APP_URL}/clipper?url=...`, `/tools/image-upscaler` provides a lightweight static Before/After interactive comparison slider without API calls, and both include `SoftwareApplication` and `FAQPage` JSON-LD structured data.

#### Scenario: Video Clipper SEO page hands off URL to workspace
- **WHEN** a visitor enters a valid HTTP(S) video link on `/tools/video-clipper` and submits the action
- **THEN** the browser navigates to `${APP_URL}/clipper?url=<encodedUrl>` without making a backend processing request from `kezoven-web`

#### Scenario: Image Upscaler SEO page renders static interactive slider
- **WHEN** a visitor interacts with the Before/After slider on `/tools/image-upscaler`
- **THEN** the preview adjusts smoothly client-side using static visual elements with zero network API calls and zero horizontal overflow

### Requirement: Transparent Early Access Pricing and Contact Pages
The site SHALL serve `/pricing` with clear Early Access status explaining shared workspace credits across Video Clipper and Image Upscaler (without invented dollar prices, quotas, or unapproved paid tier tables), alongside `/contact` exposing official `support@kezoven.com` contact details, a lightweight inquiry form, and cross-links to `/pricing` and `/legal/refund`.

#### Scenario: Pricing page avoids fabricated commercial tiers
- **WHEN** a visitor views `/pricing` during Early Access
- **THEN** the page communicates shared studio credit behavior, announces upcoming paid plans without fabricated numbers, and links cleanly to `/legal/refund` and `/signup`

### Requirement: Public Legal Pages with 72-Hour Retention Disclosure
The site SHALL serve `/legal/terms`, `/legal/privacy`, and `/legal/refund` inside `PublicShell`, explicitly stating user ownership of uploaded media, third-party media processing, automatic 72-hour output retention in `/legal/privacy`, and automatic credit protection / zero-charge guarantees on system failures in `/legal/refund`.

#### Scenario: Privacy page discloses automatic 72-hour retention
- **WHEN** a user reads `/legal/privacy`
- **THEN** the page clearly documents the 72-hour automatic output file expiry window and account deletion rights

### Requirement: Crawl Metadata and Branded Error Pages
The site SHALL serve valid `/robots.txt` and `/sitemap.xml` indexing public routes, plus branded `404` and `500` recovery screens aligned with `ADR-018` open-canvas design and `Crisp & Direct` copy passing all copy and prose gates.

#### Scenario: Robots and sitemap index all V1 public pages
- **WHEN** a crawler fetches `/robots.txt` and `/sitemap.xml`
- **THEN** all active public routes (`/`, `/tools`, `/tools/video-clipper`, `/tools/image-upscaler`, `/pricing`, `/contact`, `/legal/terms`, `/legal/privacy`, `/legal/refund`) appear cleanly without `app.kezoven.com` private URLs
