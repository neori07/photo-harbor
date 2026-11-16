@echo off
setlocal
chcp 65001 >nul 2>nul
set "PYTHONUTF8=1"
cd /d "%~dp0"
title Guangyu Photo Harbor

set "DSH_PY=%USERPROFILE%\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"

if not exist "%DSH_PY%" goto :check_py
"%DSH_PY%" -c "import PIL, numpy" >nul 2>nul
if errorlevel 1 goto :check_py
"%DSH_PY%" app.py %*
goto :end

:check_py
where py >nul 2>nul
if errorlevel 1 goto :check_python
py -3 -c "import PIL, numpy" >nul 2>nul
if errorlevel 1 goto :check_python
py -3 app.py %*
goto :end

:check_python
where python >nul 2>nul
if errorlevel 1 goto :no_python
python -c "import PIL, numpy" >nul 2>nul
if errorlevel 1 goto :no_pillow
python app.py %*
goto :end

:no_python
echo.
echo  [Guangyu] Python 3 was not found.
echo.
echo  Install Python 3.10+ and enable "Add python.exe to PATH".
echo  Then run:  pip install -r requirements.txt
echo.
pause
exit /b 1

:no_pillow
echo.
echo  [Guangyu] Python was found, but Pillow / NumPy is missing.
echo.
echo  Run:  py -3 -m pip install -r requirements.txt
echo  Or:   python -m pip install -r requirements.txt
echo.
pause
exit /b 1

:end
if errorlevel 1 pause
endlocal
