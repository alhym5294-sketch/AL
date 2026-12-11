@echo off
echo Installing AI/ML packages for MUQ...
echo.
cd /d "%~dp0"
set PYTHON=python
if exist venv\Scripts\python.exe set PYTHON=venv\Scripts\python.exe

%PYTHON% -m pip install -r requirements.txt
echo.
echo ============================================
echo All packages installed successfully!
echo ============================================
echo.
echo Note: TensorFlow is only needed for training
^custom models ^(train_monitoring_model.py^) and is
echo NOT required for normal system operation.
echo.
pause
