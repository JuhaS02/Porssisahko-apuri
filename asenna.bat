@echo off
rem Porssisahko-apuri: installs packages, creates the desktop icon and start-at-login.
cd /d "%~dp0"
echo Asennetaan Porssisahko-apuri...
echo.
where py >nul 2>nul
if %errorlevel%==0 (set "PY=py") else (set "PY=python")
%PY% -m pip install -r requirements.txt
if errorlevel 1 goto fail
%PY% main.py --install
if errorlevel 1 goto fail
echo.
echo Valmis! Kaynnista sovellus tyopoydan kuvakkeesta "Porssisahko-apuri".
echo Sovellus kaynnistyy jatkossa automaattisesti, kun kirjaudut Windowsiin.
pause
exit /b 0
:fail
echo.
echo Asennus epaonnistui. Varmista, etta Python on asennettu osoitteesta python.org.
pause
exit /b 1
