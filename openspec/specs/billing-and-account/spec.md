# billing-and-account Specification

## Purpose
Defines the `/billing`, `/billing/success`, `/billing/cancel`, and `/account` workspace routes inside `kezoven-app` per ADR-017.

## Requirements

### Requirement: Tabbed Billing Hub in Transparent Early Access Mode
The `/billing` route SHALL render `Overview` and `Usage` tabs without inventing pricing tiers or dollar amounts, displaying current Early Access studio status in `Overview` and live project activity rows from `kezoven-api` in `Usage`.

#### Scenario: Switching between Overview and Usage tabs on Billing
- **WHEN** a creator opens `/billing` and selects the `Usage` tab
- **THEN** `/billing` displays recent studio project runs fetched from `kezoven-api` alongside a transparent preview credit note

### Requirement: Checkout Return Pages
The `/billing/success` and `/billing/cancel` routes SHALL render calm confirmation and cancellation states with direct navigation back to `/billing` and `/`.

#### Scenario: Landing on checkout success or cancel routes
- **WHEN** a creator visits `/billing/success` or `/billing/cancel`
- **THEN** the page communicates the checkout outcome clearly and provides working recovery buttons to `/` and `/billing`

### Requirement: Consolidated Account Management
The `/account` route SHALL present Profile details, Notification switches, Active Sessions with a `Sign out of all devices` confirmation dialog, and a Danger Zone `Delete Account` typed-confirmation flow.

#### Scenario: Updating preferences and inspecting Danger Zone on Account
- **WHEN** a creator toggles notification switches or opens `Delete Account` on `/account`
- **THEN** notification changes give immediate confirmation and `Delete Account` requires explicit typed confirmation before proceeding
