# Azure AI Foundry starter: Bicep + GitHub Actions OIDC + a File Search agent

Infrastructure as code for a Microsoft Foundry (formerly Azure AI Foundry) environment, a
CI/CD pipeline that deploys it without any stored cloud secrets, and a Python agent that
grounds answers in uploaded documents.

![Infra](https://github.com/fzinoo1/azure-ai-foundry-starter/actions/workflows/deploy.yml/badge.svg)

```
infra/main.bicep ──▶ Foundry resource (CognitiveServices, kind AIServices)
                     ├─ project (managed identity)
                     ├─ gpt-4.1-mini deployment (GlobalStandard)
                     └─ Azure AI User role for the developer
.github/workflows   PR: bicep build + what-if comment · main: deploy behind an environment approval
agent/              azure-ai-projects: vector store ◀ assets/*.md, PromptAgent + FileSearchTool
```

## Deployed and run, 7 December 2026

`scripts/deploy.sh rg-foundry-starter uksouth` on a fresh subscription: Foundry resource,
project and gpt-4.1-mini deployment in UK South, then `agent/file_search_agent.py` against
the project endpoint the deployment wrote out.

![Foundry project with one model deployment](docs/foundry-project.png)

![Resource group contents in the Azure portal](docs/azure-resources.png)

![Agent run: two grounded answers and one abstention](docs/agent-run.png)

The third question (capital gains tax on a buy-to-let) is outside the uploaded files, and the
agent says so instead of answering from general knowledge.

Then the same template through the pipeline. A push to `main` ran `az bicep build`, paused
the deploy job on the `dev` environment until a reviewer approved it, logged in to Azure
with an OIDC token (no client secret exists anywhere) and re-applied the Bicep:

![Deploy job paused on the dev environment, waiting for a reviewer](docs/pipeline-approval-gate.png)

![Pipeline run: lint, approval, OIDC login, deploy](docs/pipeline-success.png)

The first pipeline attempt failed at login with `AADSTS700213`: a job that runs under a
GitHub environment presents the subject `repo:OWNER/REPO:environment:dev`, which is not the
`ref:refs/heads/main` subject the setup script had registered. One extra federated
credential fixed it, and the script now creates it. Both the failure and the fix are in the
run history and the commit log.

One thing the first deploy taught: the project and the model deployment are both children of
the Foundry resource, and the service rejects concurrent operations on it (`RequestConflict`).
The template now has an explicit `dependsOn` so the deployment waits for the project. That is
in the commit history.

## What is in here

| Path | What it does |
|---|---|
| `infra/main.bicep` | Foundry resource with `allowProjectManagement`, a project, a model deployment and an optional role assignment. Mirrors the shapes in Microsoft's official `00-basic` sample. Outputs the project endpoint. |
| `infra/main.bicepparam` | The three values you change: name, region, your principal id. |
| `scripts/deploy.sh` | Create RG → validate → deploy → write `agent/.env`. |
| `scripts/setup-github-oidc.sh` | App registration + federated credentials for this repo, Contributor scoped to one resource group. Prints the secrets to add. |
| `.github/workflows/deploy.yml` | `az bicep build` on every change; `what-if` posted as a PR comment; deploy on main behind a `dev` environment that can require a reviewer. |
| `agent/file_search_agent.py` | Uploads the markdown files, creates a vector store and a prompt agent with File Search, asks three questions (one deliberately out of scope), prints usage, cleans up. |
| `agent-service/`, `infra/agent-service.bicep` | Request-triage agent service on Container Apps. See [Agent service](#agent-service-request-triage-on-container-apps). |
| `GUIDE.md` | Zero-to-running in about 90 minutes, including Azure sign-up, with screenshots to take. |

## Design decisions

- **OIDC, not a service principal secret.** GitHub exchanges a short-lived token for an
  Azure token on every run. Nothing to rotate, nothing to leak.
- **Least privilege.** The deployer identity is Contributor on one resource group, plus RBAC
  Administrator there so the template can assign the developer role. Nothing at subscription
  scope.
- **what-if on pull requests.** The reviewer sees exactly which resources would be created,
  modified or deleted before anything happens.
- **Environment approval on main.** Turn on required reviewers on the `dev` environment and
  production deploys wait for a human.
- **Model and region are parameters.** Availability differs by region and model versions
  retire; the troubleshooting table in the guide covers the two errors you will actually hit.
- **The agent uses Entra ID.** `DefaultAzureCredential` picks up `az login` locally and a
  managed identity in Azure; no API key in the code or the repo.

## Run it

Follow `GUIDE.md`. The short version:

```bash
az login
# edit infra/main.bicepparam (unique aiFoundryName)
scripts/deploy.sh rg-foundry-starter uksouth
cd agent && pip install -r requirements.txt && python file_search_agent.py
```

## Agent service: request triage on Container Apps

`agent-service/` adds a small HTTP service that triages internal IT and operations requests.
It uses Microsoft Agent Framework (Python), runs on Azure Container Apps, and calls the
existing `gpt-4.1-mini` deployment in the Foundry project with a managed identity. No API keys
are used anywhere.

**All data is synthetic.** The policies, asset register and requests are made up for a
fictional organisation. This is a portfolio project on my own Azure subscription.

### What it does

- **Triage agent.** It takes a request such as "my laptop won't turn on, tag LT-0042". It
  calls two function tools, `lookup_policy` (keyword search over
  `agent-service/app/data/policies.json`) and `lookup_asset` (`assets.json`). It returns a
  decision validated by a Pydantic model: category, priority, action, reasons, sources used.
- **Reviewer agent.** A second agent checks the decision against the text of the policies and
  the asset records it cites. It either passes the decision or sends it back once with its
  issues. If the revised decision is still rejected, the response says
  `rejected_after_revision`; there is no second loop.
- **Session memory.** `POST /triage` returns a `session_id`. A follow-up on
  `POST /sessions/{id}/messages` runs with the same Agent Framework session, so the agent sees
  the earlier turns (for example an asset tag given in the first message).
- **Grounding check.** The tools record every id they return. The response lists those
  `retrieved_sources` next to the decision's `sources_used`, and the evaluation checks one
  against the other.
- **Telemetry.** Each request writes a trace span and one log record with latency, input and
  output tokens, review outcome and revision count. Agent Framework's own spans for agent runs,
  model calls and tool calls are included; prompt and response text are not. The data goes to
  Application Insights, which stores it in the Container Apps Log Analytics workspace.

### Architecture

```
client ──HTTPS──▶ Container App agentsvc-app (FastAPI, 0 to 1 replica, image from public GHCR)
                  │
                  │  POST /triage, POST /sessions/{id}/messages
                  ▼
                  Agent Framework workflow
                  TriageTask ─▶ triage agent ─▶ reviewer agent ─pass─▶ finalise ─▶ response
                                  ▲   │ tools        │
                                  │   ▼              │ revise (once)
                                  │  policies.json   │
                                  │  assets.json     │
                                  └──────────────────┘
                  │
                  │  user-assigned managed identity (agentsvc-id)
                  ├──▶ Foundry project endpoint ─▶ gpt-4.1-mini   (role: Azure AI User on the project)
                  └──▶ Application Insights agentsvc-appi        (role: Monitoring Metrics Publisher; key auth off)
                                    │
                                    ▼
                       Log Analytics agentsvc-logs ◀── Container Apps environment logs
```

| Path | What it does |
|---|---|
| `agent-service/app/` | FastAPI app, agents, workflow, tools, session store, rate limiter, telemetry |
| `agent-service/app/stub_client.py` | Offline chat clients. They run the real tools, but fixed rules stand in for the model. |
| `agent-service/eval/` | 20 labelled cases, the evaluation script and saved results |
| `agent-service/tests/` | 45 pytest tests, all offline |
| `agent-service/Dockerfile` | `python:3.12-slim`, two stages, runs as uid 10001 |
| `infra/agent-service.bicep` | Log Analytics, Application Insights, managed identity, Container Apps environment, Container App, two role assignments. The Foundry resources are referenced as `existing`, so they are never changed. |
| `.github/workflows/agent-service.yml` | Lint, tests and offline eval on pull requests. Build and push to GHCR, then deploy behind the `dev` approval, on `main`, on a manual run, or on a pull request labelled `deploy`. |
| `docs/agent-service-spec.md` | The spec this was built from |

Pinned versions: `agent-framework-core==1.27.0` and `agent-framework-foundry==2.0.0`
(`FoundryChatClient`), on Python 3.12. The full list is in `agent-service/requirements.txt`.

### Running service

The deployed Container App in the Azure portal (subscription ID hidden). It runs on the
Consumption profile, which Azure now places in a workload-profiles environment. There is no
dedicated profile, so billing is per use.

**Status:** checked live on 23 December 2026 (health check passed, live eval 20 of 20). The
service is kept offline between demos. To bring it back:

1. Turn ingress on:
   `az containerapp ingress enable -g rg-foundry-starter -n agentsvc-app --type external --target-port 8000 --transport auto`
2. Reactivate the revision:
   `az containerapp revision activate -g rg-foundry-starter -n agentsvc-app --revision agentsvc-app--0000001`

**Warning:** turning ingress off on its own leaves a copy running, which can cost money. To take the
service offline, deactivate the revision too:
`az containerapp revision deactivate -g rg-foundry-starter -n agentsvc-app --revision agentsvc-app--0000001`

![agentsvc-app overview in the Azure portal](docs/agent-service-container-app.png)

A real response from the live `/triage` endpoint, captured on 13 December 2026 at 13:49 UTC.
The request was `{"text": "My laptop won't turn on at all.", "asset_tag": "LT-0042"}`.
The raw response is saved in `docs/agent-service-live-response.json`; it is shown formatted
here. The server took 5.7 seconds (`latency_ms`). The client waited 57 seconds in total,
because the app had scaled to zero and needed a cold start first.

```json
{
  "session_id": "187aeb90f00c429aa1da979a83a3e051",
  "decision": {
    "category": "hardware",
    "priority": "P2",
    "action": "Repair the laptop under warranty since it is still covered by warranty.",
    "reasons": [
      "The issue is a hardware fault as the laptop won't turn on, matching the hardware fault policy.",
      "The asset LT-0042 is a laptop, so the hardware fault policy applies.",
      "The laptop's criticality is high, which raises the priority from P3 to P2.",
      "The laptop is still under warranty until 2027-03-31, so it should be repaired under warranty.",
      "The laptop is owned by the Finance team and located in London, ensuring proper handling during repair."
    ],
    "sources_used": [
      "POL-HW-01",
      "LT-0042"
    ]
  },
  "review": {
    "verdict": "pass",
    "issues": [],
    "revisions": 0,
    "status": "passed"
  },
  "retrieved_sources": [
    "LT-0042",
    "POL-HW-01"
  ],
  "usage": {
    "input_tokens": 1993,
    "output_tokens": 211,
    "total_tokens": 2204,
    "agent_runs": 2
  },
  "latency_ms": 5670.2,
  "model": "gpt-4.1-mini"
}
```

### API

| Method and path | Body | Returns |
|---|---|---|
| `GET /healthz` | none | `{status, version, mode}`, without calling the model |
| `POST /triage` | `{text, asset_tag?, requester_id?}` | `{session_id, decision, review, retrieved_sources, usage, latency_ms, model}` |
| `POST /sessions/{id}/messages` | `{text}` | the same shape; 404 if the session is unknown or expired |

Requests are limited to 2,000 characters and 10 a minute per client IP (HTTP 429 after that).

### Run it offline

No Azure needed. The stub clients stand in for the model.

```bash
cd agent-service
python3.12 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/ruff check . && .venv/bin/pytest -q
.venv/bin/python -m eval.run_eval --mode offline
AGENT_MODE=stub .venv/bin/uvicorn app.main:create_app --factory --port 8000
curl -s localhost:8000/triage -H 'content-type: application/json' -d '{"text":"My VPN keeps dropping"}'
```

To use the real model from your machine, sign in with `az login` (your user needs Azure AI
User on the project). Then set
`AGENT_MODE=foundry FOUNDRY_PROJECT_ENDPOINT=<projectEndpoint output> FOUNDRY_MODEL=gpt-4.1-mini`.

### Deploy

One-off steps, already done for this subscription:

1. Register the resource providers:
   `az provider register -n Microsoft.App`, `-n Microsoft.OperationalInsights`, `-n Microsoft.Insights`.
2. After the first image push, set the GHCR package `foundry-agent-service` to Public.
   Container Apps pulls it without registry credentials.

Then run the **Agent service** workflow. It runs on a push to `main`, on a manual run from the
Actions tab, or on a pull request with the `deploy` label:
`test`, then `build-push` (to `ghcr.io/fzinoo1/foundry-agent-service:<sha>`), then `deploy`,
which waits for approval on the `dev` environment. The deploy job reads the project endpoint
and model deployment name from the latest successful `main.bicep` deployment in the resource
group. It deploys `infra/agent-service.bicep` and checks `/healthz`.

Switch public ingress off (for example after a demo):

```bash
az containerapp ingress disable -g rg-foundry-starter -n agentsvc-app
```

### Evaluation

`python -m eval.run_eval --mode live --url <app url>` sends the 20 cases in
`agent-service/eval/cases.jsonl`, 6.5 seconds apart by default to stay under the service's rate
limit. Use `--interval 15` to also stay under the model deployment's 10k tokens-a-minute cap
(see the results below). It reports:

- **task success:** category and priority both match the label;
- **grounding:** the share of `sources_used` that the tools actually returned in that request;
- **p50 and p95 latency:** both the client round trip and the server-side workflow time;
- **tokens and estimated cost per case:** at an assumed US$0.40 per million input tokens and
  US$1.60 per million output tokens for `gpt-4.1-mini` Global Standard.

The script stops before a case would take the estimated spend over `--budget-usd`.
Results are saved in `agent-service/eval/results/`.

**Live results, 13 December 2026** (deployed service, `gpt-4.1-mini`, 10k tokens a minute).
These are two runs of the same 20 cases. The raw files are in `agent-service/eval/results/`.

| | Run 1 (`live-20261213T072212Z.json`) | Run 2 (`live-20261213T072859Z.json`) |
|---|---|---|
| Requests spaced | 6.5 s | 15 s |
| Task success (category and priority) | 20 / 20 | 19 / 20 |
| Category correct | 20 / 20 | 20 / 20 |
| Priority correct | 20 / 20 | 19 / 20 |
| Mean grounding (cited sources that were retrieved) | 1.00 | 0.95 |
| Sent back by the reviewer | 0 | 1 (rejected again after revision) |
| Server latency p50 / p95 | 11.3 s / 11.6 s | 4.1 s / 6.3 s |
| Round trip p50 / p95 | 11.4 s / 11.6 s | 4.2 s / 6.3 s |
| Tokens (input / output) | 37,133 / 3,218 | 39,574 / 3,670 |
| Mean tokens per case | 2,018 | 2,162 |
| Estimated cost, whole run (assumed price) | US$0.020 | US$0.022 |

What the two runs show:

- **Throttling sets the latency in run 1.** In that run, 33 of 102 calls to the model returned
  HTTP 429 because they went over the deployment's 10k tokens-per-minute cap. The client then
  retried after a backoff. Spacing requests 15 seconds apart in run 2 cut this to 8 of 80 calls
  and brought p50 down to 4.1 seconds. Each request makes about three model calls: the triage
  agent twice (tool call, then answer) and the reviewer once. The counts come from the
  `AppDependencies` table in the workspace.
- **The miss in run 2 is a retrieval miss.** In case c16 ("the entire floor is down"), the
  model's search words matched POL-SW-02 and POL-NET-01 but not the site-outage policy
  POL-NET-02. With no suitable policy retrieved, the model cited none and chose P2. The reviewer
  sent the decision back, and rejected it again after the revision, so the API returned
  `rejected_after_revision`. The reviewer stopped an ungrounded decision, but the keyword
  lookup is the weak point.
- 20 cases written by the same person who wrote the policies are a small, friendly test set.
  These numbers show that the pipeline works end to end. They do not measure triage quality
  in general.

Three smoke calls before the eval (`smoke-20261213T071621Z.json`) were all correct and
grounded, and passed review first time. They took 3.6 to 7.0 seconds and used 6,260 tokens.

Offline baseline (stub clients, `offline-20261213T065045Z.json`): 13 of 20 cases correct, mean
grounding 0.95, no tokens. The stub matches on keywords and applies only one priority rule
(asset criticality for hardware). These numbers show that the pipeline and the scoring work.
They say nothing about the model.

### What this does not do

- No login on the endpoint. It is public, protected only by the per-IP rate limit and the
  10k tokens-per-minute cap on the model deployment. Switch ingress off when it is not needed.
- Sessions are held in memory. They are lost when the app scales to zero or restarts, and
  expire after 30 minutes.
- No real ticketing system, asset database or identity data; the tools read two JSON files.
- The policy lookup is a keyword search, not semantic search. It caused the one miss in the live eval.
- The reviewer checks consistency with the policy text. It does not replace a human decision,
  and 20 cases are too few to show how reliable the triage is.
- One region and at most one replica; no private networking.
- The cost figures are estimates from token counts and an assumed price, not billing data.

### Teardown

The Foundry resources share the resource group, so delete the agent service resources one by
one rather than the whole group:

```bash
RG=rg-foundry-starter
PRINCIPAL=$(az identity show -g $RG -n agentsvc-id --query principalId -o tsv)
az role assignment list --all --assignee "$PRINCIPAL" --query "[].id" -o tsv | xargs -r az role assignment delete --ids
az containerapp delete -g $RG -n agentsvc-app --yes
az containerapp env delete -g $RG -n agentsvc-env --yes
az resource delete -g $RG -n agentsvc-appi --resource-type Microsoft.Insights/components
az monitor log-analytics workspace delete -g $RG -n agentsvc-logs --force --yes
az identity delete -g $RG -n agentsvc-id
```

Delete the GHCR package from the repository's Packages page on GitHub if you no longer need it.

## Related

The documents in `agent/assets` come from
[rag-eval-service](https://github.com/fzinoo1/rag-eval-service), where the same corpus is
served by a self-hosted hybrid-retrieval pipeline with an evaluation harness. This repo is
the managed-service version of the same idea.

API versions in the Bicep are current at the time of writing; the Foundry resource model
changes often, so run `az bicep build` and check the template reference if a property is
rejected.
