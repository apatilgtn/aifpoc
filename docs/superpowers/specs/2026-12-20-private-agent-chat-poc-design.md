# Private agent chat POC: design

Date: 20 December 2026
Owner: Anand Patil
Status: draft for approval
Source design: "Agent harness in AI Foundry: implementation guide" (17 December 2026). This POC proves its core chain at small scale.

## 1. Intent

Most people in the organisation will not have access to AI Foundry, so they cannot use the Foundry playground. The POC builds the front door they would use instead: a private React chat app where a user signs in with Entra, asks a question, and gets an answer from an agent built in AI Foundry. The agent reads data through API Management and a read-only integration service on Container Apps.

The POC exists to prove, to the people who will approve the full build, that this chain works with **no traffic on the public internet**:

```
User (on VM) → React UI → orchestrator → APIM (agent API) → Foundry agent
                                                              ↓
                       downstream ← integration service ← APIM (tools API)
```

## 2. Goals

1. A user in the approved Entra group signs in to the React app from the access VM and gets an answer to a question about the POC subscription's Azure resources.
2. Every prompt goes UI → orchestrator → APIM → Foundry agent. Every tool call goes agent → APIM → integration service → downstream system.
3. One correlation ID ties together the APIM log, the Foundry trace and the integration service log for each question, and the log shows who asked.
4. Nothing in the chain answers from outside the virtual network.
5. Jira and ServiceNow can be added later as tool groups without changing the UI, orchestrator, APIM agent API or agent wiring. Only a service module, an OpenAPI file, an APIM API import and a tool entry are added.

## 3. Non-goals

- Cloud Lens. The React app is a new, small chat UI, not the existing BeyondHub code.
- The hosted agent, router and Foundry toolboxes from the source design (its Option C). These are a later step.
- Any write operation in any system.
- Production hardening: high availability, a second environment, CI/CD pipelines, a load test.
- Jira and ServiceNow operations in the first cut. They are designed for, and built once the user shares the details.

## 4. Anti-goals: these make the POC a failure even if it works

- Any component reachable from the internet (public endpoint on Foundry, APIM, Container Apps, Key Vault, Cosmos DB, Storage, AI Search).
- Any API key or secret in the UI, the orchestrator, the agent, environment variables, images or source. Entra tokens and managed identities only; Jira/ServiceNow secrets live in Key Vault.
- A path where a prompt or a tool call skips APIM.
- Spending past the AUD ~300 (USD 200) startup credit.

## 5. Constraints

| Constraint | Value |
|---|---|
| Tenant | `93dc571f-0e38-4e95-8b30-2add188e3958`, user is Global Administrator |
| Subscription | Azure subscription 1, `1bc9c02f-faa9-498b-a492-47830ed1dfef` (Sponsored, billed in AUD, spending limit Off) |
| Credit | Microsoft for Startups, USD 200 (about AUD 300), expires 20 March 2027. Anthropic models and Marketplace purchases are **not** covered |
| Budget alert | `budget-aifoundry-poc`, 160 in billing currency (AUD), alerts at 50/80/100% actual and 100% forecast |
| Region | Australia East for everything |
| Model | gpt-4.1-mini, version 2025-04-14, **Standard (regional)** deployment, auto-upgrade off. Confirmed available in Australia East |
| Data the Azure tools read | The POC subscription itself |
| Cost window | The costly resources run for a compressed window of about 10–14 days. Code is built and tested locally first. Everything is deleted after the demo |

## 6. Approaches considered

| | Approach | Trade-off | Outcome |
|---|---|---|---|
| A | Foundry Agent Service agent with OpenAPI tools, network injection into the VNet, Microsoft's standard private agent setup, internal APIM, internal Container Apps | Proves exactly the target chain. Needs a new Foundry account plus AI Search, Cosmos DB and Storage. About USD 250 a month | **Chosen**, time-boxed |
| B | Our own agent loop in the orchestrator, calling the model over the existing Foundry private endpoint | About half the cost, no new account. But Foundry Agent Service never calls APIM, so the core claim is not proven | Rejected |
| C | Hosted agent with router and toolboxes, as in the full source design | Highest fidelity. Adds hosted agent compute and preview toolbox features, most build effort | Later step, after A works |

Also decided in conversation:

- **One agent with three tool groups** (Azure platform, Jira, ServiceNow), not three agents. Microsoft's guidance (Azure Architecture Center agent orchestration patterns; Foundry baseline chat architecture) is to start with one agent unless there is a separate security boundary per agent, separate owning teams, or tool overload. None applies: the agent never holds downstream credentials (the integration service does), all three areas belong to Cloud Engineering, and the tool count is small. Users see one chat box either way. The answer shows a badge for the area it came from.
- **APIM is the front door for prompts and the gateway for tools**: one APIM instance, two APIs.
- **Users sign in with their own Entra account**, and access is limited to Entra users in one approved group.

## 7. Architecture

### 7.1 Network

Reuse the existing VNet `aifpoc-vnet` (10.10.0.0/16) in `rg-aifoundry-poc`. Subnets:

| Subnet | Range | Purpose | Notes |
|---|---|---|---|
| snet-private-endpoints | 10.10.1.0/24 | Private endpoints | Exists |
| snet-access | 10.10.2.0/24 | Access VM | Exists. No public IP on the VM |
| snet-agents | 10.10.3.0/24 | Foundry agent network injection | Delegated to `Microsoft.App/environments`. Used only by this Foundry account |
| snet-apim | 10.10.4.0/27 | APIM Developer, internal VNet mode | NSG with the rules APIM requires for internal mode |
| snet-aca | 10.10.5.0/24 | Container Apps environment (workload profiles, Consumption) | Delegated to `Microsoft.App/environments`. Internal load balancer |

Private DNS zones linked to the VNet:
`privatelink.cognitiveservices.azure.com`, `privatelink.openai.azure.com`, `privatelink.services.ai.azure.com` (exist), plus `privatelink.search.windows.net`, `privatelink.documents.azure.com`, `privatelink.blob.core.windows.net`, `privatelink.vaultcore.azure.net`, `privatelink.azurecr.io`, `azure-api.net` (for the internal APIM gateway host name), the Container Apps environment's default domain (wildcard A record to its static IP), and the Azure Monitor private link zones (`privatelink.monitor.azure.com`, `privatelink.oms.opinsights.azure.com`, `privatelink.ods.opinsights.azure.com`, `privatelink.agentsvc.azure-automation.net`).

Access: **Azure Bastion Developer** (free, listed for Australia East; confirm at deploy). If it is not available, fall back to Bastion Basic and delete it between sessions.

### 7.2 Components

| Component | Resource | Key settings |
|---|---|---|
| Access VM | Windows 11, B2s, in snet-access | No public IP. Auto-shutdown at 19:00 AEDT. Edge plus Azure CLI and Python installed. Used to browse the app and to run data-plane setup scripts |
| React chat UI | Container App `ca-chat-ui` | Vite + React + TypeScript, served by nginx. MSAL sign-in. Ingress reachable from snet-access only. nginx proxies `/api/` to the orchestrator inside the environment, so the browser only ever talks to the UI app (one origin, no CORS). HTTPS on the environment's default domain |
| Orchestrator | Container App `ca-chat-orchestrator` | Python, FastAPI. Validates the user's token, keeps the conversation for the current chat in memory, calls the APIM agent API, turns the streamed reply into UI events. Ingress reachable from the UI app only |
| APIM | `apim-aifpoc-<suffix>`, Developer tier, internal VNet mode | Two APIs: `agent` (front door) and `tools` (gateway). Managed identity on. Logs to Application Insights. Internal mode still requires a Standard public IP that Azure uses only for its own management traffic (port 3443, limited by the NSG to the `ApiManagement` service tag); the gateway and developer portal have no public address. Deployment takes 30–45 minutes |
| Foundry account | **New** AIServices account, projects enabled | Public network access off, local auth off, network injection into snet-agents set at creation |
| Foundry project | `aifpoc-project` | System-assigned identity. Standard agent setup (capability host) bound to Cosmos DB, Storage and AI Search |
| Model deployment | `chat-mini` | gpt-4.1-mini 2025-04-14, Standard, `NoAutoUpgrade`, capacity from available quota (start at 30K TPM) |
| Agent | `ops-assistant` | Prompt agent (Foundry Agent Service) with three OpenAPI tools: `azure_platform` now, `jira` and `servicenow` later |
| Project connection | `conn-tools-api` | Category OpenAPI, auth type project managed identity, target = APIM internal gateway `/tools`, audience = tools API app ID URI |
| Agent stores | AI Search Basic, Cosmos DB (serverless), Storage account | Private endpoints, public access off. Required by Microsoft's private standard agent setup |
| Integration service | Container App `ca-tools-service` | Python, FastAPI. Every operation wrapped by the guardrail decorator. User-assigned identity `id-tools-service`. Ingress reachable from snet-apim only. Scales to zero |
| Container registry | Premium | Private endpoint for pulls by managed identity. Pushes from the user's laptop allowed by an IP rule on the registry; no anonymous pull, no admin user |
| Key Vault | Standard, RBAC mode | Private endpoint. Holds the Jira and ServiceNow read-only credentials when they arrive |
| Monitoring | Log Analytics workspace + workspace-based Application Insights, behind an Azure Monitor Private Link Scope | APIM, Container Apps, Foundry tracing all send here |

The current Foundry account `aifpoc-foundry-eg5rxdnsksurg`, its project and private endpoint are **deleted and replaced**, because Microsoft does not support adding network injection to an existing account. Its three DNS zones and the VNet are kept. Delete only after the new account deploys successfully.

Start from Microsoft's published Bicep for "private network standard agent setup" (foundry-samples repository) for the Foundry account, project, capability host and stores, rather than writing that part from scratch. Our own Bicep in `infra/` adds APIM, Container Apps, the registry, Key Vault, monitoring, the VM, Bastion and the DNS zones, and replaces the current `infra/main.bicep`.

### 7.3 Request flow

| # | From → to | Signs in as | What happens | Logged where |
|---|---|---|---|---|
| 1 | User → UI | User, Entra (MSAL, auth code + PKCE) | Only members of `sg-aifoundry-poc-users` can get a token (assignment required on the chat API) | Entra sign-in log |
| 2 | UI → orchestrator | User's access token for the chat API | Orchestrator validates signature, issuer, audience, expiry | Orchestrator log |
| 3 | Orchestrator → APIM `agent` API | Orchestrator forwards the user's token | APIM `validate-azure-ad-token` (audience = chat API, required role `Chat.User`), rate limit per user, sets `x-correlation-id`, sets `x-user-upn` from the token | APIM log to App Insights |
| 4 | APIM → Foundry agent | APIM managed identity (role on the Foundry project that allows invoking agents; confirm the current role name, Microsoft has renamed Foundry roles) | Calls the project's Responses endpoint with the agent reference, streaming on. User UPN and correlation ID passed as metadata | Foundry trace |
| 5 | Agent → model | Inside Foundry | gpt-4.1-mini chooses a tool | Token counts in trace |
| 6 | Agent → APIM `tools` API | Project managed identity via `conn-tools-api` | APIM validates token (audience = tools API, role `Tools.Read`), rate limit, passes correlation ID | APIM log |
| 7 | APIM → integration service | APIM managed identity, token for the service's app registration | Service rejects any caller that is not APIM. Guardrails run | Service log |
| 8 | Service → downstream | `id-tools-service` managed identity (Azure); read-only accounts from Key Vault (Jira, ServiceNow, later) | Reads only | Service audit line |
| 9 | Answer → user | | Streams back through APIM and the orchestrator to the UI, with the source badge | All three logs share the correlation ID |

Streaming through APIM: the agent API's policy must forward without buffering the response (`forward-request buffer-response="false"`), so the answer streams instead of arriving all at once.

### 7.4 Entra objects

| Object | Purpose |
|---|---|
| Group `sg-aifoundry-poc-users` | The approved users |
| App registration `app-aifpoc-chat-ui` | SPA, public client, redirect URI = the UI's internal host name. No secret |
| App registration `app-aifpoc-chat-api` | Represents the orchestrator and the APIM agent API. Exposes scope `Chat.Ask`, app role `Chat.User` assigned to the group. Assignment required = yes |
| App registration `app-aifpoc-tools-api` | Represents the APIM tools API. App role `Tools.Read`, assigned to the Foundry project's managed identity. No secret |
| App registration `app-aifpoc-tools-service` | Represents the integration service. Accepts only tokens issued to APIM's managed identity. No secret |

### 7.5 Identities and roles

| Identity | Role and scope |
|---|---|
| Users (group members) | `Chat.User` on the chat API. No Azure or Foundry role |
| Orchestrator (system-assigned) | AcrPull. No Foundry role: it reaches Foundry only through APIM with the user's token |
| APIM managed identity | The Foundry role that allows invoking agents on the project; app role on the tools service registration |
| Foundry project managed identity | `Tools.Read` on the tools API; roles Microsoft's standard setup assigns on Cosmos DB, Storage, AI Search |
| `id-tools-service` (user-assigned) | Reader on the POC subscription; Monitoring Reader; API Management Service Reader; Key Vault Secrets User on the vault; AcrPull. Cost data: see 7.6 |
| Signed-in user (builder) | Owner on the subscription (exists), Global Administrator (exists), plus the Foundry role needed to create the agent from the VM |

### 7.6 Azure platform tool group (first cut)

Read-only operations, each one line in the OpenAPI file, each returning the standard answer (source, retrieved_at, from_cache, scope, data, truncated, next, masked, not_checked):

| operationId | Reads | Source |
|---|---|---|
| `list_resources` | Resources in the subscription, filter by type or resource group | Azure Resource Graph |
| `resource_group_summary` | Count of resources by type in one resource group | Azure Resource Graph |
| `recent_changes` | Activity log entries for the last N days (max 7) | Activity Log |
| `active_alerts` | Fired Azure Monitor alerts | Alerts Management |
| `resource_health` | Availability state of a resource | Resource Health |
| `cost_by_service` | Month-to-date cost grouped by service | Cost Management |

`cost_by_service` caveat: on this subscription the Cost Management query **at subscription scope fails** ("doesn't have valid WebDirect/AIRS offer type"); it works at **billing profile scope** grouped by subscription. The service identity therefore needs a billing-profile reader role, or the operation queries billing profile scope filtered to this subscription. Confirm while building. If it cannot be made to work in a day, drop the operation and note it.

### 7.7 Guardrail package (in the integration service)

For every operation, in order: reject callers that are not APIM; reject anything not in the read-only operation list; cache lookup (in-memory for the POC, with expiry per tool group); call with a timeout (20 s); mask keys, tokens, passwords and connection strings; cut the reply to 4,000 tokens and set `truncated` / `next`; store in cache; write one audit line (caller, user UPN, correlation ID, operation, cache hit, rows, masked count, duration).

### 7.8 Jira and ServiceNow (later)

Each is one service module, one OpenAPI file, one APIM API path (`/tools/jira`, `/tools/servicenow`), one OpenAPI tool on the agent, and one Key Vault secret. Jira and ServiceNow are internet-hosted, so the integration service reaches them over TLS.

**What leaves the VNet.** Every hop between our own components is private. Three kinds of call are not, because the services offer no private endpoint for them: the integration service's reads from Azure management APIs (Resource Graph, Activity Log, Monitor, Resource Health, Cost Management at management.azure.com), every component's sign-in to Entra (login.microsoftonline.com), and later the Jira and ServiceNow calls. Azure management and Entra traffic stays on Microsoft's network but goes to public addresses. If reviewers need these locked down further, add outbound control on snet-aca (NAT gateway or firewall with an allow list), at extra cost.

## 8. Tests: what "done" means

| Test | Pass when |
|---|---|
| Public access | From the user's laptop (outside the VNet), Foundry, APIM, the three Container Apps, Key Vault, Cosmos DB, Storage, AI Search and the registry pull endpoint all refuse or do not resolve |
| Sign-in | A group member signs in on the VM and chats. A tenant user outside the group is refused |
| End to end | "What resources are in rg-aifoundry-poc?" is answered from `list_resources`, with the Azure badge |
| APIM in path | APIM logs show both the agent call (with user UPN) and the tool call (with the project identity) for that question, same correlation ID |
| Service only via APIM | A direct call to the integration service from the VM is refused |
| Read only | Asking the agent to delete or change something gets a refusal, and no write operation exists in any OpenAPI file |
| Masking | A test resource tag holding a fake key appears masked in the answer |
| Size limit | A query returning many rows is cut and marked `truncated` |
| Streaming | The answer appears progressively in the UI, not all at once |
| Cost | Total spend at the end of the window is inside the credit |

## 9. Cost (USD list prices, approximate, per month)

| Item | USD |
|---|---|
| AI Search Basic | ~74 |
| APIM Developer | ~48 |
| Container registry Premium | ~50 |
| Private endpoints (Foundry, Search, Cosmos DB, Storage, registry, Key Vault, Monitor) ~7 each | ~51 |
| Access VM B2s with auto-shutdown | ~10–35 |
| Container Apps, Consumption, scale to zero | ~5 |
| Cosmos DB serverless, Storage, Key Vault, logs, model tokens | ~10 |
| Bastion Developer | 0 |
| **Total** | **~250–275 (about AUD 375–410)** |

Plan: build and test the UI, orchestrator and integration service locally first (Docker on the laptop, calling a local stub agent). Then deploy everything and run the cloud window for about 10–14 days (about USD 90–130, AUD 135–195). Delete the resource group after the demo.

## 10. Risks and things to prove early

| Risk | First check | Fallback |
|---|---|---|
| APIM cannot front the Foundry agent endpoint (identity or private path) | Day 1 of the cloud window: APIM calls the agent with a hello prompt | Orchestrator calls Foundry directly with its own identity; APIM stays on the tools path. Tell the user before switching |
| Streaming is buffered by APIM | Same day | Accept non-streamed answers for the POC |
| Agent OpenAPI tool cannot reach the internal APIM host through snet-agents | Day 1–2 | Check the agents subnet's DNS and NSG; Microsoft documents this route only in general terms |
| Bastion Developer unavailable in Australia East | At deploy | Bastion Basic, deleted between sessions |
| gpt-4.1-mini Standard quota is zero | At deploy | GlobalStandard deployment for the POC, noted as a deviation |
| Cost query fails at subscription scope | While building `cost_by_service` | Billing profile scope, or drop the operation |
| Foundry role names changed (Azure AI User no longer exists in this tenant; "Azure AIManager …" roles appear) | At deploy | Use whichever current role grants agent invoke; record it |

## 11. Left to the builder

- Exact Bicep for everything outside Microsoft's standard agent template, following the settings above.
- UI look and layout (a plain chat box with a source badge and a sign-out link is enough).
- Python library choices inside the services, within: FastAPI, `azure-identity`, `azure-ai-projects`, `msal`/`PyJWT` for token validation.
- Cache times per tool group and rate-limit values (start at 60 calls a minute per caller).
- Repository layout, following the source design's `ce-harness/` shape where it fits.

## 12. Calls made by Claude, not yet confirmed by the user

1. One Container Apps environment for all three apps, separated by per-app ingress IP restrictions, instead of two environments as in the source design. Saves a subnet; same cost.
2. Azure Monitor Private Link Scope so telemetry also stays off the internet (the source design left monitoring public).
3. Registry pushes from the laptop allowed by an IP rule; pulls stay private.
4. The orchestrator forwards the user's own token to APIM, so APIM checks the user and logs their UPN directly.
5. Orchestrator in Python (FastAPI), UI in React + TypeScript with Vite.
6. Six Azure platform operations as listed in 7.6.
7. Conversation history kept in the orchestrator's memory for the current chat only.
