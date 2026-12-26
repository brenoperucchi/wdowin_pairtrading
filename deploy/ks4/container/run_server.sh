#!/usr/bin/env bash
# Roda dentro do container mt5-a. Sobe o server.py (FastAPI) com o MT5 da XP.
export WINEPREFIX=/home/mt5/.mt5 WINEDEBUG=-all TZ=BRT3 PYTHONIOENCODING=utf-8
export MW_MT5_PATH="C:/MT5-a/terminal64.exe"
# Diário do radar de opções: entradas AUTO_RADAR ligadas (core/b3_options_journal.py; o padrão do código é desligado)
export AUTO_RADAR_ENABLED=true
# Atualização do painel no pregão, em segundos (o padrão do código é 1; no Wine mantemos 3)
export MW_COMPASS_REFRESH_SEC=3
cd /home/mt5/.mt5/drive_c/magicwalls || exit 1
exec /opt/wine-staging/bin/wine "C:\\Program Files\\Python312\\python.exe" server.py >> server.log 2>&1
