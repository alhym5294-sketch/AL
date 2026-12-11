@echo off
cd /d "%~dp0backend"
set PYTHON=python
if exist venv\Scripts\python.exe set PYTHON=venv\Scripts\python.exe
%PYTHON% manage.py runserver --noreload
pause
