@echo off
echo ====================================
echo MUQ System - Local Development
echo ====================================
echo.

cd /d "%~dp0backend"
if not exist venv (
    echo Creating virtual environment...
    python -m venv venv
)
call venv\Scripts\activate
pip install -r requirements.txt -q
python manage.py migrate
python manage.py create_admin
python manage.py runserver 8000 --noreload
