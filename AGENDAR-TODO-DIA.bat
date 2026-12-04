@echo off
rem Agenda a sincronizacao dos Salvos do X todo dia no horario escolhido.
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo  Abra o app pelo INICIAR.bat pelo menos uma vez antes de agendar.
  pause
  exit /b 1
)
set "HORA=21:00"
set /p "HORA=Que horas sincronizar todo dia? (Enter = 21:00): "
schtasks /Create /F /SC DAILY /ST %HORA% /TN "Salvos do X" /TR "\"%~dp0.venv\Scripts\pythonw.exe\" \"%~dp0salvos.py\" sincronizar"
if errorlevel 1 (
  echo  Nao consegui agendar.
) else (
  echo.
  echo  Pronto! Todo dia as %HORA% uma janela do Chrome abre sozinha, busca os salvos novos e fecha.
  echo  Para cancelar: de dois cliques em CANCELAR-AGENDAMENTO.bat
)
pause
