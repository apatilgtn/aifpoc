# Teardown for the AIFoundry POC (plan Task 12).
# Deletes the whole resource group, then purges soft-deleted Foundry (Cognitive Services)
# accounts and the Key Vault so nothing keeps billing or blocks a future redeploy.
# Keeps: the budget alert and the Entra app registrations / group (free).
# Run only after the owner confirms the demo is done:
#   powershell -File infra\scripts\teardown.ps1 -Confirm
param(
    [switch]$Confirm,
    [string]$ResourceGroup = 'rg-aifoundry-poc',
    [string]$Location = 'australiaeast'
)

$ErrorActionPreference = 'Stop'
if (-not $Confirm) {
    Write-Host "Dry run. Re-run with -Confirm to delete resource group '$ResourceGroup'."
    az resource list -g $ResourceGroup --query "[].{name:name,type:type}" -o table
    exit 0
}

Write-Host "Recording names to purge before deletion..."
$accounts = az cognitiveservices account list -g $ResourceGroup --query "[].name" -o tsv
$vaults = az keyvault list -g $ResourceGroup --query "[].name" -o tsv

Write-Host "Deleting resource group $ResourceGroup (this takes 15-40 minutes)..."
az group delete -n $ResourceGroup --yes
if ($LASTEXITCODE -ne 0) { throw "Resource group delete failed." }

foreach ($a in $accounts) {
    if ($a) {
        Write-Host "Purging Foundry account $a"
        az cognitiveservices account purge -g $ResourceGroup -n $a -l $Location
    }
}
foreach ($v in $vaults) {
    if ($v) {
        Write-Host "Purging Key Vault $v"
        az keyvault purge -n $v -l $Location
    }
}

Write-Host "Remaining soft-deleted Cognitive Services accounts in the subscription:"
az cognitiveservices account list-deleted --query "[].name" -o tsv
Write-Host "Done. Budget 'budget-aifoundry-poc' and the Entra objects were kept."
