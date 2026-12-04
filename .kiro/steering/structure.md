---
inclusion: always
---
# Repository layout

```
services/common/python/agentmesh_common/   shared library (layer): ssrf, detect, extract, catalog, ranking, identity,
                                           directory, sandbox, metrics, notify, improve, api, repo, signing
services/<domain>/<function>/handler.py    one Lambda per folder (folder names have hyphens; tests load them by path)
services/tests/                            pytest suites; fixtures in services/conftest.py (moto DynamoDB, make_store)
agents/                                    Strands buyer/seller agents and the multi-agent harness + evals
infra/lib/*-stack.ts                       CDK stacks: CoreData, Ingestion, AgentRuntime, Trust, Payments, Fulfilment, Api,
                                           Observability, Web, Budget (eu-west-2, keep)
apps/web/                                  Next.js app: app/ pages, components/, lib/ (api, auth, brand, config)
brand/                                     logo/favicon generator and DESIGN.md (design tokens)
scripts/                                   build_layer, dev_server (local API), probes, hooks/
docs/                                      ARCHITECTURE, PAYMENTS, DEPLOYMENT, DEPLOYED, STATUS, KIRO
.kiro/specs/                               requirements (EARS), design, tasks per feature
```

- New API route: add the handler to `ROUTES` in the function, add the route in `infra/lib/api-stack.ts`, add a test that checks RBAC.
- New shared module: put it in `agentmesh_common`, rebuild the layer, and grant any new AWS permission in the stack that uses it.
- UI follows `brand/DESIGN.md`: CSS variables in `apps/web/app/globals.css`, lucide icons, serif headings, no new colour values.
