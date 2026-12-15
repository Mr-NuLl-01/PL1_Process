@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 2
set "PYTHONUTF8=1"
set "PYTHONNOUSERSITE=1"
set "PYTHONPATH="
set "PL1_PY=.venv\Scripts\python.exe"
if not exist "%PL1_PY%" (
    echo Start the source version with start_windows.cmd and then exit it first.
    goto fail
)
echo This installs CuPy and CUDA 12 user-mode components into .venv.
echo It does not install a graphics driver. If you need CUDA 13, see the user guide.
choice /C YN /M "Download and install the optional CUDA 12 backend"
if errorlevel 2 goto done
"%PL1_PY%" -c "import importlib.metadata as m,sys; sys.exit(int(any(x.metadata['Name'].lower().startswith('cupy') and x.metadata['Name'].lower()!='cupy-cuda12x' for x in m.distributions())))"
if errorlevel 1 (
    echo Another CuPy variant is already installed. Do not mix CUDA variants.
    goto fail
)
"%PL1_PY%" -m pip install --only-binary=:all: -r requirements.txt "cupy-cuda12x[ctk]"
if errorlevel 1 goto fail
"%PL1_PY%" -m pl1 doctor
if errorlevel 1 goto fail
"%PL1_PY%" -c "from pl1.fit import cuda_status; import sys; sys.exit(0 if cuda_status()[0] else 2)"
if errorlevel 1 (
    echo GPU check did not pass; use CPU mode or see docs\user-guide.md.
    goto fail
)
echo CUDA self-test passed. Launch start_windows.cmd to analyze your data.
:done
popd
pause
exit /b 0
:fail
popd
pause
exit /b 2
