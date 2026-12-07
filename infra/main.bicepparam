using './main.bicep'

// Change these three. aiFoundryName must be globally unique.
param aiFoundryName = 'fred-foundry-72261'
param location = 'uksouth'
param developerPrincipalId = ''   // az ad signed-in-user show --query id -o tsv

param modelName = 'gpt-4.1-mini'
param modelVersion = '2025-04-14'
param modelCapacity = 10
