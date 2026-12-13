# Estudo Causal 1 — Direcional e Filtros via Opções (BOVA11 + 5 Blue Chips) no Painel WIN (2026)

- **Base:** `230/230` sessões do WIN (`daily_regime_2026.csv`), `1060` trades do portfólio oficial (`portfolio_div_trades.csv`) e `16037` trades do universo OOS (`oos_trades.csv`).
- **Zero Look-Ahead:** todos os indicadores de opções atribuídos à sessão `D` vêm estritamente de `D-1 < D` (`COTAHIST_A2026.ZIP`) e `D_oi < D` (`oi_2026_top10.pkl`).

## Bloco A — Poder Preditivo Diário na Sessão WIN (`D-1 → D`)

### Sinais Direcionais (Retorno Abertura → Fechamento WIN)
| Indicador de Opções (D-1) | n | Spearman ρ | p-valor | % Alta Tercil Inf | % Alta Tercil Sup | Spread (p.p.) |
|---|---:|---:|---:|---:|---:|---:|
| Tendência Ponderada 5 Blue Chips | 230 | +0.026 | 0.6975 | 43.5% | 46.5% | +3.0 |
| Skew 5% Percentil 60d (BOVA11) | 230 | +0.010 | 0.8766 | 46.9% | 52.6% | +5.7 |
| PCR OI D-1 (BOVA11) | 229 | -0.005 | 0.9382 | 44.7% | 49.0% | +4.3 |
| PCR Volume D-1 (BOVA11) | 230 | +0.020 | 0.7618 | 51.9% | 54.5% | +2.6 |
| PCR OI Médio 5 Blue Chips | 229 | +0.104 | 0.1182 | 42.1% | 50.0% | +7.9 |
| Posição Spot vs Walls 5 Blue Chips | 229 | -0.045 | 0.4959 | 51.3% | 50.0% | -1.3 |
| Variação IV ATM 1d (BOVA11) | 204 | +0.043 | 0.5414 | 54.4% | 47.8% | -6.6 |

### Sinais de Volatilidade / Amplitude (Range Diário e Trend Day Forte)
| Indicador de Opções (D-1) | n | Pearson r (Range) | p-valor | Range Tercil Baixo | Range Tercil Alto | Trend Forte Baixo → Alto |
|---|---:|---:|---:|---:|---:|---:|
| Range Implícito Diário BOVA11 (IV/sqrt(252)) | 204 | +0.281 | 0.0000 | 1.68% | 2.09% | 26.5% → 30.9% |
| IV ATM BOVA11 (%) | 204 | +0.281 | 0.0000 | 1.68% | 2.09% | 26.5% → 30.9% |
| IV ATM Média 5 Blue Chips (%) | 229 | +0.250 | 0.0001 | 1.66% | 2.04% | 24.7% → 30.3% |
| IV Rank 60d BOVA11 | 230 | +0.187 | 0.0044 | 1.65% | 2.04% | 24.7% → 35.5% |
| VRP BOVA11 (IV - RV20) | 204 | +0.087 | 0.2142 | 1.73% | 1.94% | 22.1% → 26.5% |
| Variação IV 1d Média 5 Blue Chips | 229 | +0.008 | 0.9094 | 1.78% | 1.88% | 18.2% → 34.2% |

## Bloco C — Backtest Walk-Forward de Filtros/Sizers no Portfólio WIN (`portfolio_div_trades.csv`)

| Variante | Veredito | Exp. Média | FULL Sharpe (Δ) | FULL PnL/DD (Δ) | IS Sharpe (Δ) | OOS Sharpe (Δ) | OOS PnL/DD (Δ) | Out–Nov PnL | OOS24k Sharpe (Δ) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **W0_BASELINE** | **BASE** | 1.00x | 5.16 (+0.00) | 9.99 (+0.00) | 5.56 (+0.00) | 4.58 (+0.00) | 3.70 (+0.00) | R$ +293 | 9.00 (+0.00) |
| **F1_BC_TREND_BLOCK** | **REPROVADO** | 0.72x | 4.51 (-0.65) | 11.50 (+1.51) | 5.18 (-0.38) | 3.46 (-1.12) | 3.23 (-0.47) | R$ +450 | 6.38 (-2.62) |
| **F1B_BC_TREND_HALF** | **REPROVADO** | 0.86x | 4.97 (-0.19) | 13.25 (+3.26) | 5.43 (-0.13) | 4.29 (-0.29) | 4.38 (+0.68) | R$ +372 | 8.21 (-0.79) |
| **F2_SKEW_HIGH_NO_BUY** | **PARCIAL** | 0.94x | 5.39 (+0.23) | 11.70 (+1.71) | 5.61 (+0.05) | 5.07 (+0.49) | 4.36 (+0.66) | R$ +506 | 8.83 (-0.17) |
| **F3_PCR_OI_ALIGN_HALF** | **REPROVADO** | 0.76x | 4.95 (-0.21) | 10.89 (+0.90) | 5.34 (-0.22) | 4.43 (-0.15) | 4.32 (+0.62) | R$ +418 | 8.63 (-0.37) |
| **F4_PANIC_NO_BUY** | **REPROVADO** | 0.93x | 4.97 (-0.19) | 9.13 (-0.86) | 5.56 (+0.00) | 4.17 (-0.41) | 3.32 (-0.38) | R$ -151 | 7.46 (-1.54) |
| **F4B_PANIC_HALF_BUY** | **REPROVADO** | 0.96x | 5.13 (-0.03) | 9.56 (-0.43) | 5.65 (+0.09) | 4.40 (-0.18) | 3.51 (-0.19) | R$ +71 | 8.47 (-0.53) |
| **V1_HIGH_IV_BOOST** | **REPROVADO** | 1.06x | 4.65 (-0.51) | 8.02 (-1.97) | 4.76 (-0.80) | 4.49 (-0.09) | 3.40 (-0.30) | R$ +187 | 9.15 (+0.15) |
| **V2_LOW_IV_HALF** | **REPROVADO** | 0.87x | 4.76 (-0.40) | 8.27 (-1.72) | 4.77 (-0.79) | 4.72 (+0.14) | 3.69 (-0.01) | R$ +277 | 8.87 (-0.13) |
| **V3_HIGH_IMP_RANGE_BOOST** | **REPROVADO** | 0.95x | 4.74 (-0.42) | 7.30 (-2.69) | 5.23 (-0.33) | 4.11 (-0.47) | 2.81 (-0.89) | R$ +320 | 8.71 (-0.29) |
| **V4_VRP_POS_BOOST** | **REPROVADO** | 1.04x | 4.57 (-0.59) | 7.97 (-2.02) | 5.31 (-0.25) | 3.59 (-0.99) | 2.72 (-0.98) | R$ -362 | 8.18 (-0.82) |
| **V5_VRP_NEG_BOOST** | **PARCIAL** | 0.96x | 5.48 (+0.32) | 13.11 (+3.12) | 5.44 (-0.12) | 5.55 (+0.97) | 5.20 (+1.50) | R$ +948 | 9.13 (+0.13) |
| **V6_IV_EXPANDING_BOOST** | **REPROVADO** | 1.04x | 4.78 (-0.38) | 8.38 (-1.61) | 4.98 (-0.58) | 4.50 (-0.08) | 3.03 (-0.67) | R$ +53 | 8.62 (-0.38) |
