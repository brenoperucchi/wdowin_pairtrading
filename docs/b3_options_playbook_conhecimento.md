# Base de Conhecimento Profunda: Opções na B3 (Modelo Quantitativo 2023–2026)

> **Síntese Executiva:** Este documento consolida todo o conhecimento empírico, arquitetural e operacional construído ao longo da adaptação do `options-strategy-radar` para a B3, culminando na bateria de **23.620 trades reais (`COTAHIST` 2023–2026)**, na validação **Walk-Forward (`2023–24 → 2025 → 2026`)**, na integração em produção em [walls.css-pro.com.br](https://walls.css-pro.com.br/) e na **simulação causal de teto operacional e dimensionamento de banca**.
>
> **Conclusão Principal:** Com teto prático de **6 posições simultâneas (máximo 2 por ativo)**, os 4 setups validados reduzem o pico de capital em risco de **R\$ 17.000 para R\$ 6.000 (-64,7%)**, mantêm o `Profit Factor` líquido real em **1,57** (`Stress PF 1,27`), elevam o **Sharpe anualizado de 1,98 para 2,07** e entregam **CAGR de 55,73%** sobre uma banca de referência de R\$ 15.000 com risco fixo de R\$ 1.000/operação — ou **+R\$ 135.000 de lucro líquido** (`CAGR 72,64%`, banca final de **R\$ 155.000**) em juros compostos de **5% do patrimônio por trade** partindo de **R\$ 20.000** (teto de R\$ 2.500/trade).

---

## 1. A Jornada Completa: Do NSE (`options-strategy-radar`) ao Modelo B3 Operável

### 1.1 Origem e Adaptação Estrutural
O projeto partiu da adaptação do radar indiano (`85599/options-strategy-radar`, desenhado para NSE/NIFTY) para o mercado brasileiro de opções sobre ações e ETFs da B3 em [b3_options_strategy_radar.py](file:///c:/Users/ryzen/Downloads/Antigravity/wdo%20win%20pair%20trading/core/b3_options_strategy_radar.py):

- **Taxa livre de risco e calendário:** substituímos a base 365 indiana por **252 dias úteis/ano** (`numpy.busday_count` via `business_days_between`) e **Selic anualizada** (`SELIC_RATE = 0.1475`) no modelo Black-Scholes (`bs_greeks` e `implied_vol_bs`).
- **Regra de vencimento mensal B3:** implementado `is_monthly_expiry` tratando a regra da 3ª sexta-feira e a antecipação para quinta-feira quando a sexta é feriado nacional (ex.: `2026-11-19`, véspera do Dia da Consciência Negra).
- **Universo Top 10 Líquido (`DEFAULT_SYMBOLS`):** `PETR4`, `VALE3`, `BOVA11`, `BBAS3`, `BBDC4`, `ITUB4`, `B3SA3`, `MGLU3`, `ABEV3` e `CSAN3`.
  - *Descoberta operacional:* inicialmente cogitou-se `SMAL11` como 10º ativo, mas a inspeção direta do servidor XP no MetaTrader 5 revelou que existe apenas o papel à vista `SMAL11` com **zero contratos de opções `SMAL*`** listados, levando à substituição por `CSAN3` (844 contratos ativos no MT5).

### 1.2 Arquitetura de Dados em 3 Camadas + Posições em Aberto B3
1. **`MT5_LIVE`:** book bid/ask em tempo real via MetaTrader 5 durante o pregão B3.
2. **`MT5_EOD`:** fechamento D1 oficial via MT5 fora do horário de pregão ou sem book ativo.
3. **`B3_EOD_FALLBACK`:** fallback resiliente via Yahoo Finance (`.SA`) + caches locais (`b3_options_catalog_cache.json`, `b3_options_quotes_cache.json`, `b3_trade_info_cache.json`) + `TradeInformationConsolidatedFile` da B3 + Black-Scholes teórico quando necessário.
4. **Open Interest (OI / Walls):** extraído dos arquivos oficiais da B3 em `gex/data/Posi*.csv`, alimentando PCR, variação D-1 vs D-2 (`changeinOpenInterest`), proporção **coberto vs descoberto** (`oiCovered` / `oiUncovered`) e detecção de Put Wall / Call Wall.

### 1.3 Os 7 Erros Críticos Descobertos e Resolvidos na Construção
Cada bug abaixo causava distorções silenciosas que teriam invalidado tanto o painel ao vivo quanto os backtests:

1. **Ticks *after-hours* zerados ou defasados no MT5:** fora do pregão, `symbol_info_tick` retorna `0.0` (ex.: `BBAS3`) ou preço atrasado (`BOVA11` em `162,99` vs fechamento D1 `166,20`). *Correção:* checagem de horário BRT e frescor da data do tick, com fallback automático para o fechamento `TIMEFRAME_D1`.
2. **Coluna de Open Interest vazia na B3:** a coluna `Contratos em aberto` vem preenchida com `"-"` para opções de ações. *Correção:* leitura de `Total de posições`, `Quantidade coberta` e `Quantidade descoberta` nos arquivos `Posi*.csv` (`skiprows=2`, `encoding="latin1"`, `sep=";"`, ordenação via regex `DD-MM-YYYY`).
3. **Divergência de preços ajustados (MT5) vs nominais (`COTAHIST`):** o histórico D1 do MT5 para `PETR4` é ajustado por dividendos (`2026-01-02 = 28,31`), enquanto o `COTAHIST` oficial da B3 traz o preço nominal (`30,71`) que casa exatamente com o strike (`PREEXE`) da opção (que na B3 é corrigido por proventos). Usar spot ajustado contra strike nominal gera deltas e IVs falsos. *Correção:* uso estrito do `COTAHIST` nominal (`A2023`..`A2026`) nos backtests.
4. **Filtro `ESPECI` errado no `COTAHIST`:** ações e ETFs têm especificações distintas; misturar `ON`/`PN`/`CI` polui o spot diário. *Correção:* mapeamento explícito em [bt_battery_data.py](file:///c:/Users/ryzen/Downloads/Antigravity/wdo%20win%20pair%20trading/research/bt_battery_data.py): `PN` (`PETR4`, `BBDC4`, `ITUB4`), `CI` (`BOVA11`), `ON` (`VALE3`, `BBAS3`, `B3SA3`, `MGLU3`, `ABEV3`, `CSAN3`).
5. **Look-ahead silencioso em desdobramentos/grupamentos:** sem detector causal de splits, os indicadores (`EMA 20/50`, `RSI 14`, `RV 20`) quebram e operações simuladas através da data de split exibem lucros fictícios. *Correção:* `detect_splits_and_build_adj_closes` detectou `BBAS3` (`2024-04-16`), `MGLU3` (`2024-05-27` e `2026-10-26`) e `CSAN3` (`2026-10-26`), reescalando `adj_close` apenas para indicadores e bloqueando entradas que atravessem datas de split.
6. **Overfitting da recalibração direcional (`scoring_mode = "b3"` vs `"legacy_nse"`):** em backtest Out-of-Sample mensal (`VALE3 + BBAS3`), a recalibração direcional criada inicialmente superajustou `PETR4` e derrubou o PF OOS de `0,93` para `0,56` (e a limpeza isolada `legacy_hygiene` caiu para `0,87`). *Decisão:* mantivemos `scoring_mode = "legacy_nse"` como base diagnóstica e construímos uma camada ortogonal de **4 Setups Validados em Walk-Forward (`validated_setups`)** diretamente acoplada ao motor de produção.
7. **Semeadura causal de IV Histórica (`60` observações):** o filtro `IV Rank 60d` exige histórico causal de IV ATM por ativo. *Correção:* script [seed_iv_history_60d.py](file:///c:/Users/ryzen/Downloads/Antigravity/wdo%20win%20pair%20trading/research/seed_iv_history_60d.py) populou [b3_iv_history_60d.json](file:///c:/Users/ryzen/Downloads/Antigravity/wdo%20win%20pair%20trading/data/b3_iv_history_60d.json) com 58–60 observações por ativo.

---

## 2. As 5 Leis Estruturais das Opções na B3

A bateria completa de [bt_battery_4y_b3.py](file:///c:/Users/ryzen/Downloads/Antigravity/wdo%20win%20pair%20trading/research/bt_battery_4y_b3.py) e [bt_battery_analyze.py](file:///c:/Users/ryzen/Downloads/Antigravity/wdo%20win%20pair%20trading/research/bt_battery_analyze.py) avaliou **23.620 trades reais** em 3 regimes de custo:
- **`GROSS`:** fechamento puro sem custos.
- **`NET_REAL`:** `max(R\$ 0,01; 1,5% do prêmio)` por perna na entrada e na saída + `0,06%` de taxas B3.
- **`NET_STRESS`:** `max(R\$ 0,02; 2,5% do prêmio)` por perna na entrada e na saída + `0,06%` de taxas B3.

Desses dados emergiram **5 leis estruturais duras**:

### Lei 1 — Microestrutura de Slippage Destrói Ativos Abaixo de R\$ 25
No bruto (`GROSS`), ações baratas parecem excelentes (`CSAN3 PF 1,40`, `MGLU3 PF 1,31`). Porém, em travas com largura de `R\$ 0,47–0,64`, pagar `R\$ 0,01–0,02` de slippage por perna na entrada e na saída consome quase toda a assimetria:

| Ativo | Spot Médio (R\$) | Largura Média (R\$) | Trades | Gross PF | **Net Real PF** | **Net Real Ret/Op** | **Net Stress PF** |
|---|---:|---:|---:|---:|---:|---:|---:|
| `BOVA11` | 140,76 | 5,68 | 2.652 | 1,17 | **1,00** | -0,07% | 0,89 |
| `ITUB4` | 36,21 | 1,42 | 2.055 | 1,22 | **0,95** | -1,93% | 0,75 |
| `PETR4` | 37,05 | 1,50 | 2.466 | 1,23 | **0,94** | -2,03% | 0,75 |
| `VALE3` | 65,87 | 2,60 | 2.322 | 1,15 | **0,93** | -2,22% | 0,79 |
| `BBAS3` | 28,09 | 1,14 | 2.280 | 1,27 | **0,92** | -2,81% | 0,69 |
| `CSAN3` | 11,20 | 0,54 | 1.324 | 1,40 | 0,87 | -4,74% | 0,53 |
| `ABEV3` | 13,89 | 0,55 | 1.547 | 1,28 | 0,79 | -8,34% | 0,48 |
| `B3SA3` | 13,86 | 0,57 | 1.864 | 1,24 | 0,77 | -9,08% | 0,47 |
| `MGLU3` | 7,44 | 0,47 | 1.817 | 1,31 | 0,77 | -9,54% | 0,43 |
| `BBDC4` | 15,93 | 0,64 | 2.140 | 1,20 | 0,76 | -9,01% | 0,48 |

**Regra de ouro:** Concentrar operações sistemáticas em **`spot >= R\$ 25,00`** (`PETR4`, `ITUB4`, `VALE3`, `BBAS3` quando acima de R\$ 25, `BOVA11`). Em ativos `< R\$ 25`, apenas a `Trava Alta ITM 15du` com `VRP >= +3` sobreviveu em amostra pequena (`ABEV3 PF 3,40`, `n=13`), enquanto `BBDC4` e `MGLU3` quebraram em `NET_STRESS` (`PF 0,71` e `0,74`).

### Lei 2 — Travas a Crédito (`Bull Put` / `Bear Call`) Têm Expectativa Negativa Líquida na B3
Ao contrário do mercado americano (onde opções têm ticks menores em relação ao prêmio e maior liquidez de formadores de mercado em OTM), na B3 as travas a crédito recebem prêmios curtos (`15–25%` da largura). O `PF` líquido em todos os vencimentos (`5` a `35 du`) ficou entre **`0,41` e `0,87`** — **zero combinações aprovadas no Walk-Forward**. Toda a borda real do modelo está em **estruturas compradas a débito com risco travado**.

### Lei 3 — Saída Ativa (`TP 50%` ou `TIME 5 du`) Supera Carregar Até `D-1`
Em travas compradas, segurar até a semana do vencimento (`D-1`) expõe o capital à aceleração destrutiva de Theta/Gamma nos últimos 4 pregões. Encerrar com **TP de 50% do lucro máximo** (ou **5 du antes do vencimento** no `Straddle 35du`) preserva o edge líquido e eleva o giro de capital.

### Lei 4 — OI e Walls São Bússola de Strikes, Não Veto Mecânico
No teste incremental de `2026` sobre `BT_BULL_CALL_ITM_15DU` (`n=37`), exigir alinhamento rígido de `PCR / Walls` reduziu o `PF` de **`2,41` (`+R\$ 9.636`) para `1,54` (`+R\$ 3.694`)**. Os `5` trades *contra* as Walls (`unaligned`) tiveram **`100%` de acerto (`+R\$ 5.942`)**, pois rompimentos de muros de Call/Put geram os movimentos mais explosivos. Use Walls para escolher os strikes de alvo e proteção — não para vetar sinais validados.

### Lei 5 — Ortogonalidade de Setups + Controle de Simultaneidade Dobram o Retorno Ajustado ao Risco
Individualmente, cada um dos 4 setups aprovados tem **Sharpe anualizado entre `0,94` e `1,11`** e `Ret/DD` entre `3,32x` e `6,12x`. Combinados e limitados a no máximo **6 operações simultâneas (2 por ativo)**, o Sharpe sobe para **`2,07`** e o pico de risco aberto cai de **R\$ 17.000 para R\$ 6.000**.

---

## 3. Anatomia dos 4 Setups Validados no Walk-Forward (`2023–2026`)

Todos os 4 setups foram filtrados estritamente no treino (`2023–2024`), validados em `2025` e confirmados no **Out-of-Sample Cego `2026`**, fechando **todos os 4 anos positivos (`4/4`)** e com `boot_p` entre `0,0020` e `0,0295` (e `0,0005` na carteira combinada):

| Setup ID | Estrutura (2 pernas) | Janela DTE | Condição de Entrada | Regra de Saída | Trades (45m) | WR | Payoff | Exp. / Trade | PF 4A Real | OOS 25+26 PF | PF Stress | Max DD | Sharpe |
|---|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`BT_BULL_CALL_ITM_15DU`** | Trava Alta ITM (`C -3% / V +1%`) | `12–18 du` | `VRP >= +3,0` e `IV Rank >= 50%` (Todos) | `TP 50%` máx. ou `D-1` | 94 | **74,5%** | 0,62x | **+R\$ 183,49** | **1,82** | **2,44** | 1,24 | **-R\$ 2.820** | **1,11** |
| **`BT_BULL_CALL_ATM_5DU`** | Trava Alta ATM (`C ATM / V +4%`) | `3–7 du` | `Spot >= R\$ 25`, `IVR <= 35%`, `VRP <= 0` | `TP +50%` / `SL -50%` / `D-1` | 172 | 44,2% | **1,80x** | +R\$ 165,55 | 1,42 | 1,76 | 1,18 | -R\$ 6.166 | 0,94 |
| **`BT_BEAR_PUT_ITM_5DU`** | Trava Baixa ITM (`C +3% / V -1%`) | `3–7 du` | `Spot >= R\$ 25`, `R/R >= 0,85` (déb. <= 54% larg.) | `TP 50%` máx. ou `D-1` | 161 | 62,1% | 0,96x | +R\$ 147,52 | 1,57 | 1,72 | 1,27 | -R\$ 5.056 | 1,06 |
| **`BT_LONG_STRADDLE_35DU`** | Long Straddle (`C ATM + P ATM`) | `28–46 du` | `Spot >= R\$ 25`, EMA20/50 alinhadas, `IVR>=50` ou `VRP>=+2` | `TP +50%` déb. ou `5 du` rest. | 81 | 56,8% | 1,45x | +R\$ 158,25 | **1,91** | **2,64** | **1,73** | -R\$ 3.861 | 1,06 |

*Nota sobre os Max DDs acima:* valores medidos pela curva diária agregada por `entry_date` ([equity_by_strategy_4y.png](file:///c:/Users/ryzen/Downloads/Antigravity/wdo%20win%20pair%20trading/data/reports/equity_by_strategy_4y.png)); na ordenação trade-a-trade do sumário original ([bt_battery_4y_summary.json](file:///c:/Users/ryzen/Downloads/Antigravity/wdo%20win%20pair%20trading/data/reports/bt_battery_4y_summary.json)), os DDs são ligeiramente maiores (`-R\$ 4.178`, `-R\$ 8.132`, `-R\$ 6.105`, `-R\$ 4.810`) devido à sequência intradiária na mesma data.

### Diagnóstico Transparente do Caso `BOVA11` na `BT_BULL_CALL_ATM_5DU`
No heatmap por ativo, `BOVA11` teve ótimo desempenho em 3 setups (`ITM 15du` +R\$ 3.109 / WR 100%, `Bear Put 5du` +R\$ 4.901 / PF 9,11, `Straddle 35du` +R\$ 2.380 / PF 1,61), mas perdeu **`-R\$ 5.869,86` (`WR 26,9%`, `PF 0,57`, `n=26`)** na `Trava Alta ATM 5du`.
- **Verificação anti-*hindsight bias*:** analisando os períodos separadamente, já no **Treino (`2023–2024`)** o `BOVA11` na `ATM 5du` havia perdido **`-R\$ 5.906,65` (`n=18`, `WR 22,2%`, `PF 0,44`)**; em `2025` ficou praticamente zerado (`+R\$ 654,06`, `n=7`) e em `2026` teve `-R\$ 617,27` (`n=1`).
- **Motivo estrutural:** por ser um ETF diversificado (cesta do Ibovespa), `BOVA11` tem menor volatilidade idiossincrática de curto prazo do que ações individuais (`PETR4`, `VALE3`), dificultando que uma trava ATM de +4% exploda em apenas 5 dias úteis quando a vol já está comprimida.
- **Uso recomendável:** na prática operacional, evitar `BOVA11` especificamente em `BT_BULL_CALL_ATM_5DU` tem justificativa estrutural e já era evidente antes do OOS (melhora o `Ret/DD` da carteira com teto 6 de `9,41x` para `17,01x`, conforme mostrado abaixo).

---

## 4. Simulação de Carteira Real: Teto de Posições, Risco Alocado e Banca

No modo ilimitado, os sinais se concentram em semanas de rompimento/volatilidade e chegam a abrir **13 posições simultâneas (3 travas)** ou **17 simultâneas (4 setups)** — exigindo até **R\$ 17.000** apenas em risco alocado simultaneamente.

Rodamos em [bt_battery_portfolio_sim.py](file:///c:/Users/ryzen/Downloads/Antigravity/wdo%20win%20pair%20trading/research/bt_battery_portfolio_sim.py) uma **simulação causal dia a dia** nos 45 meses (`2023-03` a `2026-11`) impondo tetos reais de caixa e **prioridade causal sem *look-ahead***:
- **Prioridade de setup:** `BT_BULL_CALL_ITM_15DU` (1) → `BT_LONG_STRADDLE_35DU` (2) → `BT_BEAR_PUT_ITM_5DU` (3) → `BT_BULL_CALL_ATM_5DU` (4).
- **Desempate por liquidez B3:** `PETR4 > VALE3 > ITUB4 > BBAS3 > BOVA11 > ABEV3 > B3SA3 > BBDC4 > CSAN3 > MGLU3`.
- **Premissa conservadora de ocupação do slot:** operações `TP50`/`TP50_SL50` ocupam slot até `expiry` (`entry_date <= d < expiry`), e `TIME_5DU` até `max(entry+1d, expiry-7d)`. Na vida real, saídas antecipadas por TP/SL liberam margem ainda mais rápido.

### Comparativo Completo dos 8 Cenários (`NET_REAL` & `NET_STRESS`)

| Cenário | Trades (% pegos) | Média / mês | Pico Simult. (R\$) | WR | PF Real | PF Stress | PnL 4A Real | PnL 4A Stress | Max DD (R\$) | Ret / DD | Sharpe Anual | CAGR | OOS 25+26 PF |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`SPREADS_UNLIMITED`** *(Banca ref. R\$ 22k)* | 427 (100%) | 9,5 | R\$ 13.000 | 57,6% | 1,53 | 1,22 | +R\$ 69.475 | +R\$ 31.597 | -R\$ 7.644 | 9,09x | 2,00 | 46,23% | 1,87 |
| **`SPREADS_CAP5`** *(máx 5 · 2/ativo · R\$ 15k)* | 379 (88,8%) | 8,4 | **R\$ 5.000** | 56,5% | 1,47 | 1,17 | +R\$ 55.119 | +R\$ 21.573 | -R\$ 6.624 | 8,32x | 1,82 | 50,87% | 1,76 |
| **`SPREADS_CAP6`** *(máx 6 · 2/ativo · R\$ 15k)* | 404 (94,6%) | 9,0 | **R\$ 6.000** | 56,7% | 1,47 | 1,17 | +R\$ 58.957 | +R\$ 23.443 | -R\$ 7.336 | 8,04x | 1,80 | 53,03% | 1,75 |
| **`SPREADS_CAP6_NO_BOVA_ATM`** *(R\$ 15k)* | 383 (95,5%) | 8,5 | **R\$ 6.000** | 58,7% | 1,59 | 1,26 | +R\$ 66.716 | +R\$ 31.941 | **-R\$ 3.442** | **19,38x** | **2,14** | 57,15% | 1,80 |
| **`ALL4_UNLIMITED`** *(Banca ref. R\$ 25k)* | 508 (100%) | 11,3 | R\$ 17.000 | 57,5% | 1,57 | 1,27 | +R\$ 82.294 | +R\$ 42.421 | -R\$ 7.333 | 11,22x | 1,98 | 47,47% | 1,94 |
| **`ALL4_CAP6`** *(máx 6 · 2/ativo · R\$ 15k)* | 383 (75,4%) | 8,5 | **R\$ 6.000** | 58,0% | **1,57** | **1,27** | +R\$ 63.972 | +R\$ 33.000 | -R\$ 6.797 | 9,41x | **2,07** | **55,73%** | **1,99** |
| **`ALL4_CAP6_NO_BOVA_ATM`** *(R\$ 15k)* | 362 (75,1%) | 8,0 | **R\$ 6.000** | **59,7%** | **1,69** | **1,36** | +R\$ 70.004 | +R\$ 39.919 | **-R\$ 4.115** | **17,01x** | **2,40** | **58,82%** | **2,02** |
| **`ALL4_CAP6_COMPOUND_5PCT`** *(Banca R\$ 20k)* | 383 (75,4%) | 8,5 | R\$ 15.000* | 58,0% | **1,60** | **1,34** | **+R\$ 135.000** | +R\$ 52.938 | -R\$ 11.473 | **11,77x** | 1,80 | **72,64%** | **2,00** |

*\*Na simulação de juros compostos, o risco por operação começa em R\$ 1.000 (5% de R\$ 20.000) e escala até o teto de R\$ 2.500/op quando a banca passa de R\$ 50.000, mantendo no máximo 6 posições simultâneas (pico nominal R\$ 15.000 sobre banca superior a R\$ 50.000, sempre <= 30% do patrimônio total).*

### Descobertas-Chave da Simulação com Teto
1. **No modelo de 3 Travas (`SPREADS_CAP6`):** o teto 6 executa **94,6% de todos os sinais** (apenas 23 trades pulados em 4 anos!), corta o risco de pico em **53,8%** (de R\$ 13.000 para R\$ 6.000) e reduz a banca necessária de R\$ 22.000 para R\$ 15.000, elevando o **CAGR de 46,23% para 53,03%**.
2. **No modelo Completo de 4 Setups (`ALL4_CAP6`):** o teto 6 filtra justamente o excesso de concentração nas semanas de `Straddle` + `Travas`, executa 383 trades (~**8,5/mês**), **reduz o risco máximo em 64,7%** (R\$ 17.000 → R\$ 6.000), preserva o `PF` exato de **1,57** (`Stress 1,27`), **aumenta o Sharpe de 1,98 para 2,07** e **aumenta o OOS `PF 2025+2026` de 1,94 para 1,99**!
3. **Efeito dos Juros Compostos (`ALL4_CAP6_COMPOUND_5PCT`):** partindo de **R\$ 20.000** com `5%/trade` (teto R\$ 2.500/op), o drawdown máximo em relação ao pico da banca foi de **-29,86%**, levando o patrimônio final para **R\$ 155.000** (`+675%` em 45 meses, **CAGR 72,64%**, lucro líquido de **+R\$ 52.938** mesmo no cenário `NET_STRESS`).

![Simulação de Teto Operacional e Banca Real](../data/reports/portfolio_cap_simulation_4y.png)

---

## 5. Curvas de Capital por Estratégia e Ativo

![Curvas de Capital por Estratégia](../data/reports/equity_by_strategy_4y.png)

![Curvas de Capital por Ativo](../data/reports/equity_by_asset_4y.png)

![Matriz Ativo x Setup Validado](../data/reports/heatmap_asset_x_strategy_4y.png)

**Resumo da Matriz por Ativo (`Top 5 >= R\$ 25`):**
- **`PETR4`:** `+R\$ 22.120` (`n=125`, `PF 1,55`, `Stress 1,28`) — melhor ativo na `Trava Alta ATM 5du` (`+R\$ 15.587`, `PF 1,78`) e forte em `Straddle 35du` (`+R\$ 4.433`, `PF 2,99`).
- **`ITUB4`:** `+R\$ 18.284` (`n=121`, `PF 1,58`, `Stress 1,25`) — único ativo positivo nos **4 setups** com destaque para `Bear Put ITM 5du` (`+R\$ 8.225`, `PF 1,53`) e `Straddle 35du` (`+R\$ 5.950`, `PF 3,73`).
- **`VALE3`:** `+R\$ 16.497` (`n=88`, `PF 1,61`, `Stress 1,39`, menor DD do quarteto `-R\$ 2.877`) — máquina em setups de `5 du` (`ATM 5du` `+R\$ 13.993`, `Bear Put 5du` `+R\$ 5.323`), fraca nos de vol longa (`ITM 15du` `-R\$ 2.196`, `Straddle 35du` `-R\$ 623`).
- **`BBAS3`:** `+R\$ 15.358` (`n=61`, **`PF 2,10`**, **`Stress 1,62`**, **`OOS PF 3,01`**) — excelente enquanto operar com ticket `>= R\$ 25`.
- **`BOVA11`:** `+R\$ 4.520` (`n=65`, `PF 1,25`, `OOS PF 2,60`) — muito forte na `Bear Put 5du` (`PF 9,11`), `ITM 15du` (`WR 100%`) e `Straddle 35du` (`PF 1,61`), negativo na `ATM 5du` (`-R\$ 5.870`).

---

## 6. Manual Prático de Operação Diária (`walls.css-pro.com.br`)

### Rotina no Painel (`Radar Opções`)
1. Abra [walls.css-pro.com.br](https://walls.css-pro.com.br/) na aba **`Radar Opções`** entre **10:30 e 16:45 BRT** (ou após as 18:00 para planejar o dia seguinte em modo EOD, lembrando que execuções reais exigem book vivo).
2. No **Screener Top 10**, observe as colunas `Spot`, `IV / VRP / IVR` e `Setup Validado 4A`:
   - Os ativos já vêm ordenados por **quantidade de setups `ATIVO`s no vencimento selecionado**.
   - Se o setup estiver como **`Outro Venc.`** (`OTHER_DTE`), clique no botão **`Abrir venc. DD/MM`** dentro do card do setup na seção **Setups Validados em Backtest** para pular exatamente para o vencimento compatível (`12–18 du`, `3–7 du` ou `28–46 du`).
3. Confira o **checklist de critérios** (todos verdes) e verifique no book da corretora que o **spread bid-ask** permite executar sem pagar acima de `~1,5%` do prêmio por ponta.
4. Respeite a regra de prioridade caso haja mais de 1 sinal no mesmo pregão:
   - **Ordem dos setups:** `Trava Alta ITM 15du` → `Straddle 35du` → `Trava Baixa ITM 5du` → `Trava Alta ATM 5du`.
   - **Ordem dos ativos:** `PETR4` / `VALE3` / `ITUB4` / `BBAS3` / `BOVA11` (evitando `BOVA11` na `ATM 5du`).
   - **Teto estrito:** nunca ultrapassar **6 operações abertas simultâneas** nem **2 operações no mesmo ativo**.

### Dimensionamento por Tamanho de Banca

| Banca Dedicada | Risco por Operação (`5%`) | Risco Máx. Simultâneo (`6 ops = 30%`) | Modelo Recomendado | Expectativa Mensal Histórica (NET_REAL) |
|---:|---:|---:|---|---:|
| **R\$ 5.000** | R\$ 250 | R\$ 1.500 | 3 Travas (`Cap 6`) | ~R\$ 370 – R\$ 420 / mês |
| **R\$ 10.000** | R\$ 500 | R\$ 3.000 | 3 Travas ou 4 Setups (`Cap 6`) | ~R\$ 740 – R\$ 835 / mês |
| **R\$ 15.000** | R\$ 750 – R\$ 1.000 | R\$ 4.500 – R\$ 6.000 | 4 Setups (`Cap 6`) | ~R\$ 1.050 – R\$ 1.420 / mês |
| **R\$ 20.000+** | R\$ 1.000 *(ou 5% comp., teto R\$ 2,5k)* | R\$ 6.000 *(ou 30% do saldo)* | 4 Setups (`Cap 6` Compostos) | ~R\$ 1.420 início → escala com banca |

### Gestão de Saída (Disciplina Mecânica)
- **Trava Alta ITM 15du & Trava Baixa ITM 5du:** coloque ordem apregoada ou alarme para encerrar em **+50% do lucro máximo** (`0,50 × (Largura - Débito)`). Se não bater até o penúltimo pregão, zere em **`D-1`** para não carregar risco de exercício/pinagem.
- **Trava Alta ATM 5du:** saída em **+50% do lucro máximo** ou **Stop em -50% do débito pago** (ou `D-1`).
- **Long Straddle 35du:** saída em **+50% do débito pago** ou encerramento obrigatório quando faltarem **5 dias úteis para o vencimento** (`TIME_5DU`).

---

## 7. Registro de Caminhos Mortos (Nunca Reintroduzir)

| Ideia Testada | Resultado Observado | Motivo do Descarte Definitivo |
|---|---|---|
| **Travas a Crédito (`Bull Put` / `Bear Call`)** | `0` aprovados no WF; `PF líquido 0,41–0,87` em todos DTEs | Prêmio curto não paga slippage de 2 pernas + cauda de perda cheia |
| **Travas em ações `< R\$ 25` (`BBDC4`, `MGLU3`, `ABEV3`, `B3SA3`, `CSAN3`)** | `PF líquido 0,76–0,87`; `Stress PF 0,43–0,53` | Largura de `~R\$ 0,50` torna slippage de `R\$ 0,01–0,02/perna` letal |
| **Recalibração direcional `b3` do radar geral** | OOS Mensal `PF` caiu de `0,93` para `0,56` | Overfitting em `PETR4`; `legacy_nse` + camada `validated_setups` venceu |
| **Veto rígido por Walls/OI sobre setups validados** | `2026 PF` caiu de `2,41` (`+R\$ 9.636`) para `1,54` (`+R\$ 3.694`) | Bloqueia os 5 rompimentos mais lucrativos (`WR 100%` contra o OI) |
| **Carregar travas compradas/straddles até `D-1`** | Inferior a `TP50` e `TIME_5DU` em praticamente toda a grade | Degeneração exponencial de Theta e risco de Gamma nos últimos 5 du |
| **Incluir `SMAL11` no Top 10 de opções** | Zero contratos `SMAL*` disponíveis no MT5 XP | Substituído por `CSAN3` (844 contratos ativos) |
