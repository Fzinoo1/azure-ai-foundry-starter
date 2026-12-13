// Agent service: Log Analytics, Application Insights, a user-assigned managed identity,
// a Container Apps environment and one Container App that calls the existing Foundry project.
//
// The Foundry resource, project and model deployment are referenced as `existing`: this
// template never creates or changes them. Deploy with:
//   az deployment group create -g rg-foundry-starter -f infra/agent-service.bicep \
//     -p foundryName=... projectName=... projectEndpoint=... modelDeploymentName=... image=...

targetScope = 'resourceGroup'

@description('Name of the existing Foundry (AIServices) resource.')
param foundryName string

@description('Name of the existing project under the Foundry resource.')
param projectName string

@description('Project endpoint, from the main.bicep deployment output projectEndpoint.')
param projectEndpoint string

@description('Existing model deployment name, from the main.bicep deployment output modelDeploymentName.')
param modelDeploymentName string

@description('Container image, for example ghcr.io/fzinoo1/foundry-agent-service:<sha>. The package must be public.')
param image string

@description('Version label shown by /healthz.')
param appVersion string = 'dev'

param location string = resourceGroup().location

@description('Prefix for the new resources.')
param namePrefix string = 'agentsvc'

@description('Requests per minute per client IP.')
param rateLimitPerMinute int = 10

param tags object = {
  project: 'azure-ai-foundry-starter'
  component: 'agent-service'
  environment: 'dev'
  iac: 'bicep'
  data: 'synthetic'
}

// ---------------------------------------------------------------------------
// Existing Foundry resources. A wrong name fails the deployment instead of creating anything.
// ---------------------------------------------------------------------------
resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' existing = {
  name: foundryName
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-06-01' existing = {
  parent: foundry
  name: projectName
}

resource modelDeployment 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' existing = {
  parent: foundry
  name: modelDeploymentName
}

// ---------------------------------------------------------------------------
// Monitoring: one workspace, capped at 0.1 GB a day, with Application Insights on top.
// ---------------------------------------------------------------------------
resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${namePrefix}-logs'
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
    workspaceCapping: {
      dailyQuotaGb: json('0.1')
    }
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: '${namePrefix}-appi'
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
    DisableLocalAuth: true // telemetry is accepted only with an Entra token
    IngestionMode: 'LogAnalytics'
  }
}

// ---------------------------------------------------------------------------
// Identity used by the app for Foundry and for Application Insights.
// ---------------------------------------------------------------------------
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-id'
  location: location
  tags: tags
}

// Azure AI User: the narrowest built-in role that allows model calls through the project endpoint.
var azureAIUserRoleId = '53ca6127-db72-4b80-b1b0-d745d6d5456d'

resource foundryRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(project.id, identity.id, azureAIUserRoleId)
  scope: project
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', azureAIUserRoleId)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// Monitoring Metrics Publisher on this Application Insights resource only.
var metricsPublisherRoleId = '3913510d-42f4-4e42-8a64-420c390055eb'

resource telemetryRole 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(appInsights.id, identity.id, metricsPublisherRoleId)
  scope: appInsights
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', metricsPublisherRoleId)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// ---------------------------------------------------------------------------
// Container Apps environment. Azure creates it with workload profiles; only the Consumption
// profile exists, so billing is per use with no dedicated-plan charge. Logs go to the workspace through a diagnostic
// setting, so no workspace key is handed to the environment.
// ---------------------------------------------------------------------------
resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${namePrefix}-env'
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'azure-monitor'
    }
  }
}

resource environmentLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-log-analytics'
  scope: environment
  properties: {
    workspaceId: workspace.id
    logs: [
      {
        categoryGroup: 'allLogs'
        enabled: true
      }
    ]
  }
}

resource app 'Microsoft.App/containerApps@2024-03-01' = {
  name: '${namePrefix}-app'
  location: location
  tags: tags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identity.id}': {}
    }
  }
  dependsOn: [
    foundryRole
    telemetryRole
  ]
  properties: {
    environmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
      }
      // No registries block: the image is pulled anonymously from a public GHCR package.
    }
    template: {
      containers: [
        {
          name: 'agent-service'
          image: image
          resources: {
            cpu: json('0.25')
            memory: '0.5Gi'
          }
          env: [
            { name: 'AGENT_MODE', value: 'foundry' }
            { name: 'FOUNDRY_PROJECT_ENDPOINT', value: projectEndpoint }
            { name: 'FOUNDRY_MODEL', value: modelDeployment.name }
            { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
            { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsights.properties.ConnectionString }
            { name: 'OTEL_SERVICE_NAME', value: 'foundry-agent-service' }
            { name: 'RATE_LIMIT_PER_MINUTE', value: string(rateLimitPerMinute) }
            { name: 'APP_VERSION', value: appVersion }
          ]
          probes: [
            {
              type: 'Liveness'
              httpGet: {
                path: '/healthz'
                port: 8000
              }
              initialDelaySeconds: 5
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/healthz'
                port: 8000
              }
              initialDelaySeconds: 3
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: {
        minReplicas: 0
        maxReplicas: 1
        rules: [
          {
            name: 'http'
            http: {
              metadata: {
                concurrentRequests: '20'
              }
            }
          }
        ]
      }
    }
  }
}

output appName string = app.name
output appUrl string = 'https://${app.properties.configuration.ingress.fqdn}'
output identityClientId string = identity.properties.clientId
output workspaceName string = workspace.name
output appInsightsName string = appInsights.name
