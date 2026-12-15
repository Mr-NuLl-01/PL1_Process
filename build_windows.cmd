@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 2
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH="
if not exist ".venv-build\Scripts\python.exe" (
    py -3.12 -m venv .venv-build
    if errorlevel 1 goto fail
)
set "PL1_BUILD=.venv-build\Scripts\python.exe"
"%PL1_BUILD%" -m pip install -r requirements-dev.txt
if errorlevel 1 goto fail
"%PL1_BUILD%" -m pytest -q
if errorlevel 1 goto fail
"%PL1_BUILD%" scripts\build_windows.py %*
if errorlevel 1 goto fail
popd
pause
exit /b 0
:fail
echo Build did not finish. See the message above and docs\development.md.
popd
pause
exit /b 2
