#!/usr/bin/env bash
# Roda dentro do container mt5-a. Radar de opções à parte do server.py (scripts/options_radar_worker.py):
# calcula screener, análises e diário a cada 3 min no pregão e grava em data/options_radar/, de onde o publicador
# envia para o site. Fica fora do server.py porque o screener lá travava o gráfico ao vivo (medido em 18/12/2026).
export WINEPREFIX=/home/mt5/.mt5 WINEDEBUG=-all TZ=BRT3 PYTHONIOENCODING=utf-8
export MW_MT5_PATH="C:/MT5-a/terminal64.exe"
# Diário do radar de opções: entradas AUTO_RADAR ligadas (core/b3_options_journal.py; o padrão do código é desligado)
export AUTO_RADAR_ENABLED=true
cd /home/mt5/.mt5/drive_c/magicwalls || exit 1
exec /opt/wine-staging/bin/wine "C:\\Program Files\\Python312\\python.exe" scripts/options_radar_worker.py >> options_radar.log 2>&1
