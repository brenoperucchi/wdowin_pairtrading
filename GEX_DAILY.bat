@echo off
rem Motor de GEX principal deste computador (o ks4 declara o dele em run_gex.sh)
if not defined MW_GEX_ENGINE set MW_GEX_ENGINE=v2
echo ==================================================
echo   GEX MAGIC WALLS WALLS - ATUALIZACAO DIARIA (17:00)
echo ==================================================
echo.
echo O download do arquivo "Posições em aberto.csv" da B3 agora é 
echo 100% AUTOMATIZADO via Playwright no navegador headless!
echo.
timeout /t 3


echo Iniciando pipeline GEX (Buscando M5 close das 16:55)...
.\.venv\Scripts\python.exe -m gex.engine.main

if %errorlevel% neq 0 (
    echo.
    echo Ocorreu um ERRO na execucao do script Python.
    echo Cancelando o commit no Git.
    pause
    exit /b %errorlevel%
)

echo.
echo Salvando historico no Git...
git add -f "gex/data/b3_gex_history_2026.csv" "gex/docs/magicwalls_neologica" "gex/docs/DAILY_REPORT.txt" "gex/docs/magicwalls_tradingview.pine"
git commit -m "chore(gex): atualizacao diaria do magicwalls walls e relatorio de tendencia"

echo.
echo ==================================================
echo Atualizacao e commit concluidos. Pode fechar esta janela.
echo ==================================================
pause
