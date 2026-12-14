@echo off
setlocal EnableExtensions
cd /d "%~dp0"

title MAI Student (mai_hub) - Server and Tunnel Launcher

echo ============================================================================
echo   MAI Student (mai_hub) - Server ^& Tunnel Launcher
echo ============================================================================
echo.

set "PY_EXE=%~dp0.venv\Scripts\python.exe"
if not exist "%PY_EXE%" (
    echo [ERROR] Virtual environment not found: "%PY_EXE%"
    echo Create .venv and install dependencies from requirements.txt first.
    pause
    exit /b 1
)

if not exist "%~dp0.env" (
    if exist "%~dp0.env.example" (
        echo [INFO] .env not found - copying from .env.example...
        copy /Y "%~dp0.env.example" "%~dp0.env" >nul
    )
)

echo Select launch mode:
echo.
echo   [1] Cloudflare Tunnel (trycloudflare.com, HTTP/2 mode)
echo   [2] ngrok Tunnel (uses your configured ngrok.yml)
echo   [3] Local only (http://127.0.0.1, no public tunnel)
echo   [0] Exit
echo.
choice /C 1230 /N /M "Choose [1/2/3/0]: "
if errorlevel 4 exit /b 0
if errorlevel 3 set "TUNNEL_MODE=local" & goto :prepare_django
if errorlevel 2 set "TUNNEL_MODE=ngrok" & goto :prepare_django
set "TUNNEL_MODE=cloudflare"

:prepare_django
rem Trust proxy IP & HTTPS headers only for this launched process (keeps .env untouched).
set "DJANGO_TRUST_PROXY_HEADERS=True"

if /I "%TUNNEL_MODE%"=="ngrok" (
    set "DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost,.trycloudflare.com,.ngrok-free.app,.ngrok-free.dev,.ngrok.io,.ngrok.app"
    set "DJANGO_CSRF_TRUSTED_ORIGINS=https://*.trycloudflare.com,https://*.ngrok-free.app,https://*.ngrok-free.dev,https://*.ngrok.io,https://*.ngrok.app"
)

echo.
echo [1/5] Running Django system check (manage.py check)...
"%PY_EXE%" manage.py check
if errorlevel 1 (
    echo.
    echo [ERROR] Django check failed. Inspect .env and error output above.
    pause
    exit /b 1
)

echo [2/5] Applying database migrations (manage.py migrate)...
"%PY_EXE%" manage.py migrate --noinput
if errorlevel 1 (
    echo.
    echo [ERROR] Database migrations failed.
    pause
    exit /b 1
)

echo [3/5] Loading MAI study groups if DB is empty...
"%PY_EXE%" manage.py load_mai_groups --if-empty
if errorlevel 1 (
    echo [WARN] Could not fetch MAI groups automatically right now.
)

echo [4/5] Finding free local port (8000..8020)...
set "PORT="
if not "%~1"=="" set "PORT=%~1"
if defined PORT goto :port_ready

for /L %%P in (8000,1,8020) do (
    "%PY_EXE%" -c "import socket; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1); s.bind(('127.0.0.1', %%P)); s.close()" >nul 2>&1
    if not errorlevel 1 (
        set "PORT=%%P"
        goto :port_ready
    )
)

echo [ERROR] No free TCP port found in range 8000..8020.
pause
exit /b 1

:port_ready
echo [OK] Selected local address: http://127.0.0.1:%PORT%

if /I "%TUNNEL_MODE%"=="local" goto :start_local_only
if /I "%TUNNEL_MODE%"=="ngrok" goto :prepare_ngrok

:prepare_cloudflare
echo [5/5] Looking for cloudflared.exe...
call :find_cloudflared
if defined CLOUDFLARED_EXE goto :launch_cloudflare

echo.
echo [!] cloudflared.exe not found on this PC.
choice /C YN /N /M "Install Cloudflare.cloudflared via winget now? [Y/N]: "
if errorlevel 2 (
    echo Switching to local-only mode...
    goto :start_local_only
)

where winget >nul 2>&1
if errorlevel 1 (
    echo [ERROR] winget not found. Download manually:
    echo https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/
    pause
    exit /b 1
)

winget install --id Cloudflare.cloudflared -e --accept-package-agreements --accept-source-agreements
call :find_cloudflared
if not defined CLOUDFLARED_EXE (
    echo [ERROR] cloudflared.exe still not found after install. Restart terminal and retry.
    pause
    exit /b 1
)

:launch_cloudflare
echo [OK] Using cloudflared: "%CLOUDFLARED_EXE%"
call :start_django_minimized
if errorlevel 1 exit /b 1

echo.
echo ============================================================================
echo   Local server : http://127.0.0.1:%PORT% (minimized window)
echo   Public HTTPS : Look below for https://....trycloudflare.com
echo   Note         : Using --protocol http2 (bypasses blocked UDP/QUIC 7844).
echo   To stop both : Press Ctrl+C then N (or close both windows).
echo ============================================================================
echo.

"%CLOUDFLARED_EXE%" tunnel --protocol http2 --no-autoupdate --url http://127.0.0.1:%PORT%
goto :cleanup_django

:prepare_ngrok
echo [5/5] Looking for ngrok.exe...
set "NGROK_EXE="
for /f "delims=" %%F in ('where ngrok 2^>nul') do (
    set "NGROK_EXE=%%F"
    goto :ngrok_found
)
if exist "%LOCALAPPDATA%\Microsoft\WindowsApps\ngrok.exe" set "NGROK_EXE=%LOCALAPPDATA%\Microsoft\WindowsApps\ngrok.exe"

:ngrok_found
if not defined NGROK_EXE (
    echo [ERROR] ngrok.exe not found in PATH or WindowsApps.
    pause
    exit /b 1
)

echo [OK] Using ngrok: "%NGROK_EXE%"
call :start_django_minimized
if errorlevel 1 exit /b 1

echo.
echo ============================================================================
echo   Local server : http://127.0.0.1:%PORT% (minimized window)
echo   Public HTTPS : Shown on the "Forwarding" line inside ngrok below.
echo   To stop both : Press Ctrl+C then N (or close both windows).
echo ============================================================================
echo.

"%NGROK_EXE%" http %PORT%
goto :cleanup_django

:start_django_minimized
set "DJANGO_WIN_TITLE=MAI Student Django - %PORT%"
echo [INFO] Starting Django server minimized ("%DJANGO_WIN_TITLE%")...
start /min "%DJANGO_WIN_TITLE%" cmd /c "title %DJANGO_WIN_TITLE% && .venv\Scripts\python.exe manage.py runserver 127.0.0.1:%PORT% --insecure || pause"
call :start_bot_minimized

echo [INFO] Waiting for http://127.0.0.1:%PORT% ...
powershell -NoProfile -Command "$deadline = (Get-Date).AddSeconds(20); while ((Get-Date) -lt $deadline) { try { $c = New-Object System.Net.Sockets.TcpClient('127.0.0.1', %PORT%); $c.Close(); exit 0 } catch { Start-Sleep -Milliseconds 300 } }; exit 1"
if errorlevel 1 (
    echo [ERROR] Django did not open port %PORT% within 20s. Check "%DJANGO_WIN_TITLE%" window.
    call :cleanup_django
    pause
    exit /b 1
)
exit /b 0

:cleanup_django
echo.
echo [INFO] Stopping Django window ("%DJANGO_WIN_TITLE%")...
taskkill /FI "WINDOWTITLE eq %DJANGO_WIN_TITLE%*" /T /F >nul 2>&1
call :cleanup_bot
exit /b 0

:start_bot_minimized
set "BOT_WIN_TITLE="
"%PY_EXE%" -c "import os, sys; from pathlib import Path; from mai_hub.env import load_env; load_env(Path('.env')); sys.exit(0 if os.environ.get('TELEGRAM_BOT_TOKEN', '').strip() else 1)" >nul 2>&1
if errorlevel 1 (
    echo [INFO] TELEGRAM_BOT_TOKEN is not set - Telegram bot skipped.
    exit /b 0
)
set "BOT_WIN_TITLE=MAI Student Telegram Bot - %PORT%"
taskkill /FI "WINDOWTITLE eq %BOT_WIN_TITLE%*" /T /F >nul 2>&1
echo [INFO] Starting Telegram bot minimized ("%BOT_WIN_TITLE%")...
start /min "%BOT_WIN_TITLE%" cmd /c "title %BOT_WIN_TITLE% && .venv\Scripts\python.exe manage.py run_telegram_bot || pause"
exit /b 0

:cleanup_bot
if not defined BOT_WIN_TITLE exit /b 0
echo [INFO] Stopping Telegram bot window ("%BOT_WIN_TITLE%")...
taskkill /FI "WINDOWTITLE eq %BOT_WIN_TITLE%*" /T /F >nul 2>&1
exit /b 0

:start_local_only
echo.
echo [5/5] Starting Django locally at http://127.0.0.1:%PORT%
echo Press Ctrl+C to stop the server.
echo.
call :start_bot_minimized
"%PY_EXE%" manage.py runserver 127.0.0.1:%PORT% --insecure
set "SRV_RC=%errorlevel%"
call :cleanup_bot
exit /b %SRV_RC%

:find_cloudflared
set "CLOUDFLARED_EXE="
if exist "%~dp0cloudflared.exe" (
    set "CLOUDFLARED_EXE=%~dp0cloudflared.exe"
    exit /b 0
)
if exist "%~dp0tools\cloudflared.exe" (
    set "CLOUDFLARED_EXE=%~dp0tools\cloudflared.exe"
    exit /b 0
)
for /f "delims=" %%F in ('where cloudflared 2^>nul') do (
    set "CLOUDFLARED_EXE=%%F"
    exit /b 0
)
if exist "%ProgramFiles%\cloudflared\cloudflared.exe" (
    set "CLOUDFLARED_EXE=%ProgramFiles%\cloudflared\cloudflared.exe"
    exit /b 0
)
if exist "%ProgramFiles(x86)%\cloudflared\cloudflared.exe" (
    set "CLOUDFLARED_EXE=%ProgramFiles(x86)%\cloudflared\cloudflared.exe"
    exit /b 0
)
if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\cloudflared.exe" (
    set "CLOUDFLARED_EXE=%LOCALAPPDATA%\Microsoft\WinGet\Links\cloudflared.exe"
    exit /b 0
)
for /f "delims=" %%F in ('dir /b /s "%LOCALAPPDATA%\Microsoft\WinGet\Packages\cloudflared.exe" 2^>nul') do (
    set "CLOUDFLARED_EXE=%%F"
    exit /b 0
)
exit /b 0
