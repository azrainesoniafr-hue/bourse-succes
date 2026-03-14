@echo off
echo ========================================
echo   ARRET DU BOT TRADING
echo ========================================
echo.

echo [1/2] Arret de Docker Compose...
docker-compose down

echo.
echo [2/2] Arret du MT5 Bridge Service...
taskkill /FI "WINDOWTITLE eq MT5 Bridge Service*" /F >nul 2>&1

echo.
echo ========================================
echo   TOUS LES SERVICES SONT ARRETES
echo ========================================
echo.
pause







