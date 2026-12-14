@echo off
REM ============================================================
REM  JobHub - ARRETER.bat
REM  Stoppe proprement le serveur JobHub via son fichier PID.
REM ============================================================
chcp 65001 >nul
cd /d "%~dp0"
setlocal enabledelayedexpansion

if not exist jobhub.pid (
    echo Aucun serveur JobHub en cours d'execution ^(jobhub.pid introuvable^).
    echo Si le serveur tourne quand meme, fermez la fenetre "JobHub Serveur".
    pause
    exit /b 0
)

set /p PID_SERVEUR=<jobhub.pid
echo Arret du serveur JobHub ^(PID !PID_SERVEUR!^)...
taskkill /PID !PID_SERVEUR! /T /F >nul 2>&1

if exist jobhub.pid del jobhub.pid
echo Serveur arrete.
timeout /t 2 >nul