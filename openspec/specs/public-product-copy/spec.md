# public-product-copy Specification

## Purpose

Defines accurate public claims about available Kizoven tools and billing so visitors can understand the supported product and prepaid credit model.

## Requirements

### Requirement: Public tool claims match supported tools
Public navigation, tool listings, home content, legal copy, and page metadata SHALL NOT present the retired Image Upscaler as an available creation tool.

#### Scenario: Visitor browses public pages
- **WHEN** a visitor views public navigation, the home page, or the tools index
- **THEN** the visitor sees no Image Upscaler creation offer or link to its retired public route

#### Scenario: Visitor requests retired public tool route
- **WHEN** a visitor requests `/tools/image-upscaler`
- **THEN** the route is no longer exposed as an active Image Upscaler landing page

#### Scenario: Visitor reads public legal copy
- **WHEN** a visitor reads public legal content describing Kizoven tools or processing
- **THEN** the content makes no claim that Image Upscaler creation or enhanced-image generation is an available tool

### Requirement: Public billing copy describes prepaid credits only
Public pricing and refund content SHALL describe prepaid credit-only billing and SHALL NOT promise subscriptions, recurring plans, subscription tiers, recurring charges, or subscription cancellation.

#### Scenario: Visitor reads pricing content
- **WHEN** a visitor reads pricing page content or its metadata
- **THEN** the content explains the prepaid credit model without describing subscription plans or future recurring billing

#### Scenario: Visitor reads refund content
- **WHEN** a visitor reads refund policy content or its metadata
- **THEN** the content describes applicable credit returns without promising recurring plan cancellation or renewals
