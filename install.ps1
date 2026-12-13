$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (Get-Command python -ErrorAction SilentlyContinue) {
    python install.py @args
} else {
    py -3 install.py @args
}
