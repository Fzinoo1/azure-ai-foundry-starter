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

## Related

The documents in `agent/assets` come from
[rag-eval-service](https://github.com/fzinoo1/rag-eval-service), where the same corpus is
served by a self-hosted hybrid-retrieval pipeline with an evaluation harness. This repo is
the managed-service version of the same idea.

API versions in the Bicep are current at the time of writing; the Foundry resource model
changes often, so run `az bicep build` and check the template reference if a property is
rejected.
