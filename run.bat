@echo off
setlocal
cd /d "%~dp0"

set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  python -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>&1
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  echo Khong tim thay Python 3.10 tro len.
  echo Cai tu https://www.python.org/downloads/ va nho tich "Add python.exe to PATH", roi bam dup run.bat lai.
  goto :fail
)

if not exist ".venv\Scripts\python.exe" (
  echo Dang tao moi truong .venv ...
  %PY% -m venv .venv
  if errorlevel 1 goto :fail
)

fc /b requirements.txt ".venv\requirements.installed" >nul 2>&1
if errorlevel 1 (
  echo Dang cai thu vien, can internet ...
  if not exist ".venv\requirements.installed" (
    ".venv\Scripts\python.exe" -m pip install --quiet --upgrade pip
    if errorlevel 1 goto :fail
  )
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto :fail
  copy /y requirements.txt ".venv\requirements.installed" >nul
)

".venv\Scripts\python.exe" tether.py --open %*
if errorlevel 1 goto :fail
exit /b 0

:fail
echo.
pause
exit /b 1
