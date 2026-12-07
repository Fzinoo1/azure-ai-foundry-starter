// Microsoft Foundry (formerly Azure AI Foundry): one Foundry resource, one project,
// one model deployment, and a role assignment so the deployer can use the project.
//
// Shapes follow the official sample (microsoft-foundry/foundry-samples,
// infrastructure-setup-bicep/00-basic). Deploy with:
//   az deployment group create -g <rg> -f infra/main.bicep -p infra/main.bicepparam

targetScope = 'resourceGroup'

@description('Globally unique name for the Foundry resource. Lowercase letters, numbers, hyphens; 2-64 chars.')
@minLength(2)
@maxLength(64)
param aiFoundryName string

@description('Project name under the Foundry resource.')
param aiProjectName string = '${aiFoundryName}-proj'

@description('Region. uksouth, swedencentral and eastus2 have broad model availability.')
@allowed([
  'uksouth'
  'northeurope'
  'westeurope'
  'swedencentral'
  'eastus'
  'eastus2'
  'westus3'
])
param location string = 'uksouth'

@description('Model to deploy. Check availability for the region in the Foundry model catalogue.')
param modelName string = 'gpt-4.1-mini'
param modelVersion string = '2025-04-14'
param modelFormat string = 'OpenAI'

@description('Thousands of tokens per minute for the deployment.')
@minValue(1)
@maxValue(100)
param modelCapacity int = 10

@description('Object id of the user or service principal that will run agents. Leave empty to skip the role assignment.')
param developerPrincipalId string = ''

@description('Tags applied to every resource.')
param tags object = {
  project: 'azure-ai-foundry-starter'
  environment: 'dev'
  iac: 'bicep'
}

// ---------------------------------------------------------------------------
// Foundry resource: a Cognitive Services account of kind AIServices with
// project management enabled. It is both the model provider and the hub.
// ---------------------------------------------------------------------------
resource aiFoundry 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: aiFoundryName
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  sku: {
    name: 'S0'
  }
  kind: 'AIServices'
  properties: {
    allowProjectManagement: true
    customSubDomainName: aiFoundryName
    publicNetworkAccess: 'Enabled'
    disableLocalAuth: false
  }
}

// ---------------------------------------------------------------------------
// Project: the unit developers work in. Files, agents, evaluations and
// connections are scoped here. Has its own managed identity.
// ---------------------------------------------------------------------------
resource aiProject 'Microsoft.CognitiveServices/accounts/projects@2025-06-01' = {
  name: aiProjectName
  parent: aiFoundry
  location: location
  tags: tags
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    displayName: aiProjectName
    description: 'Starter project: file-search agent over renting guidance'
  }
}

// ---------------------------------------------------------------------------
// Model deployment on the Foundry resource. GlobalStandard is the pay-as-you-go
// SKU; capacity is in thousands of tokens per minute.
// ---------------------------------------------------------------------------
resource modelDeployment 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: aiFoundry
  name: modelName
  // The service rejects concurrent operations on one account (RequestConflict), so the
  // deployment must wait for the project rather than run in parallel with it.
  dependsOn: [
    aiProject
  ]
  sku: {
    name: 'GlobalStandard'
    capacity: modelCapacity
  }
  properties: {
    model: {
      name: modelName
      format: modelFormat
      version: modelVersion
    }
    versionUpgradeOption: 'OnceNewDefaultVersionAvailable'
  }
}

// ---------------------------------------------------------------------------
// Role assignment: "Azure AI User" (renamed "Foundry User" in the portal) lets
// the principal create and run agents and call deployed models in this project.
// ---------------------------------------------------------------------------
var azureAIUserRoleId = '53ca6127-db72-4b80-b1b0-d745d6d5456d'

resource developerRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!empty(developerPrincipalId)) {
  name: guid(aiProject.id, developerPrincipalId, azureAIUserRoleId)
  scope: aiProject
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', azureAIUserRoleId)
    principalId: developerPrincipalId
    principalType: 'User'
  }
}

// ---------------------------------------------------------------------------
// Outputs the agent script needs.
// ---------------------------------------------------------------------------
output foundryResourceId string = aiFoundry.id
output projectResourceId string = aiProject.id
output projectEndpoint string = aiProject.properties.endpoints['AI Foundry API']
output modelDeploymentName string = modelDeployment.name
