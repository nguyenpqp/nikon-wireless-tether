@echo off
setlocal
cd /d "%~dp0"

set "CHECK=import sys; v = sys.version_info; sys.exit(1) if v[:2] < (3, 10) or v[0] != 3 else print(v.major, v.minor, sep=chr(46))"

rem The py launcher picks the newest Python 3 installed; python on PATH is the fallback.
set "PY="
py -3 -c "%CHECK%" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  python -c "%CHECK%" >nul 2>&1
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  echo Khong tim thay Python 3.10 tro len.
  echo Cai tu https://www.python.org/downloads/ va nho tich "Add python.exe to PATH", roi bam dup run.bat lai.
  goto :fail
)

rem A .venv whose Python was removed or is too old no longer runs, so it is built again.
".venv\Scripts\python.exe" -c "%CHECK%" >nul 2>&1
if errorlevel 1 (
  echo Dang tao moi truong .venv ...
  %PY% -m venv --clear .venv
  if errorlevel 1 goto :fail
)
for /f %%v in ('".venv\Scripts\python.exe" -c "%CHECK%"') do echo Dung Python %%v trong .venv.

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
