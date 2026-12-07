#!/usr/bin/env bash
# One-shot local deploy. Usage: scripts/deploy.sh <resource-group> [location]
set -euo pipefail
RG="${1:?resource group name required}"
LOC="${2:-uksouth}"

echo "==> Signed in as: $(az account show --query user.name -o tsv) on $(az account show --query name -o tsv)"
ME=$(az ad signed-in-user show --query id -o tsv)

az group create --name "$RG" --location "$LOC" --output none
echo "==> Resource group $RG ready in $LOC"

echo "==> Validating template"
az deployment group validate --resource-group "$RG" \
  --template-file infra/main.bicep --parameters infra/main.bicepparam \
  --parameters developerPrincipalId="$ME" location="$LOC" --output none

echo "==> Deploying (3-6 minutes)"
az deployment group create --resource-group "$RG" --name foundry-starter \
  --template-file infra/main.bicep --parameters infra/main.bicepparam \
  --parameters developerPrincipalId="$ME" location="$LOC" \
  --query "{state: properties.provisioningState, endpoint: properties.outputs.projectEndpoint.value, model: properties.outputs.modelDeploymentName.value}" -o table

ENDPOINT=$(az deployment group show -g "$RG" -n foundry-starter --query properties.outputs.projectEndpoint.value -o tsv)
MODEL=$(az deployment group show -g "$RG" -n foundry-starter --query properties.outputs.modelDeploymentName.value -o tsv)
cat > agent/.env <<ENV
PROJECT_ENDPOINT=$ENDPOINT
MODEL_DEPLOYMENT_NAME=$MODEL
ENV
echo "==> Wrote agent/.env. Next: cd agent && python file_search_agent.py"
