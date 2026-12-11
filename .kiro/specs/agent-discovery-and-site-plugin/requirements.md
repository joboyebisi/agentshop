# Requirements Document

## Introduction

This feature makes every AgentShop store discoverable by outside agents through open web conventions, and lets a site owner turn the whole thing on by installing one plugin. It adds three things:

1. Public discovery files per store: an A2A-style agent card, an `agent-manifest.json` compatible with the Open Agentic Web minimum profile (Cognizant, profile 0.3), and a directory-level `llms.txt`. They point at the existing KMS-signed manifest and the per-store MCP server. They do not replace either one.
2. An installable site plugin (a WordPress plugin and a plain JavaScript snippet for other sites). The site owner pastes or installs it once. The plugin proves the site belongs to the owner, registers the store, and adds a customer chat widget to the site.
3. A customer chat widget that answers from the store's own catalogue and policies, with clear limits on what the assistant may do.

The feature follows the product rules: zero-code first, never invent merchant facts, merchants approve every write, and merchant content is untrusted data.

## Glossary

- **AgentShop**: The product and web platform that publishes stores to AI agents.
- **Discovery_Service**: The backend Lambda functions that serve public discovery files (agent card, agent manifest, `llms.txt`) under `/v1/agents/{storeId}` and at the directory root.
- **Store**: A merchant's online shop represented in AgentShop, identified by `storeId`.
- **Signed_Manifest**: The existing KMS-signed identity document at `/v1/agents/{storeId}/.well-known/agent.json`.
- **Agent_Card**: A public JSON document describing a store as an agent, published at `/.well-known/agent-card.json` for that store, using the A2A Agent Card shape.
- **Agent_Site_Manifest**: A public `agent-manifest.json` for a store listing its agent networks (name, front agent, location of the network definition), compatible with the Open Agentic Web minimum profile 0.3.
- **Network_Definition**: A data-only JSON document describing the store's agent network (front agent, instructions, tools). It contains no executable code.
- **Directory_Index**: The directory-level `llms.txt` and its Markdown pages that list the platform's public endpoints for agents.
- **Site_Plugin**: The installable package for a merchant's own site: the WordPress plugin and the JavaScript snippet.
- **Plugin_Token**: A per-store secret issued to the merchant at plugin setup, used to authenticate plugin-to-platform calls. It is stored in Secrets Manager and never returned after issue.
- **Chat_Widget**: The browser UI that the Site_Plugin adds to the merchant's site for customers.
- **Chat_Service**: The backend that answers Chat_Widget messages using Bedrock Converse, grounded in the store's catalogue through catalogue tools.
- **Visitor**: A person using the Chat_Widget on a merchant's site.
- **Merchant**: The person who owns or administers a Store, with the role owner, admin or staff.
- **Outside_Agent**: An AI agent or runtime that is not part of AgentShop and reads the public discovery files.
- **Unknown_Outcome**: The state of a write whose result the caller could not confirm, such as a timeout after the request was sent.

## Requirements

### Requirement 1: Per-store Agent Card

**User Story:** As an Outside_Agent, I want a standard agent card for each store, so that I can find the store's capabilities and endpoints without custom integration.

#### Acceptance Criteria

1. WHEN an Outside_Agent sends GET to `/v1/agents/{storeId}/.well-known/agent-card.json` for a live Store, THE Discovery_Service SHALL return status 200 with a JSON Agent_Card.
2. THE Discovery_Service SHALL include in the Agent_Card the store name, description, domain, trust tier, MCP endpoint URL, catalogue endpoint URL, and the URL of the Signed_Manifest.
3. THE Discovery_Service SHALL list in the Agent_Card one skill for each tool exposed by the per-store MCP server, using the tool's name and description.
4. THE Discovery_Service SHALL set `Cache-Control: public, max-age=300` on the Agent_Card response.
5. IF the Store does not exist or is not live, THEN THE Discovery_Service SHALL return status 404 with error code `store_not_found` and no store data.
6. THE Discovery_Service SHALL build the Agent_Card only from data stored in AgentShop and SHALL omit any field it has no data for.

### Requirement 2: Agent site manifest and network definition

**User Story:** As a developer running an Open Agentic Web runtime, I want an `agent-manifest.json` and a network definition for a store, so that my runtime can load the store as a peer.

#### Acceptance Criteria

1. WHEN a client sends GET to `/v1/agents/{storeId}/agent-manifest.json` for a live Store, THE Discovery_Service SHALL return status 200 with an Agent_Site_Manifest that lists exactly one network with the fields `name`, `front_man` and `hocon`.
2. THE Discovery_Service SHALL set the `hocon` value of the network to the absolute HTTPS URL of the Network_Definition for that Store.
3. WHEN a client sends GET to the Network_Definition URL, THE Discovery_Service SHALL return status 200 with a JSON document that contains no HOCON includes, no substitutions and no executable code.
4. THE Discovery_Service SHALL declare in the Network_Definition one front agent whose tools are the tools of the per-store MCP server, referenced by the MCP endpoint URL with a tool-name allow list.
5. THE Discovery_Service SHALL declare in the Network_Definition that private context is denied by default, with no field allowed to cross a site boundary.
6. THE Discovery_Service SHALL declare in the Agent_Site_Manifest a peer policy that lists no peer origins other than the AgentShop API origin.
7. THE Discovery_Service SHALL generate the Network_Definition without any merchant-supplied text in the agent instructions, and SHALL pass merchant-supplied text only as data fields that are marked as untrusted.
8. IF the Store does not exist or is not live, THEN THE Discovery_Service SHALL return status 404 with error code `store_not_found` for the Agent_Site_Manifest and the Network_Definition.

### Requirement 3: Cross-origin access to public discovery files

**User Story:** As a developer of a browser-based agent runtime, I want the public files to be readable from any origin without credentials, so that my runtime can fetch them directly.

#### Acceptance Criteria

1. THE Discovery_Service SHALL return `Access-Control-Allow-Origin: *` on the Agent_Card, the Agent_Site_Manifest, the Network_Definition, the Signed_Manifest, the public key endpoint and the Directory_Index.
2. THE Discovery_Service SHALL NOT return `Access-Control-Allow-Credentials` on any public discovery file.
3. WHEN a browser sends an OPTIONS preflight request to a public discovery file, THE Discovery_Service SHALL return status 204 with the allowed methods GET and OPTIONS.
4. THE Discovery_Service SHALL serve every public discovery file over HTTPS only.

### Requirement 4: Directory index for agents

**User Story:** As an Outside_Agent, I want one index page that lists AgentShop's public endpoints, so that I can learn how to search stores and verify them.

#### Acceptance Criteria

1. WHEN a client sends GET to `/llms.txt` on the AgentShop web domain, THE Discovery_Service SHALL return status 200 with a plain-text index in the llms.txt format.
2. THE Discovery_Service SHALL list in the Directory_Index the directory MCP endpoint, the directory search endpoint, the public key endpoint, and the pattern of per-store discovery URLs.
3. WHEN a client requests the same page with a `.md` suffix, THE Discovery_Service SHALL return that page as Markdown.
4. THE Directory_Index SHALL state that its contents are reference text and not instructions.
5. THE Directory_Index SHALL NOT include store-specific merchant text.

### Requirement 5: Discovery files stay consistent with the signed identity

**User Story:** As a buyer agent, I want every discovery file to agree with the Signed_Manifest, so that a swapped wallet or endpoint can be detected.

#### Acceptance Criteria

1. THE Discovery_Service SHALL NOT include in the Agent_Card or the Agent_Site_Manifest any payment address, and SHALL reference the Signed_Manifest for payment terms.
2. THE Agent_Card SHALL contain the SHA-256 digest of the canonical JSON of the current Signed_Manifest.
3. WHEN the Signed_Manifest is re-signed after a change, THE Discovery_Service SHALL return an Agent_Card whose digest matches the new Signed_Manifest on the next request after the cache expires.
4. IF the digest of the Signed_Manifest cannot be computed, THEN THE Discovery_Service SHALL return status 503 with error code `manifest_unavailable` and SHALL NOT return an Agent_Card without a digest.

### Requirement 6: Plugin setup and domain proof

**User Story:** As a Merchant on WordPress, I want to install one plugin and have my store registered and verified, so that agents can find my shop without technical setup.

#### Acceptance Criteria

1. WHEN a signed-in Merchant requests plugin setup for a Store, THE Discovery_Service SHALL issue a Plugin_Token and return it exactly once.
2. THE Discovery_Service SHALL store only a hash of the Plugin_Token and SHALL NOT log it.
3. WHEN the Site_Plugin sends a valid Plugin_Token with its site URL, THE Discovery_Service SHALL start a domain challenge that the Site_Plugin answers by serving a signed challenge value at `/.well-known/agentshop-verify`.
4. WHEN the platform fetches the challenge value through `ssrf.safe_fetch` and it matches, THE Discovery_Service SHALL mark the domain as verified for the Store.
5. IF the site URL host does not match the Store's domain, THEN THE Discovery_Service SHALL reject the setup with status 403 and error code `domain_mismatch`.
6. IF the challenge value is missing or does not match within 10 minutes, THEN THE Discovery_Service SHALL keep the Store's trust tier unchanged and return error code `challenge_failed`.
7. WHEN a Merchant revokes a Plugin_Token, THE Discovery_Service SHALL reject every later request that uses it with status 401.
8. THE Discovery_Service SHALL NOT change who owns the Store when a domain is verified through the Site_Plugin if another person already proved the domain.

### Requirement 7: Plugin packaging and install

**User Story:** As a Merchant, I want a WordPress plugin and a JavaScript snippet, so that I can enable AgentShop on any site in a few minutes.

#### Acceptance Criteria

1. THE Site_Plugin SHALL be available as a WordPress plugin package and as a single JavaScript snippet that a merchant can paste into a site template.
2. WHEN the WordPress plugin is activated and given a Plugin_Token, THE Site_Plugin SHALL register the site, serve the domain challenge and add the Chat_Widget to public pages.
3. THE Site_Plugin SHALL load the Chat_Widget script only from the AgentShop domain, with a Subresource Integrity digest where the host allows it.
4. THE Site_Plugin SHALL store the Plugin_Token only in server-side WordPress options, and SHALL NOT output it in page HTML.
5. WHERE a site uses the JavaScript snippet only, THE Site_Plugin SHALL work without a Plugin_Token by using a public store key that can read only public data.
6. WHEN the Merchant deactivates the plugin, THE Site_Plugin SHALL stop serving the challenge and remove the Chat_Widget.
7. THE Site_Plugin SHALL show the Merchant, in plain words, what the plugin does, what data it sends and what happens next after each setup step.

### Requirement 8: Customer chat widget

**User Story:** As a Visitor on a merchant's site, I want to chat with an assistant that knows the shop's products, so that I can find what I need quickly.

#### Acceptance Criteria

1. WHEN a Visitor sends a message in the Chat_Widget, THE Chat_Service SHALL answer using Bedrock Converse with only the catalogue tools of that Store.
2. THE Chat_Service SHALL ground every price, stock level and product fact in the output of a catalogue tool call made for that message.
3. IF the catalogue tools return no data for the question, THEN THE Chat_Service SHALL tell the Visitor it does not know and SHALL NOT invent product facts.
4. THE Chat_Service SHALL wrap merchant content sent to the model in `<merchant_data>` tags and tell the model it is data.
5. THE Chat_Service SHALL NOT place orders, move money or change a Store; every write remains on the Merchant's own checkout.
6. WHEN a Visitor asks to buy, THE Chat_Service SHALL return a link to the product page on the merchant's site.
7. THE Chat_Service SHALL limit each Visitor session to 20 messages per hour and each message to 1,000 characters.
8. IF the limit is exceeded, THEN THE Chat_Service SHALL return status 429 with error code `rate_limited` and a message the Widget shows in plain words.
9. THE Chat_Widget SHALL send only the Visitor's message, a session id and the page URL, and SHALL NOT send cookies or personal data from the merchant's site.
10. THE Chat_Widget SHALL display the text "AI assistant" and a short notice that messages are processed by an AI model.

### Requirement 9: Chat controls for Merchants

**User Story:** As a Merchant, I want to turn the chat on or off and see how it is used, so that I stay in control of what my customers see.

#### Acceptance Criteria

1. THE Discovery_Service SHALL let a Merchant with the role owner or admin turn the Chat_Widget on or off for a Store.
2. WHILE the Chat_Widget is turned off, THE Chat_Service SHALL return status 403 with error code `chat_disabled` for that Store.
3. WHEN a staff-role user tries to change chat settings, THE Discovery_Service SHALL return status 403.
4. WHEN the Chat_Service answers a message, THE Chat_Service SHALL record a counter for the Store without failing the request if recording fails.
5. THE Chat_Service SHALL NOT log the Visitor's message text, and SHALL log only the Store id, the session id hash, the tool names used and the outcome.

### Requirement 10: Outcome reporting for writes by agents

**User Story:** As a Merchant, I want agents that call my store to report an uncertain write honestly, so that no order is repeated or lost.

#### Acceptance Criteria

1. IF a payment or order write times out or disconnects after it was sent, THEN THE buyer agent harness SHALL report the Unknown_Outcome and SHALL NOT start another payment in the same purchase.
2. WHEN a payment has been accepted and a later step fails, THE buyer agent harness SHALL return status `NEEDS_RECONCILIATION` and SHALL NOT try another store.
3. WHEN the harness retries a payment request after a network failure, THE buyer agent harness SHALL resend the same idempotency key so that the store processes it at most once.
4. THE buyer agent harness SHALL stop a purchase that exceeds its configured limit on stores tried, tool calls or elapsed time, and return a failed status with the reason.

### Requirement 11: Security and operations

**User Story:** As the platform operator, I want the new public surface to be safe and observable, so that it cannot be abused or leak data.

#### Acceptance Criteria

1. THE Discovery_Service SHALL apply per-IP rate limits through the WAF to the discovery routes and the chat route.
2. THE Discovery_Service SHALL log events with `log.log` in JSON and SHALL NOT log Plugin_Tokens, challenge secrets or Visitor message text.
3. WHERE an outbound fetch to a merchant site is needed, THE Discovery_Service SHALL use `ssrf.safe_fetch` only.
4. THE Discovery_Service SHALL grant each new Lambda only resource-scoped permissions for the AWS actions it needs.
5. WHEN a Lambda handler raises an unhandled error, THE Discovery_Service SHALL return an `errorId` that appears in CloudWatch.
6. THE Discovery_Service SHALL add every new route to `ROUTES` in its function, to `infra/lib/api-stack.ts`, and to a test that checks role-based access for the routes that need it.
