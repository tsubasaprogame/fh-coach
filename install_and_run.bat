@echo off
rem FH Coach — установка и запуск одной командой (Windows)
cd /d "%~dp0"

echo [1/3] Проверяю Python...
python --version >nul 2>&1
if errorlevel 1 (
    echo Python не найден. Установи Python 3.10+ с https://python.org
    echo и поставь галочку "Add Python to PATH".
    pause
    exit /b 1
)

echo [2/3] Ставлю зависимости...
python -m pip install -q -r requirements.txt
if errorlevel 1 (
    echo Не удалось поставить зависимости — проверь интернет.
    pause
    exit /b 1
)

echo [3/3] Добавляю автозапуск и стартую...
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
> "%STARTUP%\FH-Coach.bat" echo @echo off
>> "%STARTUP%\FH-Coach.bat" echo cd /d "%~dp0"
>> "%STARTUP%\FH-Coach.bat" echo start /min "" python autopilot.py --port 20440
>> "%STARTUP%\FH-Coach.bat" echo start /min "" python overlay.py --port 20440

tasklist | find /i "python.exe" | find /c "python.exe" >nul
start /min "" python autopilot.py --port 20440
start /min "" python overlay.py --port 20440

echo.
echo Готово! Теперь:
echo   1. В игре включи Data Out: Настройки -^> HUD -^> Data Out IP: 127.0.0.1, порт 20440
echo   2. Автопилот и оверлей уже работают и будут стартовать с Windows.
echo   3. Отчёты появятся в папке reports\ после заездов.
pause
