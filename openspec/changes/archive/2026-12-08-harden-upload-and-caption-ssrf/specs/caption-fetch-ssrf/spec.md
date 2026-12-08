# caption-fetch-ssrf Specification

## Purpose

Enforces hop-by-hop anti-SSRF validation and strict redirect hop limits when fetching external subtitle/caption tracks so HTTP redirects cannot reach private, loopback, or metadata endpoints.

## ADDED Requirements

### Requirement: Hop-by-hop anti-SSRF validation on caption HTTP redirects

External caption HTTP fetching SHALL disable automatic redirect following, resolve each `3xx` `Location` header relative to the current request URL, and validate every redirect target against the external URL anti-SSRF policy (using the active DNS resolver) before issuing the subsequent HTTP request.

#### Scenario: Caption redirect to loopback or metadata endpoint blocked before connecting

- **WHEN** caption fetching receives a `302` redirect from a valid public URL toward `http://127.0.0.1/...`, `http://169.254.169.254/...`, an internal hostname, or a non-HTTP scheme
- **THEN** the redirect target is rejected before any HTTP request is issued to it, and caption fetching degrades safely to `None` without aborting job ingestion

#### Scenario: Caption redirect to another validated public HTTPS URL succeeds

- **WHEN** caption fetching receives a `302` redirect to another public HTTPS URL whose DNS records resolve exclusively to public IPs and responds with `200 OK` JSON3 captions
- **THEN** the fetcher follows the validated redirect and returns parsed coarse captions

### Requirement: Bounded redirect hops for caption HTTP fetching

External caption HTTP fetching SHALL enforce a bounded maximum redirect hop limit (default `5` hops) and fail safely on missing `Location` headers or redirect chains exceeding that limit.

#### Scenario: Redirect loop or excessive redirect chain fails safely

- **WHEN** caption fetching encounters a `3xx` response without a `Location` header or more than `5` consecutive redirects
- **THEN** caption fetching aborts the redirect chain immediately and degrades safely to `None` without hanging or making unbounded requests
