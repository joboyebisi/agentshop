# Requirements: merchant improvement loop

## Introduction
A merchant's AgentShop is a twin of their WooCommerce, Shopify or hand-built store. Merchants must see what AI agents do with it,
hear about events that need them, and fix catalogue gaps in their own store with one click, then see the effect.
Flow: **twin -> measure -> notify -> fix -> re-measure.**

## Requirement 1: Transparent twin
**User story:** As a merchant, I want to see exactly what AgentShop holds about my store and where it came from, so I can trust it.
1. WHEN a staff member or above opens the dashboard THEN the system SHALL show the source URL, the detected platform and where it is
   hosted, whether data comes from the store API or public pages, product count, last sync time and counts changed/removed.
2. WHEN platform detection runs THEN the system SHALL record human-readable evidence (for example "/products.json returned Shopify's
   product feed", "The page names its Shopify shop: x.myshopify.com", "behind Cloudflare") and show it under "How I know".
3. WHEN a sync completes THEN the system SHALL append the readiness score to a bounded readiness history.
4. IF the last sync failed THEN the system SHALL show the reason and keep the previous live catalogue unchanged.

## Requirement 2: Agent activity metrics
**User story:** As a merchant, I want to see how agents discover and buy from my shop, so I know what to improve.
1. WHEN an agent search returns the shop THEN the system SHALL count an impression; WHEN it opens a product, requests a quote, starts
   checkout or pays THEN the system SHALL count productViews, quotes, checkouts, orders and revenue in cents.
2. The system SHALL store counts per store per UTC day with a 400-day expiry, and emit the same counts as CloudWatch EMF
   (namespace `AgentShop`, metric `AgentActivity`, dimensions Kind and StoreId).
3. WHEN a staff member or above requests metrics for 1-90 days THEN the system SHALL return a daily series, totals and a funnel with
   stage-to-stage conversion rates.
4. IF recording a metric fails THEN the request being measured SHALL still succeed.

## Requirement 3: Notifications
**User story:** As a merchant, I want to be told when something happens, without being spammed.
1. WHEN a shop goes live, a sync changes the catalogue, a sync or import fails, an order or test order arrives, a shop name is claimed,
   or fixes are applied THEN the system SHALL add an item to the store's activity feed (90-day expiry).
2. WHEN the event is an order, a failed sync, a failed import or applied fixes THEN the system SHALL email the store's owners and admins
   (never staff), and fall back to the merchant email only if the store has no members.
3. WHEN an unclaimed store receives an order THEN the system SHALL send only the claim email, not a second order email.
4. WHEN a staff member or above marks items read (or all unread) THEN the system SHALL mark only items of that store.

## Requirement 4: One-click fixes
**User story:** As a store admin, I want AgentShop to fix weak listings in my real store after I approve the changes.
1. WHEN an admin or owner requests a preview THEN the system SHALL draft changes without writing anything, and store the draft
   for 14 days. Kinds: `descriptions` (products under 80 characters, at most 10 per batch) and `brand` (missing brand -> store name).
2. Description drafts SHALL use only facts the system holds (name, category, brand, attributes, price), treat merchant text as data,
   and be at least 60 characters. The system SHALL NOT generate GTINs.
3. WHEN an admin approves selected changes THEN the system SHALL write them to WooCommerce (`PUT /wp-json/wc/v3/products/{id}`) or
   Shopify (`PUT /admin/api/<version>/products/{id}.json`) using the merchant's stored connector credentials, update the twin,
   recompute readiness, mark the draft APPLIED or FAILED, and notify.
4. IF the store has no connector THEN the system SHALL refuse with `not_connected` and the UI SHALL offer to connect.
5. IF a draft was already applied THEN the system SHALL refuse to apply it again.
6. Staff SHALL be able to view drafts but not preview or apply.

## Requirement 5: Operability
**User story:** As the operator, I want errors to reach me with enough context to fix them quickly.
1. WHEN any service function logs an error, traceback, timeout or import error THEN a CloudWatch metric filter SHALL count it and an
   alarm SHALL email the operator.
2. WHEN the API returns 5 or more 5xx responses in 5 minutes THEN an alarm SHALL email the operator.
3. WHEN an unhandled exception reaches the API boundary THEN the response SHALL include an `errorId` that appears in the log line
   with the stack trace, and a saved Logs Insights query SHALL list recent errors across all functions.

## Requirement 6: Custom web domain
**User story:** As the operator, I want the site on our own domain so merchants and judges see one stable address.
1. WHEN `webDomain`, `webCertArn` and `webZoneId` are set THEN the web distribution SHALL serve the apex and `www` names over HTTPS
   with alias A/AAAA records in the zone, and links in emails SHALL use `webOrigin`.
2. The sign-in client SHALL accept callbacks from `webOrigin` and every `extraWebOrigins` entry, so older addresses keep working.