$ErrorActionPreference = 'Stop'
$Host.UI.RawUI.WindowTitle = 'AI Functional Assistant Backend Logs'
Set-Location -LiteralPath $PSScriptRoot

$pythonPath = Join-Path $PSScriptRoot '.venv-py310\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $pythonPath)) {
    $pythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
}
if (-not (Test-Path -LiteralPath $pythonPath)) {
    throw 'Python virtual environment not found. Create backend\.venv-py310 or backend\.venv first.'
}

Write-Host "Starting Flask from $pythonPath. Request and error logs will appear below."
& $pythonPath run.py
