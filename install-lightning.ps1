param(
    [switch]$Uninstall,
    [switch]$Force,
    [string]$Repository = "https://github.com/Capitaine-steeve78/Lightning.git"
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

$localRoot = $null
if (Test-Path (Join-Path (Get-Location) "pyproject.toml")) {
    $localRoot = (Get-Location).Path
} elseif ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot "pyproject.toml"))) {
    $localRoot = $PSScriptRoot
}

if ($localRoot) {
    $arguments = @("tool", "install", "--editable", $localRoot)
} else {
    Write-Host "Installing Lightning from $Repository..."
    $arguments = @("tool", "install", "git+$Repository")
}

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
Write-Host "Open a new PowerShell window if 'ltng' is not recognized yet."
Write-Host "Try: ltng --help"
