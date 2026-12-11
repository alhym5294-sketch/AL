@echo off
cd /d "%~dp0frontend"
set PYTHON=python
if exist ..\backend\venv\Scripts\python.exe set PYTHON=..\backend\venv\Scripts\python.exe
rem serve.py adds no-cache headers — plain http.server causes stale-JS issues
%PYTHON% serve.py
pause
