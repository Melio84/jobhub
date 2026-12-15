@echo off
REM ============================================================
REM  JobHub - ARRETER.bat
REM  Stoppe le serveur JobHub de maniere fiable :
REM    1) via jobhub.pid si le PID y est valide ;
REM    2) sinon (fichier absent/obsolete/PID recycle) : filet de
REM       securite qui tue tout processus qui ECOUTE sur le port.
REM  La reussite est VERIFIEE reellement (le port doit etre libere)
REM  avant d'afficher "Serveur arrete".
REM ============================================================
chcp 65001 >nul
cd /d "%~dp0"
setlocal enabledelayedexpansion

set "PORT=8000"
set "ARRETE=0"

REM --- 1) Tentative via le fichier PID -------------------------
if exist jobhub.pid (
    set "PID_SERVEUR="
    set /p PID_SERVEUR=<jobhub.pid
    echo jobhub.pid contient : [!PID_SERVEUR!]
    echo !PID_SERVEUR!| findstr /r "^[0-9][0-9]*$" >nul
    if not errorlevel 1 (
        tasklist /fi "PID eq !PID_SERVEUR!" 2>nul | findstr /i "python" >nul
        if not errorlevel 1 (
            echo Arret du serveur JobHub ^(PID !PID_SERVEUR!^)...
            taskkill /PID !PID_SERVEUR! /T /F >nul 2>&1
        ) else (
            echo Le PID !PID_SERVEUR! n'est pas un processus python : fichier obsolete.
        )
    ) else (
        echo jobhub.pid ne contient pas de PID valide.
    )
    del jobhub.pid 2>nul
) else (
    echo jobhub.pid introuvable : passage par la verification du port.
)

REM --- 2) Filet de securite : tuer tout processus sur le port --
call :arreter_port %PORT%

if "!ARRETE!"=="1" (
    echo.
    echo ============================================
    echo  Serveur arrete : le port %PORT% est libere.
    echo ============================================
) else (
    echo.
    echo ============================================
    echo  ECHEC : le port %PORT% repond TOUJOURS.
    echo  Ouvrez le Gestionnaire des taches et fermez
    echo  python.exe, ou la fenetre "JobHub Serveur".
    echo ============================================
)
timeout /t 4 >nul 2>&1
exit /b 0

REM ---------------------------------------------------------------
REM :arreter_port <port>
REM Tue tous les processus TCP qui ecoutent sur le port passe en
REM argument, puis VERIFIE que le port est reellement libere.
REM Resultat dans ARRETE : 1 = libere, 0 = encore occupe.
REM ---------------------------------------------------------------
:arreter_port
set "ARRETE=0"
set "TROUVE=0"
for /f "tokens=5" %%P in ('netstat -ano ^| findstr /r /c:":%1 .*LISTENING"') do (
    set "TROUVE=1"
    echo Arret du processus %%P ^(ecoute sur le port %1^)...
    taskkill /PID %%P /T /F >nul 2>&1
)
if "%TROUVE%"=="0" (
    set "ARRETE=1"
    exit /b 0
)
REM Verification finale : le port est-il vraiment libere ?
timeout /t 1 /nobreak >nul 2>&1
netstat -ano | findstr /r /c:":%1 .*LISTENING" >nul
if errorlevel 1 (set "ARRETE=1") else (set "ARRETE=0")
exit /b 0