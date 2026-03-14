@echo off
echo ========================================
echo   SYSTEM VERIFICATION SCRIPT
echo   Checking if everything is ready...
echo ========================================
echo.

set ERRORS=0

REM Check 1: secrets.env exists
echo [1/7] Checking secrets.env...
if exist "secrets.env" (
    echo     [OK] secrets.env found
) else (
    echo     [ERROR] secrets.env NOT FOUND
    echo     Create this file with your MT5 credentials
    set /a ERRORS+=1
)

echo.
REM Check 2: mt5_bridge_service.py exists
echo [2/7] Checking mt5_bridge_service.py...
if exist "mt5_bridge_service.py" (
    echo     [OK] mt5_bridge_service.py found
) else (
    echo     [ERROR] mt5_bridge_service.py NOT FOUND
    set /a ERRORS+=1
)

echo.
REM Check 3: Docker Desktop
echo [3/7] Checking Docker Desktop...
docker version >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo     [OK] Docker is running
) else (
    echo     [ERROR] Docker is not running or not installed
    echo     Please start Docker Desktop
    set /a ERRORS+=1
)

echo.
REM Check 4: MetaTrader 5
echo [4/7] Checking MetaTrader 5...
tasklist /FI "IMAGENAME eq terminal64.exe" 2>NUL | find /I /N "terminal64.exe">NUL
if %ERRORLEVEL% EQU 0 (
    echo     [OK] MetaTrader 5 is running
) else (
    echo     [WARNING] MetaTrader 5 is not running
    echo     Start MT5 before using STANDARD-LAUNCH.bat
)

echo.
REM Check 5: Python
echo [5/7] Checking Python...
python --version >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    python --version
    echo     [OK] Python is installed
) else (
    echo     [ERROR] Python not found
    echo     Install Python 3.10+
    set /a ERRORS+=1
)

echo.
REM Check 6: Backend directory
echo [6/7] Checking backend directory...
if exist "backend\server.py" (
    echo     [OK] Backend files found
) else (
    echo     [ERROR] Backend directory incomplete
    set /a ERRORS+=1
)

echo.
REM Check 7: Frontend directory
echo [7/7] Checking frontend directory...
if exist "frontend\package.json" (
    echo     [OK] Frontend files found
) else (
    echo     [ERROR] Frontend directory incomplete
    set /a ERRORS+=1
)

echo.
echo ========================================
echo   VERIFICATION COMPLETE
echo ========================================
echo.

if %ERRORS% EQU 0 (
    echo [SUCCESS] All checks passed!
    echo.
    echo You are ready to run:
    echo   STANDARD-LAUNCH.bat
    echo.
    echo Make sure:
    echo   1. MetaTrader 5 is logged in to FTMO Demo
    echo   2. Docker Desktop is running
    echo   3. secrets.env has your correct credentials
) else (
    echo [FAILED] %ERRORS% error(s) found
    echo.
    echo Please fix the errors above before running
    echo STANDARD-LAUNCH.bat
)

echo.
echo ========================================
pause
