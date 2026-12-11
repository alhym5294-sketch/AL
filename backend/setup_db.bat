@echo off
cd /d "%~dp0"
set PYTHON=python
if exist venv\Scripts\python.exe set PYTHON=venv\Scripts\python.exe
echo Initializing MUQ Database...
echo.
if exist venv\Scripts\python.exe (
    %PYTHON% manage.py migrate
    %PYTHON% manage.py create_admin
) else (
    echo Creating virtual environment...
    python -m venv venv
    venv\Scripts\python.exe -m pip install -r requirements.txt
    venv\Scripts\python.exe manage.py migrate
    venv\Scripts\python.exe manage.py create_admin
)
echo.
echo Database setup completed!
echo Username: admin
echo Password: admin123
echo.
pause
