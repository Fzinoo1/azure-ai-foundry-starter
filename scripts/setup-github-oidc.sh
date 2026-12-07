#!/usr/bin/env bash
# Lets GitHub Actions deploy to your subscription WITHOUT a stored secret, using OpenID
# Connect federated credentials. Run once. Usage:
#   scripts/setup-github-oidc.sh <github-user>/<repo> <resource-group>
set -euo pipefail
REPO="${1:?owner/repo required}"
RG="${2:?resource group required}"
APP_NAME="github-${REPO//\//-}-deployer"

SUB=$(az account show --query id -o tsv)
TENANT=$(az account show --query tenantId -o tsv)

echo "==> App registration $APP_NAME"
APP_ID=$(az ad app create --display-name "$APP_NAME" --query appId -o tsv)
az ad sp create --id "$APP_ID" --output none || true
SP_ID=$(az ad sp show --id "$APP_ID" --query id -o tsv)

echo "==> Contributor on resource group $RG only (least privilege)"
az role assignment create --assignee-object-id "$SP_ID" --assignee-principal-type ServicePrincipal \
  --role Contributor --scope "/subscriptions/$SUB/resourceGroups/$RG" --output none
# Needed to create the role assignment inside main.bicep
az role assignment create --assignee-object-id "$SP_ID" --assignee-principal-type ServicePrincipal \
  --role "Role Based Access Control Administrator" --scope "/subscriptions/$SUB/resourceGroups/$RG" --output none

# GitHub presents a different OIDC subject depending on how the job runs:
#   ref:refs/heads/main   plain push jobs with no environment
#   pull_request          jobs triggered by a PR
#   environment:dev       any job with `environment: dev` (our deploy job)
# Every subject the workflow can present needs its own federated credential.
# GitHub may also embed owner and repo ids in the subject (owner@id/repo@id); if a login
# fails with AADSTS700213, copy the exact subject from the error into a new credential.
echo "==> Federated credentials for main branch, pull requests and the dev environment"
for SUBJECT in "repo:${REPO}:ref:refs/heads/main" "repo:${REPO}:pull_request" "repo:${REPO}:environment:dev"; do
  NAME=$(echo "$SUBJECT" | tr ':/' '--')
  az ad app federated-credential create --id "$APP_ID" --parameters "{
    \"name\": \"$NAME\",
    \"issuer\": \"https://token.actions.githubusercontent.com\",
    \"subject\": \"$SUBJECT\",
    \"audiences\": [\"api://AzureADTokenExchange\"]
  }" --output none
done

cat <<MSG

Add these as repository secrets (Settings -> Secrets and variables -> Actions):
  AZURE_CLIENT_ID        $APP_ID
  AZURE_TENANT_ID        $TENANT
  AZURE_SUBSCRIPTION_ID  $SUB
And this as a repository variable:
  AZURE_RESOURCE_GROUP   $RG
MSG
