# Spec Delta

## ADDED Requirements

### Requirement: Session Client Metadata Recording

The system SHALL record sanitized client metadata (`user_agent` and `ip_address`) on each persisted `auth_sessions` record created during signup, login, and Google OAuth callback.

#### Scenario: Persisting client metadata on session creation
- **WHEN** a user authenticates via `POST /api/auth/signup`, `POST /api/auth/login`, or `GET /api/auth/google/callback`
- **THEN** the system stores the request `User-Agent` (normalized and truncated to at most 512 characters, or null if absent) and client IP address (first valid address from `X-Forwarded-For`, falling back to connection peer IP) alongside the hashed session token

### Requirement: Additive Account Capability Fields on Auth Payloads

Authenticated user profile responses returned by `GET /api/auth/me`, `POST /api/auth/signup`, and `POST /api/auth/login` SHALL include additive boolean fields `notify_job_finished`, `notify_product_updates`, and `has_password` alongside existing identity fields (`user_id`, `email`, `name`, `avatar_url`, `auth_providers`).

#### Scenario: Hydrating account capabilities from auth session lookup
- **WHEN** an authenticated client calls `GET /api/auth/me`
- **THEN** the response includes `notify_job_finished`, `notify_product_updates`, and `has_password` matching the database record (`has_password: true` when an `'email'` identity exists, `false` otherwise)
