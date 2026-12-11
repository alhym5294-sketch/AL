# Start MUQ Frontend
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Write-Host "====================================" -ForegroundColor Cyan
Write-Host "MUQ System - Starting Frontend" -ForegroundColor Cyan
Write-Host "====================================" -ForegroundColor Cyan
Write-Host ""

Set-Location "$root\frontend"

# Start server (no-cache headers for local dev)
Write-Host "Starting frontend server on http://localhost:58272" -ForegroundColor Green
python serve.py
