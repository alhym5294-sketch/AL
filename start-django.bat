@echo off
cd /d "%~dp0backend"
set PYTHON=python
if exist venv\Scripts\python.exe set PYTHON=venv\Scripts\python.exe
echo Starting Django Backend...
%PYTHON% manage.py runserver 0.0.0.0:8000 --noreload
pause
