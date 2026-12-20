# Runs ON the access VM. Streams POST /agent/responses through APIM with a token from the
# VM's managed identity (which holds Chat.User for the check) and prints each SSE line with
# milliseconds since the request started, to prove events arrive progressively.
param(
    [Parameter(Mandatory)] [string]$Url,
    [Parameter(Mandatory)] [string]$Audience,
    [string]$Prompt = 'Say hello in five words.',
    [int]$MaxLines = 60,
    [string]$SkipDeltas = "no",
    [int]$Width = 160,
    [string]$Field = "input"
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Net.Http
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$imds = "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=$([uri]::EscapeDataString($Audience))"
$tok = (Invoke-RestMethod -Headers @{ Metadata = 'true' } -Uri $imds).access_token
$client = New-Object System.Net.Http.HttpClient
$client.Timeout = [TimeSpan]::FromSeconds(170)
$req = New-Object System.Net.Http.HttpRequestMessage([System.Net.Http.HttpMethod]::Post, $Url)
$req.Headers.Authorization = New-Object System.Net.Http.Headers.AuthenticationHeaderValue('Bearer', $tok)
$req.Headers.Add('x-correlation-id', [guid]::NewGuid().ToString())
$body = if ($Field -eq "message") { @{ message = $Prompt } | ConvertTo-Json -Compress } else { @{ input = $Prompt; stream = $true } | ConvertTo-Json -Compress }
$req.Content = New-Object System.Net.Http.StringContent($body, [Text.Encoding]::UTF8, 'application/json')
$sw = [Diagnostics.Stopwatch]::StartNew()
$resp = $client.SendAsync($req, [System.Net.Http.HttpCompletionOption]::ResponseHeadersRead).Result
Write-Output "STATUS $([int]$resp.StatusCode) after $($sw.ElapsedMilliseconds) ms"
$reader = New-Object IO.StreamReader($resp.Content.ReadAsStreamAsync().Result)
$n = 0
while (-not $reader.EndOfStream -and $n -lt $MaxLines) {
    $line = $reader.ReadLine()
    if ($line -and -not ($SkipDeltas -eq "yes" -and ($line -like 'event:*' -or $line -like '*output_text.delta*'))) {
        if ($line.Length -gt $Width) { $line = $line.Substring(0, $Width) + '...' }
        Write-Output ("{0,6} ms  {1}" -f $sw.ElapsedMilliseconds, $line)
        $n++
    }
}
Write-Output "END after $($sw.ElapsedMilliseconds) ms"
