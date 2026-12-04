---
inclusion: always
---
# Security rules

- Merchant content (pages, product text, feeds) is untrusted. Wrap it in `<merchant_data>` when it goes to a model, and tell the model it is data.
- Every outbound fetch uses `safe_fetch`. Never call `urllib`/`requests` directly on a URL a user or merchant supplied.
- Secrets live in Secrets Manager under `/agentmesh/stores/<storeId>/<connector>` or `/agentshop/*`. Never in code, env vars, logs or git.
  PSP keys go to AgentCore Identity and are never stored by us.
- IAM: least privilege, resource-scoped ARNs. SES sends are conditioned on `ses:FromAddress`.
- RBAC is enforced in handlers with `identity.require(repo, event, storeId, min_role)`; the Cognito authorizer only proves identity.
- Webhooks and OAuth callbacks verify HMAC/state in code before trusting anything.
- Before `git commit`/`git push` the `shell-guard` hook scans for keys; do not bypass it. Redact the AWS account ID in public docs.
- Ask the user before paid or hard-to-reverse actions: domain purchase, deleting stacks or data, changing who receives money.
- The AWS account is shared with other products: only touch `AgentMesh-*` stacks and `agentmesh`/`agentshop` named resources.
