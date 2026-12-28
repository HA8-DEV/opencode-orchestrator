$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Test-UsablePython($Exe) {
    try {
        $null = & $Exe --version 2>$null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

if ((Get-Command python -ErrorAction SilentlyContinue) -and (Test-UsablePython python)) {
    python uninstall.py @args
} elseif ((Get-Command py -ErrorAction SilentlyContinue) -and (Test-UsablePython py)) {
    py -3 uninstall.py @args
} else {
    throw "No working Python found. Install Python 3.9+ from https://www.python.org/downloads/ (the Microsoft Store stub does not count), then re-run this script."
}
