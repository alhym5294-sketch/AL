@echo off
cd /d "%~dp0backend"
set PYTHON=python
if exist venv\Scripts\python.exe set PYTHON=venv\Scripts\python.exe
echo ========================================
echo Admin user setup
echo ========================================
echo.
echo Deleting old database...
del db.sqlite3 2>nul
echo.
echo Running migrations...
%PYTHON% manage.py migrate
echo.
echo Creating admin user...
%PYTHON% manage.py create_admin
echo.
echo Done!
echo Username: admin
echo Password: admin123
echo.
pause
