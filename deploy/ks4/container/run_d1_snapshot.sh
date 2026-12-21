#!/usr/bin/env bash
# Roda dentro do container mt5-a. Grava o fechamento 16:55 do pregão (WIN, IBOV e WDO) que as Walls do dia
# seguinte usam, cruzando a barra do MT5 com a barra que o motor (server.py) montou ao vivo, e completa os
# últimos pregões que tenham ficado sem preço. Saída em gex/data/d1_close_prices.json (ver gex/engine/d1_price.py).
export WINEPREFIX=/home/mt5/.mt5 WINEDEBUG=-all TZ=BRT3 PYTHONIOENCODING=utf-8
export LC_ALL=C.UTF-8 LANG=C.UTF-8
export MW_MT5_PATH="C:/MT5-a/terminal64.exe" MW_ENGINE_URL="http://127.0.0.1:8080"
cd /home/mt5/.mt5/drive_c/magicwalls || exit 1
mkdir -p gex/data
exec timeout 600 /opt/wine-staging/bin/wine "C:\\Program Files\\Python312\\python.exe" -u -m gex.engine.d1_price snapshot --backfill 5
