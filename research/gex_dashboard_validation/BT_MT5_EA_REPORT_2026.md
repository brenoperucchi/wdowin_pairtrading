# Fase 2 — Backtest EA Nativo MT5 (Rejeição M5 em Zonas Adaptativas + `|GEX|`)

Gerado em: `2026-12-13T10:57:19` | Entrada na **abertura do M1 seguinte** ao fechamento M5 | Custos: WIN `10 pts (R$ 2/1c)` · WDO `0.5 pt (R$ 5/1c)`.

## WIN

### WIN · Ano 2026 Completo

| Estratégia | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **S1_M5_REJ_BASE** | 230 | 198 | 51.5% | 1.0 | -0.12 | -23.0 | 1049.0 | -0.02 | -0.02 |
| **S2_M5_REJ_VOL_GUARD** | 230 | 181 | 50.3% | 0.98 | -0.73 | -132.0 | 1278.0 | -0.14 | -0.1 |
| **S3_M5_REJ_RR_BE** | 230 | 181 | 28.2% | 0.96 | -1.18 | -213.4 | 1270.9 | -0.22 | -0.17 |
| **S4_M5_REJ_W23_ONLY** | 230 | 119 | 28.6% | 1.05 | +1.50 | +178.1 | 773.3 | 0.23 | 0.23 |
| **S5_M5_REJ_TOP_GEX_ONLY** | 230 | 178 | 29.2% | 1.02 | +0.47 | +84.1 | 1048.3 | 0.09 | 0.08 |

### WIN · In-Sample (Jan–Jun)

| Estratégia | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **S1_M5_REJ_BASE** | 122 | 109 | 49.5% | 0.95 | -1.73 | -189.0 | 834.0 | -0.31 | -0.23 |
| **S2_M5_REJ_VOL_GUARD** | 122 | 100 | 51.0% | 1.0 | +0.03 | +3.0 | 813.0 | 0.01 | 0.0 |
| **S3_M5_REJ_RR_BE** | 122 | 100 | 31.0% | 1.06 | +1.68 | +168.3 | 774.8 | 0.31 | 0.22 |
| **S4_M5_REJ_W23_ONLY** | 122 | 69 | 33.3% | 1.28 | +7.41 | +511.5 | 550.4 | 1.16 | 0.93 |
| **S5_M5_REJ_TOP_GEX_ONLY** | 122 | 89 | 32.6% | 1.2 | +5.46 | +485.8 | 597.4 | 1.0 | 0.81 |

### WIN · Out-of-Sample (Jul–Dez)

| Estratégia | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **S1_M5_REJ_BASE** | 108 | 89 | 53.9% | 1.05 | +1.87 | +166.0 | 512.0 | 0.35 | 0.32 |
| **S2_M5_REJ_VOL_GUARD** | 108 | 81 | 49.4% | 0.96 | -1.67 | -135.0 | 848.0 | -0.31 | -0.16 |
| **S3_M5_REJ_RR_BE** | 108 | 81 | 24.7% | 0.85 | -4.71 | -381.7 | 886.5 | -0.89 | -0.43 |
| **S4_M5_REJ_W23_ONLY** | 108 | 50 | 22.0% | 0.78 | -6.67 | -333.3 | 601.5 | -1.06 | -0.55 |
| **S5_M5_REJ_TOP_GEX_ONLY** | 108 | 89 | 25.8% | 0.86 | -4.51 | -401.7 | 723.8 | -0.9 | -0.56 |

### WIN · Alta Vol (Nov–Dez)

| Estratégia | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **S1_M5_REJ_BASE** | 22 | 18 | 55.6% | 1.14 | +5.61 | +101.0 | 281.0 | 0.8 | 0.36 |
| **S2_M5_REJ_VOL_GUARD** | 22 | 14 | 50.0% | 1.06 | +2.29 | +32.0 | 262.0 | 0.35 | 0.12 |
| **S3_M5_REJ_RR_BE** | 22 | 14 | 35.7% | 1.52 | +13.65 | +191.1 | 223.6 | 1.96 | 0.85 |
| **S4_M5_REJ_W23_ONLY** | 22 | 10 | 30.0% | 1.54 | +12.18 | +121.8 | 151.1 | 2.06 | 0.81 |
| **S5_M5_REJ_TOP_GEX_ONLY** | 22 | 16 | 37.5% | 1.53 | +15.12 | +241.9 | 223.6 | 2.9 | 1.08 |

### Veredito WIN (Critério: PF >= 1.50 em IS e OOS + sobrevivência em Nov–Dez)

- `S1_M5_REJ_BASE`: **REPROVADO** (IS PF=`0.95`, OOS PF=`1.05`, Nov–Dez=`R$ +101.0`)
- `S2_M5_REJ_VOL_GUARD`: **REPROVADO** (IS PF=`1.0`, OOS PF=`0.96`, Nov–Dez=`R$ +32.0`)
- `S3_M5_REJ_RR_BE`: **REPROVADO** (IS PF=`1.06`, OOS PF=`0.85`, Nov–Dez=`R$ +191.1`)
- `S4_M5_REJ_W23_ONLY`: **REPROVADO** (IS PF=`1.28`, OOS PF=`0.78`, Nov–Dez=`R$ +121.8`)
- `S5_M5_REJ_TOP_GEX_ONLY`: **REPROVADO** (IS PF=`1.2`, OOS PF=`0.86`, Nov–Dez=`R$ +241.9`)

## WDO

### WDO · Ano 2026 Completo

| Estratégia | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **S1_M5_REJ_BASE** | 227 | 211 | 46.9% | 0.81 | -10.05 | -2120.0 | 2120.0 | -1.52 | -1.0 |
| **S2_M5_REJ_VOL_GUARD** | 227 | 184 | 46.7% | 0.79 | -11.25 | -2070.0 | 2390.0 | -1.69 | -0.87 |
| **S3_M5_REJ_RR_BE** | 227 | 183 | 30.1% | 0.72 | -12.86 | -2354.0 | 2600.5 | -2.0 | -0.91 |
| **S4_M5_REJ_W23_ONLY** | 227 | 109 | 26.6% | 0.67 | -15.50 | -1689.8 | 2099.8 | -1.81 | -0.8 |
| **S5_M5_REJ_TOP_GEX_ONLY** | 227 | 157 | 31.2% | 0.74 | -12.07 | -1894.8 | 2309.8 | -1.72 | -0.82 |

### WDO · In-Sample (Jan–Jun)

| Estratégia | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **S1_M5_REJ_BASE** | 122 | 106 | 43.4% | 0.72 | -15.71 | -1665.0 | 1685.0 | -2.35 | -0.99 |
| **S2_M5_REJ_VOL_GUARD** | 122 | 96 | 40.6% | 0.63 | -21.88 | -2100.0 | 2390.0 | -3.14 | -0.88 |
| **S3_M5_REJ_RR_BE** | 122 | 96 | 24.0% | 0.56 | -23.29 | -2235.5 | 2350.5 | -3.49 | -0.95 |
| **S4_M5_REJ_W23_ONLY** | 122 | 64 | 21.9% | 0.5 | -26.43 | -1691.2 | 1966.2 | -3.2 | -0.86 |
| **S5_M5_REJ_TOP_GEX_ONLY** | 122 | 83 | 26.5% | 0.63 | -18.85 | -1564.5 | 2039.5 | -2.63 | -0.77 |

### WDO · Out-of-Sample (Jul–Dez)

| Estratégia | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **S1_M5_REJ_BASE** | 105 | 105 | 50.5% | 0.91 | -4.33 | -455.0 | 1340.0 | -0.67 | -0.34 |
| **S2_M5_REJ_VOL_GUARD** | 105 | 88 | 53.4% | 1.01 | +0.34 | +30.0 | 1000.0 | 0.05 | 0.03 |
| **S3_M5_REJ_RR_BE** | 105 | 87 | 36.8% | 0.97 | -1.36 | -118.5 | 1208.5 | -0.22 | -0.1 |
| **S4_M5_REJ_W23_ONLY** | 105 | 45 | 33.3% | 1.0 | +0.03 | +1.5 | 988.5 | 0.0 | 0.0 |
| **S5_M5_REJ_TOP_GEX_ONLY** | 105 | 74 | 36.5% | 0.89 | -4.46 | -330.2 | 990.2 | -0.65 | -0.33 |

### WDO · Alta Vol (Nov–Dez)

| Estratégia | Dias | Trades | WR % | PF | Expect. (R$) | PnL Total (R$) | Max DD (R$) | Sharpe | PnL/DD |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **S1_M5_REJ_BASE** | 19 | 23 | 43.5% | 0.68 | -20.87 | -480.0 | 945.0 | -3.0 | -0.51 |
| **S2_M5_REJ_VOL_GUARD** | 19 | 20 | 45.0% | 0.72 | -17.25 | -345.0 | 730.0 | -2.7 | -0.47 |
| **S3_M5_REJ_RR_BE** | 19 | 20 | 30.0% | 0.76 | -12.68 | -253.5 | 523.5 | -2.02 | -0.48 |
| **S4_M5_REJ_W23_ONLY** | 19 | 16 | 31.2% | 0.79 | -11.47 | -183.5 | 453.5 | -1.57 | -0.4 |
| **S5_M5_REJ_TOP_GEX_ONLY** | 19 | 17 | 29.4% | 0.68 | -17.96 | -305.2 | 575.2 | -2.46 | -0.53 |

### Veredito WDO (Critério: PF >= 1.50 em IS e OOS + sobrevivência em Nov–Dez)

- `S1_M5_REJ_BASE`: **REPROVADO** (IS PF=`0.72`, OOS PF=`0.91`, Nov–Dez=`R$ -480.0`)
- `S2_M5_REJ_VOL_GUARD`: **REPROVADO** (IS PF=`0.63`, OOS PF=`1.01`, Nov–Dez=`R$ -345.0`)
- `S3_M5_REJ_RR_BE`: **REPROVADO** (IS PF=`0.56`, OOS PF=`0.97`, Nov–Dez=`R$ -253.5`)
- `S4_M5_REJ_W23_ONLY`: **REPROVADO** (IS PF=`0.5`, OOS PF=`1.0`, Nov–Dez=`R$ -183.5`)
- `S5_M5_REJ_TOP_GEX_ONLY`: **REPROVADO** (IS PF=`0.63`, OOS PF=`0.89`, Nov–Dez=`R$ -305.2`)
