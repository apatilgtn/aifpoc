// APIM Developer in internal VNet mode (plan Task 9, service only).
// APIs and policies are deployed separately by apim-apis.bicep.
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param prefix string = 'aifpoc'
param publisherEmail string
param publisherName string = 'AIFoundry POC'

var suffix = substring(uniqueString(resourceGroup().id), 0, 6)
var apimName = 'apim-${prefix}-${suffix}'

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' existing = {
  name: '${prefix}-vnet'
}

resource apimSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' existing = {
  parent: vnet
  name: 'snet-apim'
}

// Management-plane IP required by stv2 VNet injection (port 3443 from the ApiManagement tag only).
resource apimPip 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: 'pip-${apimName}'
  location: location
  sku: { name: 'Standard' }
  properties: {
    publicIPAllocationMethod: 'Static'
    dnsSettings: { domainNameLabel: apimName }
  }
}

resource apim 'Microsoft.ApiManagement/service@2024-05-01' = {
  name: apimName
  location: location
  sku: { name: 'Developer', capacity: 1 }
  identity: { type: 'SystemAssigned' }
  properties: {
    publisherEmail: publisherEmail
    publisherName: publisherName
    virtualNetworkType: 'Internal'
    virtualNetworkConfiguration: { subnetResourceId: apimSubnet.id }
    publicIpAddressId: apimPip.id
  }
}

resource apimZone 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: 'azure-api.net'
  location: 'global'
}

resource apimZoneLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = {
  parent: apimZone
  name: '${prefix}-vnet-link'
  location: 'global'
  properties: { registrationEnabled: false, virtualNetwork: { id: vnet.id } }
}

resource apimRecords 'Microsoft.Network/privateDnsZones/A@2024-06-01' = [for host in [ apimName, '${apimName}.portal', '${apimName}.developer', '${apimName}.management', '${apimName}.scm' ]: {
  parent: apimZone
  name: host
  properties: {
    ttl: 300
    aRecords: [ { ipv4Address: apim.properties.privateIPAddresses[0] } ]
  }
}]

output apimName string = apim.name
output apimGatewayHost string = '${apim.name}.azure-api.net'
output apimPrivateIp string = apim.properties.privateIPAddresses[0]
output apimPrincipalId string = apim.identity.principalId
