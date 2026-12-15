# workspace-tool-availability Specification

## Purpose

Defines which creation tools are available in the authenticated workspace and preserves access to user-saved browser-local images when an experimental creation tool is retired.

## Requirements

### Requirement: Workspace tool discovery reflects the release boundary
The workspace SHALL present only supported creation tools and SHALL NOT offer creation through the retired Image Upscaler.

#### Scenario: User navigates the workspace
- **WHEN** an authenticated user opens workspace navigation, the command menu, or the workspace home
- **THEN** the user can discover Auto Clipper and Assets but no Image Upscaler creation tool

#### Scenario: User follows an asset creation action
- **WHEN** a user views an asset or an existing saved local image
- **THEN** the workspace offers no action that starts or links to Image Upscaler creation

#### Scenario: User opens an old upscaler bookmark
- **WHEN** a user requests the workspace route `/upscaler`
- **THEN** the workspace redirects the user to `/assets`

### Requirement: Existing browser-local upscaled images remain accessible
The Assets workspace SHALL preserve owner-scoped read-only access to saved browser-local images on the original browser and origin, including preview and download, without providing image creation.

#### Scenario: Owner has saved local images
- **WHEN** the current user's saved images exist in browser storage under `kizoven.upscaler.assets.v2:<userId>`
- **THEN** the Assets workspace displays those images for preview and download and offers no creation CTA

#### Scenario: Owner has no saved local images
- **WHEN** the current user's saved image collection is empty or unavailable
- **THEN** the Assets workspace does not display an empty local-images section or Image Upscaler creation CTA

#### Scenario: Another owner's saved images exist
- **WHEN** browser storage contains saved images scoped to a different user identifier
- **THEN** the current user cannot view, preview, download, or delete those images through the Assets workspace
