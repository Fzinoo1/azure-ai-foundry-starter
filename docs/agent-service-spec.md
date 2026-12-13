# Agent service: spec

Status: approved 2026-12-13.

All data in this service is synthetic. This is a portfolio project running on my own Azure
subscription.

## 1. What exists today (read from the repo and Azure on 2026-12-13)

| Item | Value | Source |
|---|---|---|
| Resource group | `rg-foundry-starter`, UK South | repo variable `AZURE_RESOURCE_GROUP` |
| Foundry resource | `fred-foundry-72261` | `infra/main.bicepparam`, deployment `gh-5` |
| Project | `fred-foundry-72261-proj` | deployment output `projectResourceId` |
| Project endpoint | `https://fred-foundry-72261.services.ai.azure.com/api/projects/fred-foundry-72261-proj` | deployment output `projectEndpoint` |
| Model deployment | `gpt-4.1-mini`, GlobalStandard, 10k TPM | deployment output `modelDeploymentName` |
| OIDC subjects | `environment:dev`, `pull_request`, `ref:refs/heads/main` | federated credentials on the deployer app |
| `dev` environment | one required reviewer (Fzinoo1) | GitHub API |
| Providers | `Microsoft.App`, `Microsoft.OperationalInsights` and `Microsoft.Insights` are **NotRegistered** | `az provider show` |

No second model deployment will be created. The new template never declares the Foundry
resource, project or deployment; it only references them as `existing`.

## 2. Library versions (checked against learn.microsoft.com/agent-framework and the installed packages)

| Package | Pin |
|---|---|
| `agent-framework-core` | `==1.27.0` |
| `agent-framework-foundry` | `==2.0.0` (pulls `azure-ai-projects` 2.x, `agent-framework-openai` 1.18) |
| `azure-identity` | `==1.27.1` |
| `fastapi`, `uvicorn`, `pydantic` 2, `azure-monitor-opentelemetry` | pinned to current releases in `requirements.txt` |
| Python | 3.12 (the framework needs 3.11 or later) |

APIs used, as confirmed in the installed package:
`FoundryChatClient(project_endpoint=..., model=..., credential=...)`,
`Agent(client, instructions, name=..., tools=[...])`, `@tool`,
`agent.run(..., session=..., options={"response_format": TriageDecision})` then `response.value`,
`response.usage_details.input_token_count / output_token_count`, `agent.create_session()`,
`WorkflowBuilder(start_executor=...).add_edge(a, b, condition=...)`, `Executor` with `@handler`,
`ctx.send_message` / `ctx.yield_output`, `enable_instrumentation()`.

The service reads `FOUNDRY_PROJECT_ENDPOINT` and `FOUNDRY_MODEL` and passes them explicitly.
The credential is `ManagedIdentityCredential(client_id=AZURE_CLIENT_ID)` in Azure and
`DefaultAzureCredential` locally. No API keys.

## 3. Behaviour

### Triage agent
Input: free-text internal IT or operations request, optional `requester_id` and `asset_tag`.

Function tools (pure Python over in-repo JSON, no network):
- `lookup_policy(topic)` reads `agent-service/data/policies.json` (about 10 synthetic policies, each with an id such as `POL-ACCESS-01`, category, default priority, required action and text).
- `lookup_asset(asset_tag)` reads `agent-service/data/assets.json` (about 15 synthetic assets: owner, type, criticality, warranty).

Each tool call is recorded in a per-request log, so the service knows which source ids were
actually retrieved.

Output, validated by Pydantic:

```python
class TriageDecision(BaseModel):
    category: Literal["access", "hardware", "software", "network", "security", "facilities"]
    priority: Literal["P1", "P2", "P3", "P4"]
    action: str                     # what should happen next
    reasons: list[str]              # 1 to 5 short reasons
    sources_used: list[str]         # policy and asset ids the decision relies on
```

### Two-agent workflow
```
request ─▶ TriageExecutor ─▶ ReviewerExecutor ──pass──▶ FinaliseExecutor ─▶ output
                ▲                   │
                └──── revise (once) ┘   (second rejection: output is returned with review.status = "rejected_after_revision")
```
- Built with `WorkflowBuilder` and conditional edges. The reviewer is a second `Agent` that is
  given the decision plus the text of the cited policies and returns
  `Review(verdict: "pass" | "revise", issues: list[str])`.
- The loop runs at most once: the revision counter lives in the workflow message, and the
  condition on the back edge is `verdict == "revise" and revisions == 0`.
- Only two agents. Finalise is a plain executor with no model call.

### Session memory
- `POST /triage` creates a session and returns `session_id`.
- `POST /sessions/{id}/messages` runs the workflow again with the triage agent's `AgentSession`,
  so the follow-up sees earlier turns ("actually it is the finance laptop, tag LT-0042").
- Sessions are held in process memory with a 30-minute TTL and a cap of 500. With max replicas 1
  this is consistent, but **sessions are lost when the app scales to zero or restarts**. The
  README will say so. Persisting sessions would need storage, which is out of scope.

### API
| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/healthz` | none | `{status, version}`; no model call |
| POST | `/triage` | `TriageRequest{text, requester_id?, asset_tag?}` | `TriageResponse{session_id, decision, review, retrieved_sources, usage{input_tokens, output_tokens}, latency_ms}` |
| POST | `/sessions/{id}/messages` | `MessageRequest{text}` | `TriageResponse`; 404 for unknown or expired session |

Input limits: text up to 2,000 characters; a simple in-process rate limit (10 requests per
minute per client IP) because the endpoint is public and each request costs tokens.

### Telemetry
- OpenTelemetry via `azure-monitor-opentelemetry` exporting to a **workspace-based Application
  Insights** resource that stores its data in the same Log Analytics workspace as the Container
  Apps environment. Agent Framework's own spans (`enable_instrumentation()`) are included.
- Application Insights is set to `DisableLocalAuth: true`; the app authenticates with its managed
  identity (Monitoring Metrics Publisher role on that one resource). The connection string is
  passed as an environment variable, but it cannot be used to write data without Entra.
- Per request: a span plus one structured log line with `latency_ms`, `input_tokens`,
  `output_tokens`, `revisions` and `review_verdict`. Container console logs also land in the
  workspace by default.

See open question 1 for an option without Application Insights.

### Evaluation
- `agent-service/eval/cases.jsonl`: 20 synthetic cases, each with `text`, optional `asset_tag`,
  `expected_category`, `expected_priority`.
- `eval/run_eval.py --mode offline|local|live --url ...` reports per case and in total:
  - task success: category and priority both match;
  - grounding: share of `sources_used` that appear in `retrieved_sources` (ungrounded citations
    are listed);
  - latency p50 and p95;
  - input and output tokens per case, and an estimated cost using a per-million-token rate held
    in the script with a link to the Azure pricing page. The rate is labelled as an estimate.
- Results are written to `eval/results/<mode>-<timestamp>.json`.
- Offline mode uses `StubChatClient`, a `BaseChatClient` subclass that issues real tool calls and
  returns deterministic JSON chosen by keyword rules. It tests the plumbing, not the model, and
  its numbers are never presented as model results.

### Tests (pytest, all offline, target 25+) and ruff
Tools (lookups, unknown ids, source logging), schema validation (bad priority, empty reasons),
workflow routing (pass first time, revise then pass, revise twice stops after one loop), session
memory (follow-up sees prior turn, unknown session 404, TTL expiry), API (status codes, response
shape, input limit, rate limit), eval metrics (p50/p95, grounding maths).

## 4. Infrastructure

New file `infra/agent-service.bicep` (separate from `main.bicep`, so deploying the agent can never
change the Foundry resource), inside `rg-foundry-starter`:

| Resource | Settings |
|---|---|
| Log Analytics workspace | PerGB2018, 30-day retention, `dailyQuotaGb: 0.1` cap |
| Application Insights | workspace-based on the workspace above, local auth disabled |
| User-assigned managed identity | used by the Container App |
| Container Apps environment | consumption only, logs to the workspace |
| Container App | external ingress on 8000, 0.25 vCPU / 0.5 GiB, min 0, max 1 replica, image from public GHCR, no registry credentials |
| Role assignment | **Azure AI User** (`53ca6127-...`) on the Foundry **project** for the identity. This is the same role the existing template gives the developer, and the narrowest built-in role that allows calls through the project endpoint. |
| Role assignment | Monitoring Metrics Publisher on the Application Insights resource only |

The template takes `foundryName`, `projectName`, `projectEndpoint` and `modelDeploymentName` as
parameters. The deploy job reads them from the outputs of the latest successful `main.bicep`
deployment in the resource group (`gh-5` today) with `az deployment group list`, and the
template declares the project and model deployment as `existing`, so a wrong name fails the
deployment rather than creating anything.

`agent-service/Dockerfile`: `python:3.12-slim`, dependencies installed in a builder stage,
non-root user `app` (uid 10001), `uvicorn` on port 8000, `HEALTHCHECK` on `/healthz`.

## 5. Pipeline

New workflow `.github/workflows/agent-service.yml`:

| Job | When | What |
|---|---|---|
| `test` | PRs and pushes touching `agent-service/**`, `infra/agent-service.bicep` or the workflow | ruff, pytest (offline), `az bicep build` |
| `build-push` | push to main, or manual run | build and push `ghcr.io/fzinoo1/foundry-agent-service:<sha>` and `:latest` using `GITHUB_TOKEN` (`packages: write`). No Azure login. |
| `deploy` | after `build-push` | `environment: dev` (your approval), existing OIDC secrets, reads Foundry outputs, deploys `infra/agent-service.bicep` with the image tag, prints the app URL |

I will also narrow `deploy.yml`'s path filter from `infra/**` to `infra/main.bicep` and
`infra/main.bicepparam`, so changes to the agent template do not trigger a Foundry redeploy.

## 6. Order of work and stop points

1. You approve this spec (and answer the open questions).
2. Register providers: I tell you first, then run `az provider register` for `Microsoft.App`,
   `Microsoft.OperationalInsights` and `Microsoft.Insights`. Registration is free.
3. Code, tests, eval offline, Bicep, Dockerfile, workflow. Commit on `feat/agent-service`, push
   the branch, open a PR. PR checks run offline only.
4. Run `build-push`. **Stop**: you set the GHCR package to Public.
5. Run `deploy`. **Stop**: it waits for your approval.
6. After deploy: call `/triage` with three cases, run the live eval, save results, update the
   README with the real numbers (or "not yet run live"), push to the PR.
7. **Stop** on any quota or permission error, with the exact message.

## 7. Costs

| Item | Expected |
|---|---|
| Container Apps (consumption, scale to zero) | within the monthly free grant at this volume |
| Log Analytics and Application Insights | well under the 5 GB/month free allowance; capped at 0.1 GB/day |
| GHCR (public package) | free |
| **Model tokens on `gpt-4.1-mini`** | **This is extra cost beyond what you listed.** Each request makes 2 to 4 model calls. I estimate the 3 smoke calls plus a 20-case live eval at roughly 100k to 250k tokens, which should be well under US$1, but I will report the measured token counts rather than rely on this estimate. |

## 8. What this does not do

No authentication on the public endpoint (rate limit only); no persistent session storage; no
real ticketing or CMDB integration; no private networking; one region, one replica; the
reviewer checks against policy text only, not against a human decision.

## 9. Decisions (2026-12-13)

1. Telemetry: workspace-based Application Insights on the same Log Analytics workspace, local
   auth disabled, the managed identity sends the data.
2. Build and deploy run manually from `feat/agent-service`, behind the `dev` approval, so the live
   numbers are in the PR before merge.
3. Public endpoint with no login is accepted for the demo. Rate limit 10 requests a minute per IP.
   The README gives a one-line command to switch ingress off after the eval and screenshots.
4. Model token cost approved up to US$1. Measured token counts are reported; work stops if the
   spend looks like exceeding that.
5. Image: `ghcr.io/fzinoo1/foundry-agent-service`.
