# Install or upgrade ltng on Windows:  powershell -ExecutionPolicy Bypass -File .\install.ps1
$ErrorActionPreference = 'Stop'

$app = Join-Path $env:LOCALAPPDATA 'Programs\Lightning'
$bin = Join-Path $app 'bin'
$env:UV_TOOL_DIR = Join-Path $app 'tools'
$env:UV_TOOL_BIN_DIR = $bin

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw 'Git is required: install it from https://git-scm.com/download/win and run again.'
}
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host 'Installing UV...'
    $env:UV_INSTALL_DIR = $bin
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    $env:Path = "$bin;$env:Path"
}

# from a clone, install that code; otherwise (piped from the web) fetch it
$source = 'git+https://github.com/Capitaine-steeve78/Lightning'
if ($PSScriptRoot -and (Test-Path (Join-Path $PSScriptRoot 'pyproject.toml'))) { $source = $PSScriptRoot }

uv tool install --compile-bytecode --force --reinstall --python '>=3.12' $source
if ($LASTEXITCODE -ne 0) { throw 'uv tool install failed (is ltng still running?)' }
uv tool update-shell

$found = Get-Command ltng -ErrorAction SilentlyContinue
if ($found -and -not $found.Source.StartsWith($bin, [StringComparison]::OrdinalIgnoreCase)) {
    # one installed with pip sits in a Python's Scripts folder, where `uv tool uninstall` does not look
    $remove = 'uv tool uninstall lightning-deploy'
    $dir = Split-Path $found.Source
    if ((Split-Path $dir -Leaf) -eq 'Scripts') {
        $python = Join-Path (Split-Path $dir) 'python.exe'   # a system Python
        if (-not (Test-Path $python)) { $python = Join-Path $dir 'python.exe' }   # a virtual environment
        $remove = "uv pip uninstall --python `"$python`" lightning-deploy"
    }
    Write-Warning "An older ltng at $($found.Source) comes first. Remove it with: $remove"
}
Write-Host "ltng is installed in $app. Open a new terminal to use it."
