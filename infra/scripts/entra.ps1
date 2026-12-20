<#
.SYNOPSIS
  Creates the POC's Entra objects. Idempotent: looks each object up by display name first.
  No client secrets or certificates are created.
.PARAMETER RedirectUri
  Optional SPA redirect URI to add to app-aifpoc-chat-ui (the UI's internal https address).
#>
param([string]$RedirectUri = "")

$ErrorActionPreference = "Stop"
$Tenant = "93dc571f-0e38-4e95-8b30-2add188e3958"
$OwnerOid = "3efa38a7-c6d5-4b30-9951-6dbaa4c6e9b4"
$Graph = "https://graph.microsoft.com/v1.0"
$OutFile = Join-Path $PSScriptRoot "..\entra.outputs.json"
$TmpDir = Join-Path $env:TEMP "aifpoc-entra"
New-Item -ItemType Directory -Force -Path $TmpDir | Out-Null

function Invoke-Graph([string]$Method, [string]$Url, $Body = $null) {
    $azArgs = @("rest", "--method", $Method, "--url", $Url, "--headers", "Content-Type=application/json")
    if ($null -ne $Body) {
        $file = Join-Path $TmpDir ([guid]::NewGuid().ToString() + ".json")
        ($Body | ConvertTo-Json -Depth 20) | Set-Content -Path $file -Encoding ascii
        $azArgs += @("--body", "@$file")
    }
    $out = & az @azArgs
    if ($LASTEXITCODE -ne 0) { throw "Graph $Method $Url failed" }
    if ($out) { return ($out | Out-String | ConvertFrom-Json) }
}

function Get-OrCreateApp([string]$Name, [hashtable]$Extra) {
    $found = (Invoke-Graph GET "$Graph/applications?`$filter=displayName eq '$Name'").value
    if ($found.Count -gt 0) { Write-Host "exists: $Name"; return $found[0] }
    $body = @{ displayName = $Name; signInAudience = "AzureADMyOrg" } + $Extra
    Write-Host "created: $Name"
    return Invoke-Graph POST "$Graph/applications" $body
}

function Get-OrCreateSp([string]$AppId) {
    $found = (Invoke-Graph GET "$Graph/servicePrincipals?`$filter=appId eq '$AppId'").value
    if ($found.Count -gt 0) { return $found[0] }
    return Invoke-Graph POST "$Graph/servicePrincipals" @{ appId = $AppId }
}

function New-Role([string]$Value, [string]$Name, [string[]]$Members, [string]$Id) {
    return @{ id = $Id; value = $Value; displayName = $Name; description = $Name; allowedMemberTypes = $Members; isEnabled = $true }
}

function Get-RoleId($App, [string]$Value) { return ($App.appRoles | Where-Object { $_.value -eq $Value }).id }

function Ensure-RoleAssignment([string]$ResourceSpId, [string]$PrincipalId, [string]$RoleId) {
    $existing = (Invoke-Graph GET "$Graph/servicePrincipals/$ResourceSpId/appRoleAssignedTo").value |
        Where-Object { $_.principalId -eq $PrincipalId -and $_.appRoleId -eq $RoleId }
    if ($existing) { Write-Host "exists: role assignment $RoleId -> $PrincipalId"; return }
    Invoke-Graph POST "$Graph/servicePrincipals/$ResourceSpId/appRoleAssignedTo" @{
        principalId = $PrincipalId; resourceId = $ResourceSpId; appRoleId = $RoleId } | Out-Null
    Write-Host "created: role assignment $RoleId -> $PrincipalId"
}

# 1. Group of approved users ------------------------------------------------------------
$groupName = "sg-aifoundry-poc-users"
$group = (Invoke-Graph GET "$Graph/groups?`$filter=displayName eq '$groupName'").value | Select-Object -First 1
if (-not $group) {
    $group = Invoke-Graph POST "$Graph/groups" @{ displayName = $groupName; mailEnabled = $false; mailNickname = $groupName; securityEnabled = $true }
    Write-Host "created: $groupName"
} else { Write-Host "exists: $groupName" }
$members = (Invoke-Graph GET "$Graph/groups/$($group.id)/members?`$select=id").value.id
if ($members -notcontains $OwnerOid) {
    Invoke-Graph POST "$Graph/groups/$($group.id)/members/`$ref" @{ "@odata.id" = "$Graph/directoryObjects/$OwnerOid" } | Out-Null
    Write-Host "added: owner to $groupName"
}

# 2. Chat API (orchestrator + APIM agent API) ------------------------------------------
$chatApi = Get-OrCreateApp "app-aifpoc-chat-api" @{
    api = @{ requestedAccessTokenVersion = 2; oauth2PermissionScopes = @(@{
        id = [guid]::NewGuid().ToString(); value = "Chat.Ask"; type = "User"; isEnabled = $true
        adminConsentDisplayName = "Ask the ops assistant"; adminConsentDescription = "Ask the ops assistant questions"
        userConsentDisplayName = "Ask the ops assistant"; userConsentDescription = "Ask the ops assistant questions" }) }
    appRoles = @(New-Role "Chat.User" "Chat user" @("User") ([guid]::NewGuid().ToString()))
}
if (-not $chatApi.identifierUris -or $chatApi.identifierUris.Count -eq 0) {
    Invoke-Graph PATCH "$Graph/applications/$($chatApi.id)" @{ identifierUris = @("api://$($chatApi.appId)") } | Out-Null
}
$chatApi = Invoke-Graph GET "$Graph/applications/$($chatApi.id)"
$chatApiSp = Get-OrCreateSp $chatApi.appId
Invoke-Graph PATCH "$Graph/servicePrincipals/$($chatApiSp.id)" @{ appRoleAssignmentRequired = $true } | Out-Null
$chatUserRoleId = Get-RoleId $chatApi "Chat.User"
Ensure-RoleAssignment $chatApiSp.id $group.id $chatUserRoleId
# Chat.Writer: only members of sg-aifoundry-poc-writers reach the agent that can change records.
if (-not (Get-RoleId $chatApi "Chat.Writer")) {
    $roles = @($chatApi.appRoles) + @(New-Role "Chat.Writer" "Chat writer (may change Jira, Confluence, ServiceNow)" @("User") ([guid]::NewGuid().ToString()))
    Invoke-Graph PATCH "$Graph/applications/$($chatApi.id)" @{ appRoles = $roles } | Out-Null
    $chatApi = Invoke-Graph GET "$Graph/applications/$($chatApi.id)"
    Write-Host "created: role Chat.Writer"
} else { Write-Host "exists: role Chat.Writer" }
$writersName = "sg-aifoundry-poc-writers"
$writers = (Invoke-Graph GET "$Graph/groups?`$filter=displayName eq '$writersName'").value | Select-Object -First 1
if (-not $writers) {
    $writers = Invoke-Graph POST "$Graph/groups" @{ displayName = $writersName; mailEnabled = $false; mailNickname = $writersName; securityEnabled = $true }
    Write-Host "created: $writersName"
} else { Write-Host "exists: $writersName" }
$wmembers = (Invoke-Graph GET "$Graph/groups/$($writers.id)/members?`$select=id").value.id
if ($wmembers -notcontains $OwnerOid) {
    Invoke-Graph POST "$Graph/groups/$($writers.id)/members/`$ref" @{ "@odata.id" = "$Graph/directoryObjects/$OwnerOid" } | Out-Null
    Write-Host "added: owner to $writersName"
}
$chatWriterRoleId = Get-RoleId $chatApi "Chat.Writer"
Ensure-RoleAssignment $chatApiSp.id $writers.id $chatWriterRoleId
$chatAskScopeId = ($chatApi.api.oauth2PermissionScopes | Where-Object { $_.value -eq "Chat.Ask" }).id

# 3. Chat UI (SPA, public client) --------------------------------------------------------
$chatUi = Get-OrCreateApp "app-aifpoc-chat-ui" @{
    spa = @{ redirectUris = @() }
    requiredResourceAccess = @(@{ resourceAppId = $chatApi.appId; resourceAccess = @(@{ id = $chatAskScopeId; type = "Scope" }) })
}
if ($RedirectUri) {
    $uris = @($chatUi.spa.redirectUris) + $RedirectUri | Where-Object { $_ } | Select-Object -Unique
    Invoke-Graph PATCH "$Graph/applications/$($chatUi.id)" @{ spa = @{ redirectUris = @($uris) } } | Out-Null
    Write-Host "redirect URIs: $($uris -join ', ')"
}
$chatUiSp = Get-OrCreateSp $chatUi.appId
$grant = (Invoke-Graph GET "$Graph/oauth2PermissionGrants?`$filter=clientId eq '$($chatUiSp.id)'").value |
    Where-Object { $_.resourceId -eq $chatApiSp.id }
if (-not $grant) {
    Invoke-Graph POST "$Graph/oauth2PermissionGrants" @{ clientId = $chatUiSp.id; consentType = "AllPrincipals"; resourceId = $chatApiSp.id; scope = "Chat.Ask" } | Out-Null
    Write-Host "created: admin consent for Chat.Ask"
} else { Write-Host "exists: admin consent for Chat.Ask" }

# 4. Tools API (APIM tools API) and tools service ----------------------------------------
$toolsApi = Get-OrCreateApp "app-aifpoc-tools-api" @{
    appRoles = @(New-Role "Tools.Read" "Read tools" @("Application") ([guid]::NewGuid().ToString())) }
$toolsService = Get-OrCreateApp "app-aifpoc-tools-service" @{
    appRoles = @(New-Role "Caller" "Call the integration service" @("Application") ([guid]::NewGuid().ToString())) }
foreach ($app in @($toolsApi, $toolsService)) {
    if (-not $app.identifierUris -or $app.identifierUris.Count -eq 0) {
        Invoke-Graph PATCH "$Graph/applications/$($app.id)" @{ identifierUris = @("api://$($app.appId)") } | Out-Null
    }
}
$toolsApi = Invoke-Graph GET "$Graph/applications/$($toolsApi.id)"
# Tools.Write: needed (on top of Tools.Read) for Jira/Confluence/ServiceNow changes through APIM.
if (-not (Get-RoleId $toolsApi "Tools.Write")) {
    $roles = @($toolsApi.appRoles) + @(New-Role "Tools.Write" "Change records through tools" @("Application") ([guid]::NewGuid().ToString()))
    Invoke-Graph PATCH "$Graph/applications/$($toolsApi.id)" @{ appRoles = $roles } | Out-Null
    $toolsApi = Invoke-Graph GET "$Graph/applications/$($toolsApi.id)"
    Write-Host "created: role Tools.Write"
} else { Write-Host "exists: role Tools.Write" }
$toolsService = Invoke-Graph GET "$Graph/applications/$($toolsService.id)"
$toolsApiSp = Get-OrCreateSp $toolsApi.appId
$toolsServiceSp = Get-OrCreateSp $toolsService.appId
foreach ($sp in @($toolsApiSp, $toolsServiceSp)) {
    Invoke-Graph PATCH "$Graph/servicePrincipals/$($sp.id)" @{ appRoleAssignmentRequired = $true } | Out-Null
}

# 5. Outputs (IDs only, no secrets) -------------------------------------------------------
$out = [ordered]@{
    tenantId = $Tenant; groupId = $group.id
    chatUiClientId = $chatUi.appId
    chatApiAppId = $chatApi.appId; chatApiAppIdUri = "api://$($chatApi.appId)"; chatApiSpId = $chatApiSp.id
    chatUserRoleId = $chatUserRoleId; chatWriterRoleId = $chatWriterRoleId; writersGroupId = $writers.id; chatAskScope = "api://$($chatApi.appId)/Chat.Ask"
    toolsApiAppId = $toolsApi.appId; toolsApiAppIdUri = "api://$($toolsApi.appId)"; toolsApiSpId = $toolsApiSp.id
    toolsReadRoleId = (Get-RoleId $toolsApi "Tools.Read"); toolsWriteRoleId = (Get-RoleId $toolsApi "Tools.Write")
    toolsServiceAppId = $toolsService.appId; toolsServiceAppIdUri = "api://$($toolsService.appId)"
    toolsServiceSpId = $toolsServiceSp.id; toolsServiceCallerRoleId = (Get-RoleId $toolsService "Caller")
}
$out | ConvertTo-Json | Set-Content -Path $OutFile -Encoding utf8
Write-Host "wrote $OutFile"
Remove-Item -Recurse -Force $TmpDir
