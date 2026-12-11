# Start Django Backend
Write-Host "Starting Django Backend..." -ForegroundColor Green

cd backend

# Use the project venv when present — system python lacks the dependencies
$py = if (Test-Path "venv\Scripts\python.exe") { "venv\Scripts\python.exe" } else { "python" }

# Check if admin exists
Write-Host "Checking admin user..." -ForegroundColor Yellow
& $py check_admin.py

# Start server
Write-Host "Starting Django server on http://localhost:8000" -ForegroundColor Green
Write-Host "Login with: admin / admin123" -ForegroundColor Cyan
& $py manage.py runserver 0.0.0.0:8000 --noreload
