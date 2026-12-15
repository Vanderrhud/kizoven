# Design

## Context

See `proposal.md` for motivation. The workspace currently routes `/upscaler` to `ImageUpscalerWorkbench`, which depends on `canvas-upscaler.ts` and `upscaler-store.ts`. `AssetsLibraryWorkspace.tsx` reads the owner-scoped saved image store but also contains creation links. The web app has a dedicated `/tools/image-upscaler` page, public navigation and home/tools-index links, and English messages for the tool, pricing, and refund pages. Existing saved images are browser-local and available only on their original browser and origin.

The release boundary is defined by D-011, billing direction by D-010, incremental phase boundaries by D-012, and change planning by D-008. The relevant existing account-management spec still describes soft deactivation at `DELETE /api/account`; permanent backend erasure is outside this change.

## Goals / Non-Goals

**Goals:**

- Remove workspace and public entry points that create or promote Image Upscaler work.
- Preserve the Assets workspace's per-user loading, preview, download, and deletion of existing browser-local images, with no empty local-image section or creation CTA.
- Keep public pricing and refund claims consistent with prepaid credits and without subscription or recurring-plan promises.
- Preserve bookmark usability by redirecting the workspace `/upscaler` route to `/assets`.

**Non-Goals:**

- Implement real backend permanent account hard-delete (`DELETE /api/account`) or revise the Privacy Policy erasure claim in this phase. That work is intentionally separated into Phase 1b as its own backend change.
- Migrate or synchronize browser-local image data across browsers, origins, or accounts.
- Introduce public checkout, credit pack prices, or any new billing behavior.
- Change server-backed upscaling availability or implement Image/Video Upscaling.

## Decisions

1. **Keep `upscaler-store.ts` as the read path for existing saved images.** Remove the creation workbench and `canvas-upscaler.ts` only after confirming no remaining references. Preserve `upscaler-store.ts` and `src/lib/__tests__/upscaler-store.test.ts`; keep `AssetsLibraryWorkspace.tsx`'s owner-scoped subscription, preview/download, and deletion behavior. Remove links that lead to image creation, while retaining the local image section only when saved images exist. This avoids losing user data while retiring creation. An alternative was removing all upscaler-related code and data; that would strand browser-local saved images and conflict with D-011.

2. **Redirect the existing workspace route instead of returning a missing page.** Replace `/upscaler` page content with a clean redirect to `/assets`, covering old bookmarks without retaining a creation experience. The removed public route `/tools/image-upscaler` is no longer listed in the sitemap or public navigation; it must not remain as a landing page promising an active tool.

3. **Edit public billing messages at their source and retain unrelated policy content.** Update the pricing, legal/refund, metadata, home, tools, and navigation content backed by `kizoven-web/messages/en.json` so user-visible copy contains no subscription tiers or recurring plan claims. Do not revise the Privacy Policy erasure claim here; resolving its mismatch with soft deactivation requires the dedicated Phase 1b backend change. An alternative was changing the privacy statement in Phase 1a, but that would blur the backend boundary explicitly reserved for Phase 1b.

## Risks / Trade-offs

- [Saved local images are available only in the original browser and origin] → Keep the current local storage reader and make its scope clear in the Assets UI; do not imply cloud backup or cross-device access.
- [Removing a referenced route or translation key can leave dead links or missing messages] → Search both app source and message keys after removals; verify route targets, localization usage, and the whole-repository references before completion.
- [Pricing or refund content can retain stale subscription language in metadata or FAQ strings] → Review all pricing and refund message values and rendered page components, not only the primary page heading.
- [Privacy Policy permanent-erasure claim remains inconsistent with the existing soft-deactivation behavior during this phase] → Track that mismatch as Phase 1b scope and do not present hard deletion as implemented by this change.

## Migration Plan

1. Remove workspace creation surfaces and change `/upscaler` to redirect to `/assets`, preserving saved-image reads and operations.
2. Remove public upscaler surfaces and sitemap entry, then update pricing and refund copy.
3. Run the `kizoven-web` `npm run check` pipeline, including `copy:check`, Vale-backed `prose:check`, cspell-backed `spell:check`, ESLint, Prettier, and TypeScript checks. Also run the relevant `kizoven-app` checks and preserve/run the `upscaler-store.test.ts` unit tests.
4. Inspect the final source diff and search for remaining active-tool routes, links, copy, and subscription claims. No data migration is needed; rollback consists of reverting the application change while leaving browser-local storage intact.

## Open Questions

None.
