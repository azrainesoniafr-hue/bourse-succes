@echo off
echo ========================================
echo   Performance Optimization Test Script
echo ========================================
echo.

cd frontend

echo [1/4] Building production version...
echo This may take a few minutes...
call npm run build

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo ❌ Build failed! Please check the errors above.
    pause
    exit /b 1
)

echo.
echo ✅ Build successful!
echo.
echo [2/4] Build statistics:
dir build\static\js /s
echo.

echo [3/4] To serve the build locally, run:
echo.
echo    npx serve -s build -l 3000
echo.
echo [4/4] Then test performance with Chrome DevTools Lighthouse
echo    - Open http://localhost:3000 in incognito mode
echo    - Press F12 to open DevTools
echo    - Go to Lighthouse tab
echo    - Click "Analyze page load"
echo.

echo ========================================
echo Test the optimizations? (Y/N)
set /p answer="Serve the build now? (Y/N): "

if /i "%answer%"=="Y" (
    echo.
    echo Starting local server on http://localhost:3000
    echo Press Ctrl+C to stop the server
    npx serve -s build -l 3000
) else (
    echo.
    echo You can manually serve later with: npx serve -s build -l 3000
)

pause
