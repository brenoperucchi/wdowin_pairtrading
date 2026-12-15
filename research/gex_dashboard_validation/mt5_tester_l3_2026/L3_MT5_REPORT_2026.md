# Backtest Real no MetaTrader 5 Strategy Tester — `L3_WIN` (2026)

EA: `MagicWalls_L3_AdaptiveLimit_WIN.mq5` (`Magic=88017`, `WIN$N`, `M1`, `Model=1: 1 Minute OHLC`, `InpBaseLots=1.0`, `2026.01.02..2026.12.04`)

| Fonte / Métrica | Trades | WR % | PF | PnL Líquido (R$) | DD Trade (R$) | DD Diário (R$) | Loss Streak | Sharpe | Meses Pos |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |
| **MT5 Tester (Bruto c/ Spread)** | 109 | 65.1% | 1.84 | +2435.0 | 441.0 | 351.0 | 4 | 3.19 | 8/12 |
| **MT5 Tester (-Custo B3 R$2/1c)** | 109 | 65.1% | 1.75 | +2217.0 | 467.0 | 379.0 | 4 | 2.92 | 8/12 |
| **MT5 Tester IS (Jan–Jun, c/ B3)** | 62 | 64.5% | 1.66 | +1156.0 | 467.0 | 379.0 | 4 | 2.67 | 4/6 |
| **MT5 Tester OOS (Jul–Dez, c/ B3)** | 47 | 66.0% | 1.87 | +1061.0 | 218.0 | 218.0 | 2 | 3.27 | 4/6 |
| **Python BT `L3` (1c uniforme)** | 107 | 69.2% | 2.03 | +2711.6 | 277.0 | 277.0 | 3 | 3.58 | 9/12 |
