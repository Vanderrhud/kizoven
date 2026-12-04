# image-upscaler Specification

## Purpose
Defines the single-page Image Upscaler workbench at `/upscaler` inside `kezoven-app` per ADR-017.

## Requirements

### Requirement: Image Upload and Pick-from-Assets Input
The `/upscaler` route SHALL operate as a single-page workbench accepting PNG, JPG, or WebP files via drag-and-drop or file picker, plus a `Pick from Assets` selector that loads poster frames from live `kezoven-api` clips or built-in sample visuals.

#### Scenario: Loading an image from the Assets picker
- **WHEN** a creator opens `Pick from Assets` on `/upscaler` and chooses a clip poster or sample image
- **THEN** the selected image loads onto the workbench stage with its original dimensions displayed

### Requirement: Scale Controls, Local Enhancement, and Interactive Comparison
The `/upscaler` workbench SHALL provide `2×` and `4×` scale selection with target pixel dimensions, enhancement presets, a transparent preview-mode credit notice, an interactive Before/After `ImageComparison` slider, and a `100%` zoom inspection toggle.

#### Scenario: Comparing original and enhanced output with the slider
- **WHEN** a creator selects `2×` or `4×` and triggers enhancement on `/upscaler`
- **THEN** the workbench renders the enhanced image in the interactive Before/After comparison stage with drag slider and zoom toggle

### Requirement: Export, Save to Assets, and Session History Strip
After enhancement, `/upscaler` SHALL allow downloading the enhanced image file, saving it into the local cross-tool Assets library (`/assets`), and switching between recent session results via a bottom history strip.

#### Scenario: Saving an enhanced image and revisiting session history
- **WHEN** a creator enhances an image and saves it to Assets
- **THEN** the output appears in the session history strip and is listed under `Upscaled Images` on `/assets`
