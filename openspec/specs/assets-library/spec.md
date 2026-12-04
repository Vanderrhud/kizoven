# assets-library Specification

## Purpose
Defines the universal cross-tool asset library at `/assets` inside `kizoven-app`, unifying live Video Clipper outputs from `kizoven-api` and enhanced images from `/upscaler`.

## Requirements

### Requirement: Live Cross-Tool Asset Listing and Filtering
The `/assets` route SHALL fetch live projects and clips from `kizoven-api` (`GET /api/jobs`), merge any locally saved upscaled images, and provide search, media type filtering (`All`, `Video Clips`, `Upscaled Images`, `Projects`), and status filtering (`All`, `Ready`, `In Progress`, `Needs Attention`) alongside project-grouped and flat-grid views.

#### Scenario: Filtering assets by search query and media type
- **WHEN** a creator opens `/assets` and filters by `Video Clips` or enters a keyword in search
- **THEN** only matching clips or projects remain visible without reloading the page

### Requirement: Zero-Preload Preview, Download, and Project Deletion
Asset cards on `/assets` SHALL render poster images with zero eager `<video>` mounting (`0 MB` MP4 preload) until the creator opens Quick Preview, and SHALL provide direct MP4/image download, caption copy, session navigation to `/clipper/[projectId]`, and project deletion (`DELETE /api/jobs/{id}`) with confirmation.

#### Scenario: Previewing and downloading a video clip from Assets
- **WHEN** a creator opens Quick Preview on a video clip card in `/assets`
- **THEN** the preview dialog mounts the `<video>` element on demand with playback and direct download controls

### Requirement: Universal Tool-Agnostic Empty State
When no assets exist (or filters match nothing), `/assets` SHALL display a universal empty state that invites creators to start with either Video Clipper (`/clipper`) or Image Upscaler (`/upscaler`) rather than referencing only one tool.

#### Scenario: Viewing Assets with no creations yet
- **WHEN** a creator visits `/assets` with zero projects and zero upscaled images
- **THEN** `/assets` renders a tool-agnostic empty state with direct actions to open `/clipper` and `/upscaler`
