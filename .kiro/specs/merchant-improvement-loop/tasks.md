# Tasks: merchant improvement loop
Legend: [x] built and tested · [~] built, not exercised against AWS · [ ] not built

- [x] 1. Detection evidence and `hostedOn` (Req 1.2). Test: `test_detect_explains_shopify_behind_cloudflare_on_own_domain`.
- [x] 2. `metrics.py` daily counters, EMF, funnel (Req 2). Tests: `test_metrics_*`.
- [x] 3. Instrument directory, sandbox, x402, fiat, provisioner (Req 2.1, 1.3).
- [x] 4. `notify.py` feed, mark read, email rules (Req 3). Tests: `test_notify_*`, `test_pusher_sends_claim_email_for_unclaimed_store_once`.
- [x] 5. `improve.py` candidates, preview, apply for WooCommerce and Shopify (Req 4). Tests: `test_apply_*`, `test_description_preview_*`.
- [x] 6. Merchant API routes with RBAC (Req 1.1, 2.3, 3.4, 4.6). Tests: `test_routes_*`.
- [x] 7. CDK: routes in `api-stack.ts`; Bedrock + connector secret read for the merchant Lambda; SES for the provisioner.
- [x] 8. `AgentMesh-Observability` stack: metric filters, alarms, dashboard, saved query; `errorId` on 500s (Req 5).
- [x] 9. Dashboard UI: activity funnel and chart, notifications, twin, one-click fixes with before/after review.
- [~] 10. Live check against a connected WooCommerce/Shopify store (needs a merchant test store with write access).
- [ ] 11. Weekly digest email (activity summary + top fix). Deferred: daily feed covers it for now.
- [ ] 12. Scheduled re-measure: readiness delta a week after a fix, shown next to the applied improvement.
- [x] 13. Custom domain shopagent.tech: CloudFront aliases, ACM (us-east-1), Route 53 records, Cognito callbacks (Req 6). Deployed; apex, www, dashboard and /s/ routes return 200; callbacks verified.
