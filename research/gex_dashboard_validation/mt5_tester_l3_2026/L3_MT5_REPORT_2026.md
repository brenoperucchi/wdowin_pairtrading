# Backtest Real no MetaTrader 5 Strategy Tester — `L3_WIN` (2026)

EA: `MagicWalls_L3_AdaptiveLimit_WIN.mq5` (`Magic=88017`, `WIN$N`, `M1`, `Model=1: 1 Minute OHLC`, `InpBaseLots=1.0`, `2026.01.02..2026.12.04`)

| Fonte / Métrica | Trades | WR % | PF | PnL Líquido (R$) | DD Trade (R$) | DD Diário (R$) | Loss Streak | Sharpe | Meses Pos |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| **MT5 Tester (Bruto c/ Spread)** | 108 | 63.9% | 1.72 | +2155.0 | 441.0 | 351.0 | 4 | 2.83 | 8/12 |
| **MT5 Tester (-Custo B3 R$2/1c)** | 108 | 63.9% | 1.63 | +1939.0 | 472.0 | 384.0 | 4 | 2.56 | 8/12 |
| **MT5 Tester IS (Jan–Jun, c/ B3)** | 61 | 62.3% | 1.48 | +878.0 | 472.0 | 384.0 | 4 | 2.04 | 4/6 |
| **MT5 Tester OOS (Jul–Dez, c/ B3)** | 47 | 66.0% | 1.87 | +1061.0 | 218.0 | 218.0 | 2 | 3.27 | 4/6 |
| **Python BT `L3` (1c uniforme)** | 107 | 69.2% | 2.03 | +2711.6 | 277.0 | 277.0 | 3 | 3.58 | 9/12 |
