@echo off
echo ========================================
echo   BOT TRADING - MODE DOCKER + MT5 BRIDGE
echo   (REAL MT5 via Bridge Service)
echo ========================================
echo.

REM Check if MetaTrader 5 is running
echo [1/6] Verification MetaTrader 5...
tasklist /FI "IMAGENAME eq terminal64.exe" 2>NUL | find /I /N "terminal64.exe">NUL
if "%ERRORLEVEL%"=="0" (
    echo     [OK] MetaTrader 5 detecte
) else (
    echo     [ATTENTION] MetaTrader 5 n'est pas en cours d'execution
    echo     Veuillez ouvrir MT5 et vous connecter a votre compte FTMO
    echo.
    pause
    exit /b
)

echo.
echo [2/6] Demarrage du MT5 Bridge Service (local)...
start "MT5 Bridge Service" cmd /k "title MT5 Bridge Service && python mt5_bridge_service.py"
timeout /t 3 /nobreak >nul

echo.
echo [3/6] Verification du Bridge Service...
curl -s http://localhost:5000/health >nul 2>&1
if errorlevel 1 (
    echo     [ERREUR] Bridge service ne repond pas
    echo     Verifiez que mt5_bridge_service.py est bien demarre
    pause
    exit /b
) else (
    echo     [OK] Bridge service operationnel sur port 5000
)

echo.
echo [4/6] Demarrage de Docker Compose...
docker-compose up -d

echo.
echo [5/6] Attente du demarrage complet (10 secondes)...
timeout /t 10 /nobreak >nul

echo.
echo [6/6] Ouverture du navigateur...
start http://localhost:3000

echo.
echo ========================================
echo   BOT DEMARRE AVEC MT5 BRIDGE
echo ========================================
echo.
echo   Frontend:      http://localhost:3000
echo   Backend:       http://localhost:8000
echo   MT5 Bridge:    http://localhost:5000
echo.
echo   MODE: REAL MT5 via Bridge Service
echo.
echo   Le backend Docker communique avec MT5
echo   via le Bridge Service local
echo.
echo   Pour arreter:
echo   1. docker-compose down
echo   2. Fermez la fenetre "MT5 Bridge Service"
echo.
echo ========================================
pause







