// Container Apps environment (internal) and the three apps (plan Task 10).
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param prefix string = 'aifpoc'
param acrName string
param imageTag string
param logAnalyticsName string
param tenantId string = tenant().tenantId
param subscriptionId string = subscription().subscriptionId
param chatApiAppId string
param toolsServiceAppId string
@description('Client (app) ID of the APIM managed identity: the only caller the tools service accepts.')
param apimIdentityAppId string
param apimGatewayHost string
param billingAccountId string = ''
param billingProfileId string = ''
@description('Key Vault holding the Jira/Confluence/ServiceNow settings and credentials.')
param keyVaultUrl string
@description('Allow create/update on Jira, Confluence and ServiceNow (APIM also requires Tools.Write).')
param writesEnabled bool = true

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' existing = {
  name: '${prefix}-vnet'
}

resource acaSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' existing = {
  parent: vnet
  name: 'snet-aca'
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = {
  name: acrName
}

resource law 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: logAnalyticsName
}

resource toolsIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: 'id-tools-service'
}

// Pull-only identity for the UI and orchestrator (they need no Azure access at runtime).
resource pullIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-acr-pull'
  location: location
}

var acrPull = '7f951dda-4ed3-4680-a7ca-43fe172d538d'

resource pullRolePull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: acr
  name: guid(acr.id, pullIdentity.id, acrPull)
  properties: {
    principalId: pullIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPull)
  }
}

resource pullRoleTools 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: acr
  name: guid(acr.id, toolsIdentity.id, acrPull)
  properties: {
    principalId: toolsIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', acrPull)
  }
}

resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: 'cae-${prefix}'
  location: location
  properties: {
    vnetConfiguration: { internal: true, infrastructureSubnetId: acaSubnet.id }
    workloadProfiles: [ { name: 'Consumption', workloadProfileType: 'Consumption' } ]
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: law.properties.customerId
        sharedKey: law.listKeys().primarySharedKey
      }
    }
  }
}

module envDns 'modules/aca-dns.bicep' = {
  name: 'aca-private-dns'
  params: {
    zoneName: env.properties.defaultDomain
    staticIp: env.properties.staticIp
    vnetId: vnet.id
    linkName: '${prefix}-vnet-link'
  }
}

// Exactly one replica each (review R4): conversation history (orchestrator) and pending changes
// awaiting approval (tools service) are held in memory, so a second replica would not see them and
// scaling to zero would drop them. A restart still clears both; shared storage is the lasting fix.
var scale = { minReplicas: 1, maxReplicas: 1 }

resource toolsApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-tools-service'
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${toolsIdentity.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      ingress: {
        external: true
        targetPort: 8080
        transport: 'auto'
        ipSecurityRestrictions: [ { name: 'apim-only', action: 'Allow', ipAddressRange: '10.10.4.0/27' } ]
      }
      registries: [ { server: acr.properties.loginServer, identity: toolsIdentity.id } ]
    }
    template: {
      containers: [ {
        name: 'tools-service'
        image: '${acr.properties.loginServer}/tools-service:${imageTag}'
        resources: { cpu: json('0.5'), memory: '1Gi' }
        env: [
          { name: 'SUBSCRIPTION_ID', value: subscriptionId }
          { name: 'TENANT_ID', value: tenantId }
          { name: 'SERVICE_AUDIENCE', value: 'api://${toolsServiceAppId}' }
          { name: 'EXPECTED_CALLER_APPID', value: apimIdentityAppId }
          { name: 'ENVIRONMENT', value: 'azure' }
          { name: 'AZURE_CLIENT_ID', value: toolsIdentity.properties.clientId }
          { name: 'BILLING_ACCOUNT_ID', value: billingAccountId }
          { name: 'BILLING_PROFILE_ID', value: billingProfileId }
          { name: 'KEY_VAULT_URL', value: keyVaultUrl }
          { name: 'WRITES_ENABLED', value: writesEnabled ? 'true' : 'false' }
        ]
      } ]
      scale: scale
    }
  }
  dependsOn: [ pullRolePull, pullRoleTools ]
}

resource orchestratorApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-chat-orchestrator'
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${pullIdentity.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      ingress: { external: false, targetPort: 8000, transport: 'auto', allowInsecure: true }
      registries: [ { server: acr.properties.loginServer, identity: pullIdentity.id } ]
    }
    template: {
      containers: [ {
        name: 'orchestrator'
        image: '${acr.properties.loginServer}/orchestrator:${imageTag}'
        resources: { cpu: json('0.5'), memory: '1Gi' }
        env: [
          { name: 'TENANT_ID', value: tenantId }
          { name: 'CHAT_API_AUDIENCE', value: '${chatApiAppId},api://${chatApiAppId}' }
          { name: 'AGENT_API_URL', value: 'https://${apimGatewayHost}/agent/responses' }
          { name: 'ENVIRONMENT', value: 'azure' }
        ]
      } ]
      scale: scale
    }
  }
  dependsOn: [ pullRolePull, pullRoleTools ]
}

resource uiApp 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'ca-chat-ui'
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${pullIdentity.id}': {} } }
  properties: {
    environmentId: env.id
    workloadProfileName: 'Consumption'
    configuration: {
      ingress: {
        external: true
        targetPort: 8080
        transport: 'auto'
        ipSecurityRestrictions: [ { name: 'access-subnet-only', action: 'Allow', ipAddressRange: '10.10.2.0/24' } ]
      }
      registries: [ { server: acr.properties.loginServer, identity: pullIdentity.id } ]
    }
    template: {
      containers: [ {
        name: 'web'
        image: '${acr.properties.loginServer}/web:${imageTag}'
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        env: [ { name: 'ORCHESTRATOR_URL', value: 'http://ca-chat-orchestrator' } ]
      } ]
      scale: { minReplicas: 1, maxReplicas: 2 }
    }
  }
  dependsOn: [ pullRolePull, pullRoleTools ]
}

output defaultDomain string = env.properties.defaultDomain
output uiUrl string = 'https://${uiApp.properties.configuration.ingress.fqdn}'
output toolsUrl string = 'https://${toolsApp.properties.configuration.ingress.fqdn}'
output orchestratorFqdn string = orchestratorApp.properties.configuration.ingress.fqdn
