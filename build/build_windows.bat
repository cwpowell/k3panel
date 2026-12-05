@echo off
REM Build a self-contained k3panel.exe on Windows.
setlocal
cd /d "%~dp0\.."

if "%PYTHON%"=="" set PYTHON=python
%PYTHON% -m pip install --upgrade -r build\requirements.txt
%PYTHON% -m PyInstaller --noconfirm --clean build\k3panel.spec
if errorlevel 1 (
  echo Build failed.
  exit /b 1
)

echo.
echo Built: dist\k3panel.exe   (single self-contained executable)
endlocal
