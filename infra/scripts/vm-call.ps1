# Runs ON the access VM (via `az vm run-command invoke`). Makes one HTTPS call from inside
# the VNet using a token from the VM's managed identity: no token leaves the VM.
param(
    [Parameter(Mandatory)] [string]$Url,
    [string]$Method = 'GET',
    [string]$Resource = 'https://ai.azure.com',
    [string]$BodyB64 = '',
    [switch]$NoAuth
)
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$headers = @{ 'Content-Type' = 'application/json' }
if (-not $NoAuth) {
    $imds = "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=$([uri]::EscapeDataString($Resource))"
    $tok = (Invoke-RestMethod -Headers @{ Metadata = 'true' } -Uri $imds).access_token
    $headers['Authorization'] = "Bearer $tok"
}
$params = @{ Uri = $Url; Method = $Method; Headers = $headers; UseBasicParsing = $true; TimeoutSec = 170 }
if ($BodyB64) { $params['Body'] = [Text.Encoding]::UTF8.GetBytes([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($BodyB64))) }
try {
    $r = Invoke-WebRequest @params
    Write-Output "STATUS $($r.StatusCode)"
    Write-Output $r.Content
} catch {
    $resp = $_.Exception.Response
    if ($resp) {
        $reader = New-Object IO.StreamReader($resp.GetResponseStream())
        Write-Output "STATUS $([int]$resp.StatusCode)"
        Write-Output $reader.ReadToEnd()
    } else {
        Write-Output "ERROR $($_.Exception.Message)"
    }
}
