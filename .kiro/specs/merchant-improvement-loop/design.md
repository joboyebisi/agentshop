# Design: merchant improvement loop

## Flow
```
paste URL ──► detect (evidence) ──► import ──► TWIN (DynamoDB + OpenSearch) ──► agents search / quote / pay
                                                   ▲                               │
                                                   │                       metrics.record (DDB daily + EMF)
                                 improve.apply ◄── merchant approves ◄── improve.preview ◄── readiness recs
                                 (Woo/Shopify PUT)                          (Haiku 4.5 drafts)
                                       │
                                notify.notify (feed + email) ──► dashboard / inbox
```

## Modules (`agentmesh_common`)
| Module | Responsibility | Storage |
|---|---|---|
| `detect.py` | Platform detection with `evidence`, `hostedOn`, `cdn` | stored on the store as `detection` |
| `metrics.py` | `record(repo, storeId, kind, n)`, `series(days)` with funnel | `STORE#id / METRIC#YYYY-MM-DD` (ADD counters, `ttl`) |
| `notify.py` | `notify(...)`, `feed`, `mark_read`; email only for `EMAIL_KINDS` | `STORE#id / NOTIF#<iso>#<hex>` (`ttl` 90 d) |
| `improve.py` | `candidates`, `preview` (no writes to the store), `apply` (writes via connector) | `STORE#id / IMPROVE#<id>` (`ttl` 14 d) |

Instrumentation points: `directory.py` (impressions, searches, productViews, quotes, checkouts), `sandbox.py` (sandboxOrders),
x402 and fiat handlers (orders, revenueCents), `store-provisioner` (live/synced/failed notifications, readiness history),
`order-pusher` (order notification; email suppressed for unclaimed stores because the claim email covers it).

## API (merchant Lambda, Cognito-secured; RBAC in code)
| Route | Min role |
|---|---|
| `GET /v1/stores/{storeId}/twin` | staff |
| `GET /v1/stores/{storeId}/metrics?days=` | staff |
| `GET /v1/stores/{storeId}/notifications`, `POST .../notifications/read` | staff |
| `GET /v1/stores/{storeId}/improvements` | staff |
| `POST /v1/stores/{storeId}/improvements/preview {kind}` | admin |
| `POST /v1/stores/{storeId}/improvements/{improvementId}/apply {skus?}` | admin |

Error mapping: `nothing_to_fix`, `not_connected`, `already_applied` -> 409; `not_found` -> 404; `model_unavailable` -> 503.

## Decisions
- **Daily counters in DynamoDB, not CloudWatch queries, for the dashboard.** One `Query` returns 90 days; CloudWatch is for operators.
- **Preview and apply are separate calls.** Nothing reaches the merchant's store without a human choosing which changes to keep.
- **Description batch of 10, 2000 max tokens.** One Converse call must finish inside API Gateway's 29-second limit.
- **Brand from the store's own name, never from the model.** It is a fact we already have.
- **No GTIN generation.** GTINs are registered numbers; inventing them would break marketplace listings.
- **Shopify scope `write_products`.** Needed for apply; added to the OAuth install scopes.

## Observability (`AgentMesh-Observability`)
Metric filter per service log group (`?"ERROR" ?"Traceback" ?"Task timed out" ?"Runtime.ImportModuleError"`) into
`AgentShop/Errors LogErrors`; alarms `agentshop-logged-errors` (>=1 in 5 min) and `agentshop-api-5xx` (>=5 in 5 min) -> SNS email;
dashboard `AgentShop`; Logs Insights query "AgentShop errors". API 500s return `errorId`.
