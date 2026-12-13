@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONPATH=%~dp0vendor"
set "OPENBLAS_NUM_THREADS=1"
set "OMP_NUM_THREADS=1"
set "MKL_NUM_THREADS=1"
set "VPASS_PY=python"
if exist "C:\ProgramData\Anaconda3\python.exe" set "VPASS_PY=C:\ProgramData\Anaconda3\python.exe"
if exist "%~dp0.venv\Scripts\python.exe" set "VPASS_PY=%~dp0.venv\Scripts\python.exe"
"%VPASS_PY%" -B -m vpass.cli serve --mode demo --port 8773 --open --batch
if errorlevel 1 (
    echo See README.md for setup and port options.
    pause
)
endlocal
