# auth-pages Specification

## Purpose
Defines the isolated authentication routes (`/login`, `/signup`, `/verify-email`, `/auth/callback`) in `kezoven-app` per ADR-017.

## Requirements

### Requirement: Isolated Sign-In and Sign-Up Routes with Handoff Preservation
The `/login` and `/signup` routes SHALL render inside `(auth)/layout.tsx` without workspace sidebar chrome, validate user input cleanly, support Google and email sign-in paths, preserve safe internal `?next=...` targets across auth links, and surface a context notice when `?next` targets `/clipper?url=...`.

#### Scenario: Arriving at login with a video clip handoff URL
- **WHEN** a user lands on `/login?next=%2Fclipper%3Furl%3Dhttps%253A%252F%252Fyoutube.com%252Fwatch%253Fv%253DdQw4w9WgXcQ`
- **THEN** `/login` renders without workspace navigation, shows a notice that their video link is ready, and preserves `next` when switching to `/signup` or proceeding to `/auth/callback`

### Requirement: Email Verification with Resend Cooldown
The `/verify-email` route SHALL display the target email address, enforce a 60-second countdown timer on email resend requests, and offer a `Use a different email` action back to `/signup`.

#### Scenario: Waiting and resending on verify-email
- **WHEN** a user lands on `/verify-email?email=creator%40kezoven.com`
- **THEN** the page shows the target email, counts down the 60-second resend timer, and allows returning to `/signup` to change the address

### Requirement: Safe Auth Callback and Redirect Sanitization
The `/auth/callback` route SHALL validate `?next=...` against open redirects (allowing only relative internal paths), handle `?error=...` states calmly, and redirect users smoothly into their workspace destination.

#### Scenario: Completing callback with a valid internal next path
- **WHEN** a user reaches `/auth/callback?next=%2Fclipper%3Furl%3Dhttps%253A%252F%252Fyoutube.com%252Fwatch%253Fv%253Ddemo`
- **THEN** `/auth/callback` validates the path and navigates cleanly into `/clipper?url=https%3A%2F%2Fyoutube.com%2Fwatch%3Fv%3Ddemo`
