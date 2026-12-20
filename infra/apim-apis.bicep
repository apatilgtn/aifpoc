// APIM APIs, policies and the App Insights logger (plan Tasks 9 and 11).
targetScope = 'resourceGroup'

param apimName string
param tenantId string = tenant().tenantId
param chatApiAppId string
param toolsApiAppId string
param toolsServiceAppId string
@description('Foundry project endpoint, e.g. https://<account>.services.ai.azure.com/api/projects/<project>')
param projectEndpoint string
@description('Agent name. Empty = send prompts straight to the model deployment (Task 9 risk check).')
param agentName string = ''
@description('Read-only agent for users without Chat.Writer.')
param readAgentName string = ''
param modelDeployment string = 'gpt-4.1-mini'
@description('https://ca-tools-service.<aca default domain>; placeholder until Task 10.')
param toolsBackendUrl string = 'https://tools-backend.invalid'
param appInsightsName string = ''

resource apim 'Microsoft.ApiManagement/service@2024-05-01' existing = {
  name: apimName
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' existing = if (!empty(appInsightsName)) {
  name: appInsightsName
}

resource logger 'Microsoft.ApiManagement/service/loggers@2024-05-01' = if (!empty(appInsightsName)) {
  parent: apim
  name: 'appinsights'
  properties: {
    loggerType: 'applicationInsights'
    resourceId: appInsights.id
    credentials: { connectionString: appInsights!.properties.ConnectionString }
  }
}

var agentPolicy = replace(replace(replace(replace(replace(replace(loadTextContent('apim/agent-api-policy.xml'),
  '__TENANT_ID__', tenantId),
  '__CHAT_API_APP_ID__', chatApiAppId),
  '__AGENT_NAME__', agentName),
  '__READ_AGENT_NAME__', readAgentName),
  '__MODEL_DEPLOYMENT__', modelDeployment),
  '__PROJECT_ENDPOINT__', projectEndpoint)

var toolsPolicy = replace(replace(replace(replace(loadTextContent('apim/tools-api-policy.xml'),
  '__TENANT_ID__', tenantId),
  '__TOOLS_API_APP_ID__', toolsApiAppId),
  '__TOOLS_SERVICE_APP_ID__', toolsServiceAppId),
  '__TOOLS_BACKEND_URL__', toolsBackendUrl)

// ---------- agent API: POST /agent/responses ----------
resource agentApi 'Microsoft.ApiManagement/service/apis@2024-05-01' = {
  parent: apim
  name: 'agent'
  properties: {
    displayName: 'Agent'
    path: 'agent'
    protocols: [ 'https' ]
    subscriptionRequired: false
    serviceUrl: '${projectEndpoint}/openai/v1'
  }
}

resource agentOp 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = {
  parent: agentApi
  name: 'responses'
  properties: { displayName: 'Create response', method: 'POST', urlTemplate: '/responses' }
}

resource agentPolicyRes 'Microsoft.ApiManagement/service/apis/policies@2024-05-01' = {
  parent: agentApi
  name: 'policy'
  properties: { format: 'rawxml', value: agentPolicy }
}

// ---------- tools API: GET only (read-only by construction) ----------
resource toolsApi 'Microsoft.ApiManagement/service/apis@2024-05-01' = {
  parent: apim
  name: 'tools'
  properties: {
    displayName: 'Tools'
    path: 'tools'
    protocols: [ 'https' ]
    subscriptionRequired: false
    serviceUrl: toolsBackendUrl
  }
}

var toolsOps = [
  { name: 'azure-get', method: 'GET', url: '/azure/*', display: 'Azure platform reads' }
  { name: 'jira-get', method: 'GET', url: '/jira/*', display: 'Jira reads' }
  { name: 'jira-post', method: 'POST', url: '/jira/*', display: 'Jira changes' }
  { name: 'confluence-get', method: 'GET', url: '/confluence/*', display: 'Confluence reads' }
  { name: 'confluence-post', method: 'POST', url: '/confluence/*', display: 'Confluence create' }
  { name: 'confluence-put', method: 'PUT', url: '/confluence/*', display: 'Confluence update' }
  { name: 'servicenow-get', method: 'GET', url: '/servicenow/*', display: 'ServiceNow reads' }
  { name: 'servicenow-post', method: 'POST', url: '/servicenow/*', display: 'ServiceNow create' }
  { name: 'servicenow-patch', method: 'PATCH', url: '/servicenow/*', display: 'ServiceNow update' }
]

resource toolsOp 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = [for o in toolsOps: {
  parent: toolsApi
  name: o.name
  properties: { displayName: o.display, method: o.method, urlTemplate: o.url }
}]

resource toolsPolicyRes 'Microsoft.ApiManagement/service/apis/policies@2024-05-01' = {
  parent: toolsApi
  name: 'policy'
  properties: { format: 'rawxml', value: toolsPolicy }
}

// ---------- approvals API: the user's own Approve / Cancel for a pending change (review R2) ----------
var approvalsPolicy = replace(replace(replace(replace(loadTextContent('apim/approvals-api-policy.xml'),
  '__TENANT_ID__', tenantId),
  '__CHAT_API_APP_ID__', chatApiAppId),
  '__TOOLS_SERVICE_APP_ID__', toolsServiceAppId),
  '__TOOLS_BACKEND_URL__', toolsBackendUrl)

resource approvalsApi 'Microsoft.ApiManagement/service/apis@2024-05-01' = {
  parent: apim
  name: 'approvals'
  properties: {
    displayName: 'Approvals'
    path: 'approvals'
    protocols: [ 'https' ]
    subscriptionRequired: false
    serviceUrl: '${toolsBackendUrl}/approvals'
  }
}

var approvalOps = [
  { name: 'get-approval', method: 'GET', url: '/{id}', display: 'See a pending change' }
  { name: 'approve', method: 'POST', url: '/{id}/approve', display: 'Approve a pending change' }
  { name: 'cancel', method: 'POST', url: '/{id}/cancel', display: 'Cancel a pending change' }
]

resource approvalOp 'Microsoft.ApiManagement/service/apis/operations@2024-05-01' = [for o in approvalOps: {
  parent: approvalsApi
  name: o.name
  properties: {
    displayName: o.display
    method: o.method
    urlTemplate: o.url
    templateParameters: [ { name: 'id', type: 'string', required: true } ]
  }
}]

resource approvalsPolicyRes 'Microsoft.ApiManagement/service/apis/policies@2024-05-01' = {
  parent: approvalsApi
  name: 'policy'
  properties: { format: 'rawxml', value: approvalsPolicy }
}

// ---------- request logging with correlation + user headers ----------
var diagSettings = {
  alwaysLog: 'allErrors'
  loggerId: empty(appInsightsName) ? '' : logger.id
  sampling: { samplingType: 'fixed', percentage: 100 }
  httpCorrelationProtocol: 'W3C'
  frontend: { request: { headers: [ 'x-correlation-id', 'x-user-upn', 'x-approver-upn' ] }, response: { headers: [] } }
  backend: { request: { headers: [ 'x-correlation-id', 'x-user-upn', 'x-approver-upn' ] }, response: { headers: [] } }
}

resource agentDiag 'Microsoft.ApiManagement/service/apis/diagnostics@2024-05-01' = if (!empty(appInsightsName)) {
  parent: agentApi
  name: 'applicationinsights'
  properties: diagSettings
}

resource toolsDiag 'Microsoft.ApiManagement/service/apis/diagnostics@2024-05-01' = if (!empty(appInsightsName)) {
  parent: toolsApi
  name: 'applicationinsights'
  properties: diagSettings
}

output agentUrl string = '${apim.properties.gatewayUrl}/agent/responses'
resource approvalsDiag 'Microsoft.ApiManagement/service/apis/diagnostics@2024-05-01' = if (!empty(appInsightsName)) {
  parent: approvalsApi
  name: 'applicationinsights'
  properties: diagSettings
}

output approvalsUrl string = '${apim.properties.gatewayUrl}/approvals'
output toolsUrl string = '${apim.properties.gatewayUrl}/tools'
