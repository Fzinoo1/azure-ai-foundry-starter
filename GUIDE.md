# Step-by-step: from no Azure account to a running Foundry agent

Budget: about 90 minutes end to end. Cost: pennies (the Foundry resource has no standing
charge; you pay per token on gpt-4.1-mini, plus a tiny amount for file-search storage).
Delete the resource group at the end and the bill stops.

## 1. Azure account (15 min)

1. Go to azure.microsoft.com/free and create a free account with your personal Microsoft
   account. You need a card for identity verification; it is not charged unless you upgrade.
   You get a credit allowance for 30 days plus always-free services.
2. Once in portal.azure.com, search "Subscriptions" and note your subscription name.
3. Search "Resource providers" under the subscription, find **Microsoft.CognitiveServices**
   and click Register (one-off, takes a minute). Do the same for **Microsoft.Authorization**
   if it shows as unregistered.

## 2. Tools on your Mac (10 min)

```bash
brew install azure-cli jq
az bicep install
az login                              # opens a browser
az account show --query name -o tsv   # confirm the right subscription
```

If you have more than one subscription: `az account set --subscription "<name>"`.

## 3. Deploy the infrastructure (10 min)

```bash
git clone https://github.com/fzinoo1/azure-ai-foundry-starter && cd azure-ai-foundry-starter
```

Edit `infra/main.bicepparam`: change `aiFoundryName` to something globally unique
(lowercase, e.g. `fred-foundry-dev-7h2`). Then:

```bash
scripts/deploy.sh rg-foundry-starter uksouth
```

The script creates the resource group, validates the template, deploys, prints the project
endpoint and writes it to `agent/.env`. If the model deployment fails with a quota or
availability error, change `location` to `swedencentral` or `eastus2` and rerun, or lower
`modelCapacity` to 1.

Open the Foundry portal (ai.azure.com) and you should see the project with gpt-4.1-mini
deployed. **Screenshot this** for the portfolio.

## 4. Run the agent (5 min)

```bash
cd agent
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python file_search_agent.py
```

You should see the two files upload, the agent get created, three answers (the third should
abstain because it is out of scope), and cleanup. Run with `--keep` to leave the agent in
place and look at it under **Agents** in the portal. **Screenshot the agent and one
conversation.**

If you get a 403, give yourself the role manually: portal → the Foundry resource →
Access control (IAM) → Add role assignment → "Azure AI User" (shown as "Foundry User" in
newer portals) → your account. Wait two minutes and retry.

## 5. Wire up GitHub Actions with OIDC (15 min)

This is the part that turns "I deployed something" into "I run infrastructure through CI/CD".

```bash
scripts/setup-github-oidc.sh fzinoo1/azure-ai-foundry-starter rg-foundry-starter
```

It creates an app registration with federated credentials for your repo (no client secret
anywhere), grants it Contributor on the resource group only, and prints three values. Put
them in the repo: Settings → Secrets and variables → Actions → add the three secrets and the
one variable it names.

Then: Settings → Environments → New environment `dev` → tick **Required reviewers** and add
yourself. Now every deploy to main waits for your approval, and every PR gets a what-if
comment showing what would change. Open a PR that changes `modelCapacity` to see it work.
**Screenshot the what-if comment and the approval gate.**

## 6. Tear down

```bash
az group delete --name rg-foundry-starter --yes --no-wait
```

Rerun `scripts/deploy.sh` any time you want it back; that is the point of IaC.

## What you can now say, truthfully

- Provisioned Microsoft Foundry (resource, project, model deployment, RBAC) with Bicep.
- Deployed it through GitHub Actions using OIDC federated credentials, with what-if previews
  on pull requests and an environment approval gate on production deploys.
- Built a Foundry agent with the File Search tool over my own documents using the
  azure-ai-projects SDK, with Entra ID auth.

Keep the three screenshots in the repo under `docs/` and link them from the README.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `aiFoundryName` already taken | It is a global DNS name; add random characters |
| `ServiceModelDeprecating` on the deployment | Update `modelVersion` in the bicepparam to the version the portal's model catalogue shows |
| `InsufficientQuota` | Lower `modelCapacity`, or change region |
| `RoleAssignmentExists` on redeploy | Harmless; the assignment is already there |
| `az bicep build` says a property is unknown | API versions move; bump `@2025-06-01` to the latest shown at learn.microsoft.com/azure/templates/microsoft.cognitiveservices/accounts |
| Agent script: `PermissionDenied` on vector store | You need Azure AI User on the project; see step 4 |
| Actions login fails with `AADSTS700213: No matching federated identity record` | The subject GitHub presented is in the error message. Add a credential with exactly that subject: `az ad app federated-credential create --id <client-id> --parameters '{"name":"github-env-dev","issuer":"https://token.actions.githubusercontent.com","subject":"<subject from error>","audiences":["api://AzureADTokenExchange"]}'` then re-run the job |
