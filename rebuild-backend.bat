@echo off
echo ========================================
echo   Rebuilding Backend with Playwright
echo ========================================
echo.

echo [1/3] Stopping containers...
docker-compose down

echo.
echo [2/3] Rebuilding backend image...
docker-compose build backend

echo.
echo [3/3] Starting containers...
docker-compose up -d

echo.
echo ========================================
echo   ✅ Backend rebuilt successfully!
echo ========================================
echo.
echo 💡 Checking logs for Playwright installation...
timeout /t 3 >nul
docker-compose logs backend | findstr "playwright"

echo.
echo ✅ Done! Test Telegram sending now.
pause
