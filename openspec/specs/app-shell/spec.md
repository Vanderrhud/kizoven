# app-shell Specification

## Purpose
Defines the zero-redundancy `AppShell` workspace navigation, Credit Widget, User Avatar Menu toggles, Global Job Indicator, and Auth route-group chrome isolation for `app.kizoven.com` (`kizoven-app`).

## Requirements

### Requirement: Zero-Redundancy V1 Workspace Navigation
The `AppShell` navigation SHALL expose strictly the locked V1 routes: `Home` (`/`), `Tools` (`Video Clipper` `/clipper`, `Image Upscaler` `/upscaler`), and `Workspace` (`Assets` `/assets`), omitting `/projects` and `/settings` from V1 navigation, and highlighting the active route with the `#3B82F6` accent.

#### Scenario: Sidebar displays exact V1 navigation and active state
- **WHEN** an authenticated user navigates between `/`, `/clipper`, `/upscaler`, and `/assets`
- **THEN** only those four primary routes appear in the main navigation and the matching route displays the active `#3B82F6` state

### Requirement: Mobile Responsive Drawer Without Overflow
On viewports narrower than `1024px`, `AppShell` SHALL collapse the desktop sidebar into a compact top header and accessible drawer navigation with zero horizontal overflow at `375px`.

#### Scenario: Mobile drawer opens cleanly at 375px
- **WHEN** a user opens the workspace on a `375px` mobile screen and taps the navigation trigger
- **THEN** the navigation drawer opens with full access to `Home`, `Video Clipper`, `Image Upscaler`, `Assets`, Credit Widget, and Account actions without horizontal page scroll

### Requirement: Collapsible Desktop Sidebar Flow
On desktop viewports (`>= 1024px`), `AppShell` SHALL keep the standalone `kizoven` wordmark clear on the left and allow the user to collapse and re-expand the sidebar cleanly without losing access to navigation or Account actions.

#### Scenario: Collapsing and expanding the desktop sidebar
- **WHEN** a user clicks the sidebar collapse toggle in the sidebar footer on desktop
- **THEN** the sidebar collapses smoothly to free full horizontal studio space while exposing a clean expand toggle on the far right of the topbar alongside Account actions

### Requirement: Credit Widget and User Avatar Menu Toggles
The `AppShell` footer/sidebar bottom SHALL include a Credit Balance widget linking to `/billing` and a User Avatar Menu containing a 1-click **Theme toggle** (`Light`/`Dark`), a 1-click **Language switcher** (wired to locale state), an `Account` link (`/account`), and a `Sign out` action.

#### Scenario: Toggling theme and navigating to billing or account
- **WHEN** a user opens the User Avatar Menu
- **THEN** they can switch Light/Dark theme or UI language in one click, open `/account`, or trigger sign-out, while clicking the Credit Widget navigates to `/billing`

### Requirement: Global Job Indicator
The `AppShell` SHALL provide a subtle Global Job Indicator slot when a background job is active, linking directly to `/clipper/[projectId]`.

#### Scenario: Active job indicator navigates to workspace
- **WHEN** a background processing job is running inside the workspace
- **THEN** the Global Job Indicator displays the active status and navigates to `/clipper/[projectId]` when clicked

### Requirement: Auth Route Chrome Isolation
Routes belonging to authentication (`/login`, `/signup`, `/verify-email`, `/auth/callback`) SHALL render without the `AppShell` workspace sidebar or Credit Widget.

#### Scenario: Auth route renders clean minimal chrome
- **WHEN** a visitor loads `/login` or `/signup`
- **THEN** only the centered authentication layout renders without workspace navigation chrome
