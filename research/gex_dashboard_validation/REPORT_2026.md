# Validação Causal 2026 — 3 Blocos do `gex-dashboard` (WIN & WDO)

Gerado em: `2026-12-12T22:22:54` | Zero look-ahead (`D_oi < D`, `D_oi_prev < D_oi`, percentil rolling causal de 60 sessões).

## Bloco 1 — Auditoria Honesta de Walls Tocadas & Dias de Tendência Limpa

### WIN (230 sessões | Perna limpa: 179 (77.8%), início ≤11:30 em 80.4% | **Trend Day Forte**: 66 = 28.7%)

| Nível | Total | Tocadas (%) | Hold % (Tocadas) | Break % | Hold % (Decididas) | Sym 1:1 Hold % | Rev 30m | Rev 60m |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Wall_W3** | 230 | 52 (22.6%) | 55.8% | 40.4% | 58.0% | 76.6% | +203.1 | +304.8 |
| **Wall_W2** | 460 | 65 (14.1%) | 64.6% | 30.8% | 67.7% | 80.6% | +121.1 | +116.2 |
| **Wall_W1** | 3008 | 492 (16.4%) | 54.1% | 40.0% | 57.5% | 76.0% | -6.5 | -16.4 |
| **ALL_WALLS** | 3698 | 609 (16.5%) | 55.3% | 39.1% | 58.6% | 76.5% | +25.0 | +25.2 |
| **MidWall** | 3468 | 603 (17.4%) | 55.7% | 37.5% | 59.8% | 77.3% | +42.7 | +49.1 |
| **MaxGamma** | 229 | 12 (5.2%) | 33.3% | 50.0% | 40.0% | 70.0% | -78.4 | +7.9 |
| **MinGamma** | 230 | 13 (5.7%) | 23.1% | 53.8% | 30.0% | 83.3% | +332.3 | +230.8 |
| **GammaFlip** | 230 | 25 (10.9%) | 56.0% | 36.0% | 60.9% | 87.0% | -103.6 | -139.4 |

**Walls por Regime de Abertura (WIN):** `POS_GAMMA`: Hold 58.3% (Sym 77.3%, n=331) | `NEG_GAMMA`: Hold 59.0% (Sym 75.6%, n=278)

### WDO (227 sessões | Perna limpa: 96 (42.3%), início ≤11:30 em 79.2% | **Trend Day Forte**: 36 = 15.9%)

| Nível | Total | Tocadas (%) | Hold % (Tocadas) | Break % | Hold % (Decididas) | Sym 1:1 Hold % | Rev 30m | Rev 60m |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Wall_W3** | 227 | 36 (15.9%) | 44.4% | 25.0% | 64.0% | 76.9% | +5.3 | +7.7 |
| **Wall_W2** | 453 | 72 (15.9%) | 45.8% | 27.8% | 62.3% | 76.3% | +3.9 | +4.5 |
| **Wall_W1** | 2938 | 263 (9.0%) | 37.6% | 31.6% | 54.4% | 66.5% | +2.0 | +2.6 |
| **ALL_WALLS** | 3618 | 371 (10.3%) | 39.9% | 30.2% | 56.9% | 69.5% | +2.7 | +3.5 |
| **MidWall** | 3391 | 376 (11.1%) | 34.3% | 33.8% | 50.4% | 67.0% | +2.3 | +2.1 |
| **MaxGamma** | 227 | 4 (1.8%) | 25.0% | 50.0% | 33.3% | 66.7% | +1.9 | -22.4 |
| **MinGamma** | 227 | 11 (4.8%) | 36.4% | 27.3% | 57.1% | 88.9% | +8.1 | +12.0 |
| **GammaFlip** | 227 | 36 (15.9%) | 33.3% | 30.6% | 52.2% | 76.0% | +4.1 | +0.7 |

**Walls por Regime de Abertura (WDO):** `POS_GAMMA`: Hold 55.4% (Sym 68.2%, n=171) | `NEG_GAMMA`: Hold 58.3% (Sym 70.7%, n=200)

## Bloco 2 — Semáforo de Risco (Percentil GEX + DEX) vs Flip Binário

### WIN (p Clean Trend Vd vs Vm: `0.6933` | p **Trend Forte** Vd vs Vm: `0.2825` | p PnL diário MWU: `0.8817`)

| Filtro / Regime | Dias | Perna Limpa (%) | **Trend Forte (%)** | Range % | Break Wall % | Trades (Port.) | WR % | PF | Expect. (R$/1c) | PnL Total (R$) | Max DD (R$) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Semáforo **VERDE** | 85 | 66 (77.6%) | 21 (24.7%) | 1.75% | 36.9% | 446 | 60.3% | 1.56 | +11.82 | +5272.0 | 1334.0 |
| Semáforo **LARANJA** | 57 | 44 (77.2%) | 15 (26.3%) | 1.7% | 42.8% | 204 | 64.7% | 1.87 | +13.53 | +2761.0 | 605.0 |
| Semáforo **VERMELHO** | 67 | 54 (80.6%) | 22 (32.8%) | 1.99% | 38.5% | 356 | 62.4% | 1.89 | +16.71 | +5948.0 | 679.0 |
| Semáforo **WARMUP** | 21 | 15 (71.4%) | 8 (38.1%) | 1.78% | 40.7% | 54 | 59.3% | 1.35 | +7.02 | +379.0 | 352.0 |
| Binário `POS_GAMMA` | 131 | 99 (75.6%) | 38 (29.0%) | 1.76% | 38.7% | 561 | 61.3% | 1.62 | +12.50 | +7013.0 | 1334.0 |
| Binário `NEG_GAMMA` | 99 | 80 (80.8%) | 28 (28.3%) | 1.88% | 39.6% | 499 | 62.3% | 1.8 | +14.72 | +7347.0 | 679.0 |
| Split `VERMELHO_DEX_BAIXO` | 59 | 47 (79.7%) | 19 (32.2%) | 1.95% | 39.6% | 325 | 62.2% | 1.86 | +16.85 | +5477.0 | 679.0 |
| Split `VERMELHO_DEX_NORMAL` | 8 | 7 (87.5%) | 3 (37.5%) | 2.35% | 30.8% | 31 | 64.5% | 2.37 | +15.19 | +471.0 | 104.0 |

**Novembro/2026 (WIN):** 19 sessões no histórico M1 | Semáforo: `{'VERMELHO': 13, 'LARANJA': 5, 'VERDE': 1}` | Tendência limpa: `16` dias | Trades no log (01–06/11): 11 (R$ +258.0).

**Robustez no universo OOS completo (`oos_trades.csv`, 24k trades):** `VERDE`: 6173 tr, PF=1.3, Exp=R$+6.72 | `LARANJA`: 3517 tr, PF=1.24, Exp=R$+5.18 | `VERMELHO`: 4994 tr, PF=1.39, Exp=R$+8.41

### WDO (p Clean Trend Vd vs Vm: `0.3016` | p **Trend Forte** Vd vs Vm: `0.1276` | p PnL diário MWU: `0.7702`)

| Filtro / Regime | Dias | Perna Limpa (%) | **Trend Forte (%)** | Range % | Break Wall % | Trades (Port.) | WR % | PF | Expect. (R$/1c) | PnL Total (R$) | Max DD (R$) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Semáforo **VERDE** | 61 | 29 (47.5%) | 15 (24.6%) | 1.16% | 35.5% | 279 | 57.0% | 1.3 | +9.62 | +2685.0 | 1845.0 |
| Semáforo **LARANJA** | 66 | 25 (37.9%) | 8 (12.1%) | 0.95% | 25.8% | 265 | 58.1% | 1.47 | +13.51 | +3580.0 | 2515.0 |
| Semáforo **VERMELHO** | 79 | 30 (38.0%) | 11 (13.9%) | 0.95% | 29.1% | 404 | 59.9% | 1.48 | +14.33 | +5790.0 | 1320.0 |
| Semáforo **WARMUP** | 21 | 12 (57.1%) | 2 (9.5%) | 0.93% | 30.0% | 155 | 58.1% | 1.24 | +7.90 | +1225.0 | 1465.0 |
| Binário `POS_GAMMA` | 104 | 41 (39.4%) | 17 (16.3%) | 1.01% | 31.6% | 487 | 59.3% | 1.41 | +12.28 | +5980.0 | 2630.0 |
| Binário `NEG_GAMMA` | 123 | 55 (44.7%) | 19 (15.4%) | 0.99% | 29.0% | 616 | 57.8% | 1.38 | +11.85 | +7300.0 | 1615.0 |
| Split `VERMELHO_DEX_BAIXO` | 43 | 23 (53.5%) | 6 (14.0%) | 1.09% | 33.3% | 239 | 61.1% | 1.45 | +15.42 | +3685.0 | 1320.0 |
| Split `VERMELHO_DEX_NORMAL` | 36 | 7 (19.4%) | 5 (13.9%) | 0.8% | 21.7% | 165 | 58.2% | 1.55 | +12.76 | +2105.0 | 515.0 |

**Novembro/2026 (WDO):** 19 sessões no histórico M1 | Semáforo: `{'VERDE': 16, 'LARANJA': 3}` | Tendência limpa: `12` dias | Trades no log (01–06/11): 28 (R$ +1065.0).

**Robustez no universo OOS completo (`oos_trades.csv`, 24k trades):** `VERDE`: 2148 tr, PF=1.28, Exp=R$+10.09 | `LARANJA`: 2256 tr, PF=1.19, Exp=R$+6.50 | `VERMELHO`: 2917 tr, PF=1.24, Exp=R$+8.52

## Bloco 3 — Parede Fresca vs Desmontando (`ΔOI` mesmo vencimento)

### WIN (Match Wall→Strike: 3601/3666 = 98.23% | p-valor Hold Fresca vs Desmontando: `0.3379`)

| Grupo / Bucket ΔOI | Total Walls | Tocadas | Hold % (Toc.) | Break % | Hold % (Dec.) | Sym 1:1 Hold % | Rev 30m | Rev 60m |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Todas Walls · **FRESCA** | 851 | 157 | 54.1% | 39.5% | 57.8% | 75.5% | +54.9 | +82.1 |
| Todas Walls · **ESTAVEL** | 2368 | 354 | 55.1% | 40.1% | 57.9% | 77.3% | +18.9 | -7.7 |
| Todas Walls · **DESMONTANDO** | 382 | 83 | 61.4% | 31.3% | 66.2% | 77.9% | +15.5 | +81.2 |
| Majors W2/W3 · **FRESCA** | 140 | 25 | 52.0% | 36.0% | 59.1% | 72.7% | +192.7 | +254.1 |
| Majors W2/W3 · **ESTAVEL** | 445 | 67 | 68.7% | 31.3% | 68.7% | 84.1% | +152.7 | +184.2 |
| Majors W2/W3 · **DESMONTANDO** | 89 | 24 | 50.0% | 41.7% | 54.5% | 73.9% | +142.6 | +173.4 |

### WDO (Match Wall→Strike: 3243/3570 = 90.84% | p-valor Hold Fresca vs Desmontando: `0.6005`)

| Grupo / Bucket ΔOI | Total Walls | Tocadas | Hold % (Toc.) | Break % | Hold % (Dec.) | Sym 1:1 Hold % | Rev 30m | Rev 60m |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Todas Walls · **FRESCA** | 401 | 53 | 41.5% | 30.2% | 57.9% | 76.9% | +0.3 | -0.1 |
| Todas Walls · **ESTAVEL** | 2686 | 256 | 38.3% | 31.2% | 55.1% | 68.0% | +2.8 | +3.6 |
| Todas Walls · **DESMONTANDO** | 156 | 20 | 50.0% | 15.0% | 76.9% | 92.3% | +9.3 | +14.1 |
| Majors W2/W3 · **FRESCA** | 105 | 16 | 37.5% | 31.2% | 54.5% | 81.8% | +3.3 | +1.1 |
| Majors W2/W3 · **ESTAVEL** | 461 | 65 | 41.5% | 27.7% | 60.0% | 75.5% | +4.3 | +5.4 |
| Majors W2/W3 · **DESMONTANDO** | 45 | 10 | 60.0% | 20.0% | 75.0% | 85.7% | +8.1 | +17.4 |
