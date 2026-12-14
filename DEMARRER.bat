@echo off
REM ============================================================
REM  JobHub - DEMARRER.bat
REM  Installe les dependances si besoin, lance le serveur local
REM  et ouvre le tableau de bord dans le navigateur.
REM ============================================================
chcp 65001 >nul
cd /d "%~dp0"
title JobHub - Lanceur

echo ============================================
echo   JobHub - Agregateur d'offres d'emploi
echo ============================================
echo.

echo [1/3] Verification des dependances Python...
python -m pip install --quiet --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
    echo.
    echo ERREUR : installation des dependances impossible.
    echo Verifiez que Python 3 est installe et accessible ^(python --version^).
    pause
    exit /b 1
)

echo [2/3] Demarrage du serveur sur http://localhost:8000 ...
REM Le serveur tourne dans sa propre fenetre minimise (fermer cette
REM fenetre arrete JobHub, ou utilisez plutot ARRETER.bat).
start "JobHub Serveur" /min cmd /c "python -m app.main"

echo [3/3] Ouverture du tableau de bord...
REM Attend que le serveur reponde avant d'ouvrir le navigateur.
timeout /t 3 /nobreak >nul
start "" http://localhost:8000

echo.
echo JobHub est lance ! Cette fenetre peut etre fermee.
echo Pour arreter : double-cliquez sur ARRETER.bat
timeout /t 4 >nul