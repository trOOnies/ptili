@echo off
rem Update ptili to its latest version: double-click this file while ptili is closed.
rem Your data, in the data folder, is never touched.
setlocal
title Update ptili
rem It runs from a copy of itself: the update may replace this file, which confuses cmd.
if "%~1"=="from-copy" goto start
copy /y "%~f0" "%TEMP%\update-ptili.bat" >nul
if errorlevel 1 goto no_copy
"%TEMP%\update-ptili.bat" from-copy "%~dp0."

:start
cd /d "%~2" 2>nul
if errorlevel 1 goto bad_folder

tasklist /fi "imagename eq ptili.exe" 2>nul | find /i "ptili.exe" >nul
if not errorlevel 1 goto running
where git >nul 2>nul
if errorlevel 1 goto no_git

echo Getting the latest version of ptili...
echo.
git pull --ff-only
if errorlevel 1 goto pull_failed
echo.
if not exist ".venv\Scripts\python.exe" goto not_installed
echo Installing what it needs...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -e .
if errorlevel 1 goto install_failed
echo.
echo Loading what's new in the courses...
".venv\Scripts\ptili.exe" seed
if errorlevel 1 goto seed_failed
echo.
echo ptili is up to date. Double-click "Start ptili.bat" to use it.
echo.
pause
exit /b

:no_copy
echo ptili could not be updated: a temporary file could not be written in
echo %TEMP%
echo.
pause
exit /b 1

:bad_folder
echo ptili can't be updated from this folder:
echo.
echo     %~2
echo.
echo This file is for a copy of ptili in a normal Windows folder. To update one inside WSL,
echo run "git pull" and "make install" there.
echo.
pause
exit /b 1

:running
echo ptili is running: close it first with Exit, at the top right, then
echo double-click "Update ptili.bat" again.
echo.
pause
exit /b 1

:no_git
echo Updating ptili needs Git, which isn't installed. To install it, open PowerShell and run:
echo.
echo     winget install Git.Git
echo.
echo Then double-click "Update ptili.bat" again.
echo.
pause
exit /b 1

:pull_failed
echo.
echo ptili could not be updated: see the messages above. Check that you are connected to
echo the internet. If it says that local changes would be overwritten, a file of ptili
echo itself was changed (your data, in the data folder, never is).
echo.
pause
exit /b 1

:not_installed
echo ptili is up to date. Double-click "Start ptili.bat" to install it and use it.
echo.
pause
exit /b

:seed_failed
echo.
echo The courses could not be loaded: see the messages above, and try again.
echo.
pause
exit /b 1

:install_failed
echo.
echo What ptili needs could not be installed: see the messages above, and try again.
echo.
pause
exit /b 1
