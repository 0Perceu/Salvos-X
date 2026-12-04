@echo off
rem Salvos do X - de dois cliques neste arquivo para abrir o app.
chcp 65001 >nul
title Salvos do X
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" if exist ".venv\pronto.txt" goto abrir

echo.
echo  Primeira vez: preparando o app (1 a 3 minutos). So acontece uma vez.
echo.
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  python --version >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo  Nao encontrei o Python neste computador.
  where winget >nul 2>nul
  if errorlevel 1 (
    echo  Instale o Python em https://www.python.org/downloads/ ^(marque "Add python.exe to PATH"^)
    echo  e depois de dois cliques neste arquivo de novo.
    start "" https://www.python.org/downloads/
    pause
    exit /b 1
  )
  echo  Vou instalar o Python pelo winget. Aceite se o Windows perguntar.
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  echo.
  echo  Python instalado. Feche esta janela e de dois cliques em INICIAR.bat de novo.
  pause
  exit /b 0
)

%PY% -m venv .venv
if errorlevel 1 (
  echo  Nao consegui criar o ambiente do Python.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
if errorlevel 1 (
  echo  Falhou ao instalar as pecas do app. Confira a internet e tente de novo.
  pause
  exit /b 1
)
echo ok> ".venv\pronto.txt"

:abrir
".venv\Scripts\python.exe" salvos.py servir
if errorlevel 1 pause
