# Tasks

## 1. Retire workspace Image Upscaler creation and preserve saved images

- [x] 1.1 Remove the `/upscaler` creation page, workspace navigation and command-menu entries, and workspace home card; verify no workspace creation route, menu item, or home link targets `/upscaler` and `/upscaler` redirects to `/assets`.
- [x] 1.2 Remove all Image Upscaler creation links and CTAs from `AssetsLibraryWorkspace.tsx`, including header, empty-state, saved-image section, and clip-poster actions; verify no asset action offers creation.
- [x] 1.3 Preserve owner-scoped reads, preview, download, and deletion for saved browser-local images in `upscaler-store.ts` and `AssetsLibraryWorkspace.tsx`; show the section only when saved items exist, retain `upscaler-store.test.ts`, and verify its tests cover user isolation and storage behavior.
- [x] 1.4 Remove `ImageUpscalerWorkbench.tsx` and `canvas-upscaler.ts` only after a repository-wide reference search confirms they are unused; verify no imports or references remain and run the relevant `kizoven-app` unit tests.
- [x] 1.5 Remove obsolete app message keys and marketing copy for Image Upscaler creation while retaining strings needed to render existing saved images; verify message-key usage and `kizoven-app/` `npm run check` including `copy:check`, Vale `prose:check`, cspell `spell:check`, ESLint, Prettier, and `tsc`.

## 2. Remove public Image Upscaler marketing surfaces

- [x] 2.1 Remove the `/tools/image-upscaler` landing page and sitemap entry; verify the route is absent from generated sitemap paths and public links do not target it.
- [x] 2.2 Remove Image Upscaler links and content from `PublicShell.tsx`, `HomeShowcase.tsx`, and the tools index; remove `BeforeAfterPreview.tsx` if it has no remaining references, verifying no imports or active-tool claims remain.
- [x] 2.3 Remove obsolete public English message keys for the Image Upscaler page, navigation, and home showcase, and remove active Image Upscaler claims from legal copy while preserving the separate Privacy Policy account-erasure statement for Phase 1b; verify remaining message-key consumers and public legal claims.
- [x] 2.4 Run `kizoven-web/` `npm run check`, verifying `copy:check`, Vale `prose:check`, cspell `spell:check`, ESLint, Prettier, and `tsc` all pass.

## 3. Align public pricing and refund copy with prepaid credits

- [x] 3.1 Update pricing page messages and metadata in `kizoven-web/messages/en.json` to describe prepaid credits without subscriptions, recurring plans, tiers, or future recurring billing; verify the rendered `/pricing` content and metadata.
- [x] 3.2 Update refund descriptions and section messages in `kizoven-web/messages/en.json` to describe credit returns without subscription cancellation or renewal promises; verify the rendered `/legal/refund` content and metadata.
- [x] 3.3 Search public source and English messages for subscription and recurring-plan claims and resolve any relevant hits; verify public pricing and refund copy conforms to D-010. Keep the Privacy Policy erasure claim unchanged for Phase 1b.

## 4. Integration and documentation

- [x] 4.1 Review the complete implementation diff and search `kizoven-app/` and `kizoven-web/` for dead Image Upscaler routes, links, creation CTAs, and public subscription promises; verify saved local images remain accessible only to their owner on the original browser and origin.
- [x] 4.2 Update `docs/living/PRODUCT.md` if the implemented product behavior changes the documented release boundary, and verify the updated description matches D-011; do not change the Privacy Policy erasure claim or implement `DELETE /api/account` in this phase.
- [x] 4.3 Re-run `npm run check` from both `kizoven-app/` and `kizoven-web/` after integration fixes; verify `copy:check`, Vale `prose:check`, cspell `spell:check`, ESLint, Prettier, and `tsc` pass in both applications.
