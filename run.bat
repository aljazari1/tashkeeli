@echo off
chcp 65001 >nul
setlocal EnableDelayedExpansion

cd /d "%~dp0"

echo ========================================================
echo   BookToText - Turn Every Book Into Editable Text.
echo   100%% Offline Local OCR ^& Digital Book Conversion
echo ========================================================
echo.

REM 1. Detect Python
set "PYTHON_CMD="
where py >nul 2>nul
if %errorlevel%==0 (
    set "PYTHON_CMD=py -3"
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        set "PYTHON_CMD=python"
    )
)

if "%PYTHON_CMD%"=="" (
    echo [ERROR] Python 3.11+ was not found on this machine.
    echo [خطأ] لم يتم العثور على Python 3.11 أو أحدث على جهازك.
    echo Please install Python from https://www.python.org/downloads/ and check "Add Python to PATH".
    pause
    exit /b 1
)

REM 2. Create virtual environment if missing
if not exist ".venv\Scripts\python.exe" (
    echo Creating local Python virtual environment (.venv)...
    %PYTHON_CMD% -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        pause
        exit /b 1
    )
)

set "VENV_PY=%~dp0.venv\Scripts\python.exe"

REM 3. Install dependencies if Streamlit is not yet installed
"%VENV_PY%" -c "import streamlit, pymupdf, pytesseract, ocrmypdf, cv2, docx, pypdf" >nul 2>nul
if errorlevel 1 (
    echo Installing required Python packages from requirements.txt...
    "%VENV_PY%" -m pip install --upgrade pip
    "%VENV_PY%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Failed to install dependencies. Check your internet connection during first-time setup.
        pause
        exit /b 1
    )
)

REM 4. Auto-add standard Windows Tesseract locations to PATH if needed
where tesseract >nul 2>nul
if errorlevel 1 (
    if exist "C:\Program Files\Tesseract-OCR\tesseract.exe" (
        set "PATH=C:\Program Files\Tesseract-OCR;%PATH%"
    ) else if exist "C:\Program Files (x86)\Tesseract-OCR\tesseract.exe" (
        set "PATH=C:\Program Files (x86)\Tesseract-OCR;%PATH%"
    ) else if exist "%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe" (
        set "PATH=%LOCALAPPDATA%\Programs\Tesseract-OCR;%PATH%"
    )
)

where tesseract >nul 2>nul
if errorlevel 1 (
    echo [WARNING] Tesseract OCR was not detected in PATH.
    echo [تنبيه] لم يتم العثور على Tesseract OCR. ستعمل ملفات PDF الرقمية، أما الكتب المصورة فتتطلب تثبيت Tesseract.
    echo See README.md for step-by-step Tesseract installation instructions.
    echo.
)

REM 5. Use bundled local tessdata directory if it contains language models
if exist "%~dp0tessdata\ara.traineddata" (
    set "TESSDATA_PREFIX=%~dp0tessdata"
)

echo Starting BookToText in your web browser...
echo Press Ctrl+C in this window to stop the application.
echo.
"%VENV_PY%" -m streamlit run app.py --server.headless false --browser.gatherUsageStats false

if errorlevel 1 (
    echo.
    echo [ERROR] BookToText exited with an error. Review the messages above.
    pause
)
endlocal
