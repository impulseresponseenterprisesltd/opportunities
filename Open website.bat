@echo off
rem Shows the website on this computer. Close this window to stop it.
cd /d "%~dp0"
start "" /b cmd /c "timeout /t 2 /nobreak >nul & start http://localhost:8000/site/"
echo Keep this window open while you look at the website.
python -m http.server 8000 --bind 127.0.0.1
echo.
echo The website could not start, or it was stopped.
pause
