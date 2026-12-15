@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 2
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH="
set "PL1_PY=.venv\Scripts\python.exe"
if exist "%PL1_PY%" goto deps
where py >nul 2>&1
if errorlevel 1 goto systempython
py -3.12 -c "import sys; assert sys.maxsize>2**32" >nul 2>&1
if errorlevel 1 goto try311
py -3.12 -m venv .venv
if errorlevel 1 goto fail
goto deps
:try311
py -3.11 -c "import sys; assert sys.maxsize>2**32" >nul 2>&1
if errorlevel 1 goto systempython
py -3.11 -m venv .venv
if errorlevel 1 goto fail
goto deps
:systempython
python -c "import sys; assert sys.version_info >= (3,11) and sys.maxsize>2**32" >nul 2>&1
if errorlevel 1 (
    echo Please install 64-bit Python 3.12 or start from the offline package.
    goto fail
)
python -m venv .venv
if errorlevel 1 goto fail
:deps
"%PL1_PY%" -c "import numpy, PIL; assert tuple(map(int,numpy.__version__.split('.')[:2])) >= (1,26); assert tuple(map(int,PIL.__version__.split('.')[:2])) >= (10,2)" >nul 2>&1
if not errorlevel 1 goto run
echo Installing NumPy and Pillow in the project virtual environment...
"%PL1_PY%" -m pip install --only-binary=:all: -r requirements.txt
if errorlevel 1 goto fail
:run
"%PL1_PY%" -m pl1 %*
if errorlevel 1 goto fail
popd
exit /b 0
:fail
echo PL1 could not finish. See the message above and read docs\user-guide.md.
popd
pause
exit /b 2
