# Start MUQ Project
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Write-Host "Starting MUQ Project..." -ForegroundColor Green

# Start Django Backend — use the project venv (system python lacks deps)
$py = if (Test-Path "$root\backend\venv\Scripts\python.exe") { "$root\backend\venv\Scripts\python.exe" } else { "python" }
Write-Host "Starting Django Backend on port 8000..." -ForegroundColor Yellow
$backendJob = Start-Process -FilePath $py -ArgumentList "manage.py","runserver","--noreload" -WorkingDirectory "$root\backend" -NoNewWindow -PassThru

# Start Frontend
$pyAny = if (Get-Command python -ErrorAction SilentlyContinue) { "python" } else { "py" }
Write-Host "Starting Frontend on port 58272..." -ForegroundColor Yellow
$frontendJob = Start-Process -FilePath $pyAny -ArgumentList "serve.py" -WorkingDirectory "$root\frontend" -NoNewWindow -PassThru

Write-Host ""
Write-Host "========================================" -ForegroundColor Cyan
Write-Host "Project Started Successfully!" -ForegroundColor Green
Write-Host "========================================" -ForegroundColor Cyan
Write-Host ""
Write-Host "Django Backend: http://localhost:8000" -ForegroundColor White
Write-Host "Frontend: http://127.0.0.1:58272" -ForegroundColor White
Write-Host ""
Write-Host "Press Ctrl+C to stop all services" -ForegroundColor Yellow
Write-Host ""

# Wait for jobs
Wait-Process -Id $backendJob.Id
Wait-Process -Id $frontendJob.Id
