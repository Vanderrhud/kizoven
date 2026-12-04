# error-guards Specification

## Purpose
Defines the `404`, `500`, and `403` error and access guard surfaces in `kizoven-app`.

## Requirements

### Requirement: Studio Recovery States for 404, 500, and 403
The application SHALL provide a styled `not-found.tsx` (`404`), a client `error.tsx` (`500`) with a working retry trigger, and a reusable `403` access guard component exposed at `/forbidden`, each offering clear recovery navigation back to the workspace.

#### Scenario: Visiting an unknown route or restricted guard page
- **WHEN** a user navigates to a non-existent path or `/forbidden`
- **THEN** `kizoven-app` renders a calm branded recovery screen with zero unhandled crashes and direct links back to `/`
