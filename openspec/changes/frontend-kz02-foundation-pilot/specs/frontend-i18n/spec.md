# Spec Delta

## Purpose

Defines extensible cookie-based bilingual (`en` and `id`) internationalization, locale key-parity enforcement, and localized frontend error-code mapping for `kizoven-app` and `kizoven-web`.

## ADDED Requirements

### Requirement: Extensible Cookie-Based Bilingual Locale Resolution
Both `kizoven-app` and `kizoven-web` SHALL resolve the active UI locale from the `kizoven_locale` cookie against an extensible `SUPPORTED_LOCALES` registry containing `en` and `id`, falling back safely to `en` when missing or unsupported.

#### Scenario: Switching locale from English to Indonesian
- **WHEN** a user activates the language switcher and selects `ID`
- **THEN** the `kizoven_locale` cookie updates to `id` and the interface renders Indonesian messages without changing the current URL path

#### Scenario: Unsupported locale cookie value
- **WHEN** a request carries an unrecognized `kizoven_locale` value
- **THEN** locale resolution falls back to `en` without failing the page render

### Requirement: Locale Message Key Parity
All supported locale message catalogs within an application SHALL maintain identical translation key structures verified by an automated parity script.

#### Scenario: Missing key in secondary locale catalog
- **WHEN** the locale parity check runs against `messages/en.json` and `messages/id.json`
- **THEN** the check fails with the exact missing or extra key paths if the two catalogs diverge

### Requirement: Backend Error Code Localization
Frontend error handling in `kizoven-app` SHALL map known backend `error_code` values to localized messages matching the active UI locale before falling back to safe generic messaging.

#### Scenario: Known backend error code under Indonesian locale
- **WHEN** the API returns a known `error_code` such as `insufficient_credits` while the active locale is `id`
- **THEN** the UI resolves the Indonesian localized error message instead of displaying mismatched language text
