@echo off
echo Starting MUQ Project Servers...
echo.

echo Starting Django Backend...
start "Django Backend" /D "%~dp0backend" "%~dp0backend\venv\Scripts\python.exe" manage.py runserver 8000 --noreload

echo Starting Frontend...
start "Frontend" /D "%~dp0frontend" python "%~dp0frontend\serve.py"

echo.
echo Servers started!
echo Django: http://localhost:8000
echo Frontend: http://127.0.0.1:58272
echo.
pause
