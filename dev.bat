@echo off
setlocal EnableExtensions

rem ---------------------------------------------------------------------------
rem  Longbox dev launcher.
rem
rem  Opens two windows:
rem    "longbox api"  FastAPI/uvicorn on http://127.0.0.1:8000  (reads .env)
rem    "longbox web"  Vite dev server on http://localhost:5173  (proxies
rem                   /library, /volumes, /discovery, ... to the API)
rem
rem  Usage:  dev.bat            start both, then open the app in a browser
rem          dev.bat nobrowser  start both, do not open a browser
rem
rem  Close either server window to stop that service.
rem ---------------------------------------------------------------------------

cd /d "%~dp0"

set "PY=%~dp0.venv\Scripts\python.exe"
set "WEB=%~dp0frontend"
set "OPEN_BROWSER=1"
if /i "%~1"=="nobrowser" set "OPEN_BROWSER=0"

if not exist "%PY%" (
  echo [longbox] no virtualenv at .venv\Scripts\python.exe
  echo [longbox] create it with:
  echo     C:\Python315\python.exe -m venv .venv
  echo     .venv\Scripts\python.exe -m pip install -e ".[dev]"
  goto :fail
)

if not exist "%WEB%\node_modules" (
  echo [longbox] frontend\node_modules is missing
  echo [longbox] run:  cd frontend ^&^& npm install
  goto :fail
)

if not exist ".env" echo [longbox] warning: .env is missing, DATABASE_URL will not be set

call :is_busy 8000
if errorlevel 1 (
  echo [longbox] port 8000 is already in use - is the API already running?
  goto :fail
)

call :is_busy 5173
if errorlevel 1 (
  echo [longbox] port 5173 is already in use - is Vite already running?
  goto :fail
)

echo [longbox] starting the API on 127.0.0.1:8000
start "longbox api" /D "%~dp0" "%PY%" -m uvicorn longbox.api.app:app --host 127.0.0.1 --port 8000 --reload --reload-dir backend

echo [longbox] starting Vite on http://localhost:5173
start "longbox web" /D "%WEB%" cmd /k npm run dev

if not exist "%SystemRoot%\System32\curl.exe" (
  echo [longbox] no curl.exe, giving the API three seconds to come up
  ping -n 4 127.0.0.1 >nul
  goto :ready
)

echo [longbox] waiting for http://127.0.0.1:8000/health ...
set /a attempts=0
:wait_api
"%SystemRoot%\System32\curl.exe" -s -f -o nul http://127.0.0.1:8000/health
if not errorlevel 1 goto :ready
set /a attempts+=1
if %attempts% GEQ 60 (
  echo [longbox] the API did not answer in 60s - check the "longbox api" window
  goto :ready
)
ping -n 2 127.0.0.1 >nul
goto :wait_api

:ready
echo.
echo [longbox] API  http://127.0.0.1:8000/health
echo [longbox] Web  http://localhost:5173
echo [longbox] close the "longbox api" and "longbox web" windows to stop
if "%OPEN_BROWSER%"=="1" start "" http://localhost:5173
exit /b 0

:fail
echo.
echo [longbox] not starting
exit /b 1

rem ---------------------------------------------------------------------------
rem  :is_busy <port>  errorlevel 1 when something is listening on that port
rem ---------------------------------------------------------------------------
:is_busy
netstat -ano | findstr /r /c:":%~1 .*LISTENING" >nul
if errorlevel 1 (exit /b 0) else (exit /b 1)
