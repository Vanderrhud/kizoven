# Proposal

## Why

The experimental browser-canvas Image Upscaler is presented as an active tool across the workspace and public site, despite the Auto Clipper-first release boundary in D-011. Public pricing and refund copy also promises recurring plans that conflict with D-010's prepaid credit-only billing decision. This phase removes those creation promises while keeping access to existing browser-local images.

## What Changes

- Remove Image Upscaler creation entry points and marketing surfaces from `kizoven-app/` and `kizoven-web/`, and redirect `/upscaler` bookmarks to `/assets`.
- Preserve owner-scoped, read-only preview and download access to existing browser-local saved images in the Assets workspace, including storage under `kizoven.upscaler.assets.v2:<userId>` and its unit tests; show the local-images section only when saved items exist.
- Remove public copy that describes subscription tiers, recurring plans, or future subscription cancellation, and align pricing and refund copy with prepaid credits only.
- Keep real backend permanent account hard-delete work (`DELETE /api/account` versus the Privacy Policy erasure claim) explicitly out of Phase 1a; it is a separate Phase 1b backend change.

## Capabilities

### New Capabilities

- `workspace-tool-availability`: Defines which creation tools are available in the workspace and how saved local upscaled images remain accessible.
- `public-product-copy`: Defines public claims about available tools and credit-only billing.

### Modified Capabilities

None.

## Impact

Planned application impact is limited to workspace routes, navigation, command menu, home and Assets UI in `kizoven-app/`, and public tool routes, sitemap, navigation, home, tools index, pricing/refund copy and English messages in `kizoven-web/`. No API or dependency changes are included. The permanent account-erasure implementation and its Privacy Policy claim are deferred to Phase 1b.
