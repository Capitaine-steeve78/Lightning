param(
    [switch]$Uninstall,
    [switch]$Force
)

$ErrorActionPreference = "Stop"

function Assert-Uv {
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw "UV is not installed or is not available in PATH. Install UV first: https://docs.astral.sh/uv/getting-started/installation/"
    }
}

Assert-Uv

if ($Uninstall) {
    & uv tool uninstall lightning-deploy
    if ($LASTEXITCODE -ne 0) {
        throw "Unable to uninstall lightning-deploy."
    }
    Write-Host "Lightning was uninstalled."
    exit 0
}

$arguments = @("tool", "install", "--editable", ".")
if ($Force) {
    $arguments += "--force"
}

& uv @arguments
if ($LASTEXITCODE -ne 0) {
    throw "Unable to install lightning-deploy."
}

& uv tool update-shell
if ($LASTEXITCODE -ne 0) {
    throw "Unable to configure the UV tools directory in PATH."
}

Write-Host ""
Write-Host "Lightning is installed globally."
Write-Host "Open a new PowerShell window if 'light' is not recognized yet."
Write-Host "Try: light --help"
