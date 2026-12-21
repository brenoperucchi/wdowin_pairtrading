---
name: b3-options-research-ops
description: Metodologia quantitativa, arquitetura B3/MT5, regras de higiene COTAHIST/OI e protocolo de validação Walk-Forward do Radar de Opções B3 (Top 10 ativos, 4 setups validados e simulação de teto). Use ao manter o Radar Opções, atualizar caches IV/OI ou pesquisar novas estratégias de opções B3.
---

# B3 Options Research & Operations (`Radar Opções`)

Skill operacional que preserva toda a engenharia, os bugs resolvidos e o protocolo causal construídos entre a adaptação de `85599/options-strategy-radar` para a B3 e o modelo validado em 4 anos (`23.620` trades `COTAHIST`, `2023–2026`).

---

## 1. Propósito & Quando Usar

Ative esta skill sempre que for:
- Manter ou evoluir o motor de opções B3 (`core/b3_options_strategy_radar.py`), seus endpoints ou a aba **`Radar Opções`** no painel (`walls.css-pro.com.br` / local).
- Atualizar a base de IV histórica (`data/b3_iv_history_60d.json`), Open Interest (`gex/data/Posi*.csv`) ou caches `COTAHIST` (`data/cotahist/battery_4y/`).
- Propor, testar ou validar novos setups, filtros de liquidez, regras de saída ou gestão de carteira para opções na B3.

Base completa de referência: `docs/b3_options_playbook_conhecimento.md`.

---

## 2. Mapa Arquitetural & Arquivos-Chave

| Camada | Caminho | Responsabilidade |
|---|---|---|
| **Motor B3 & Setups** | `core/b3_options_strategy_radar.py` | `B3OptionsStrategyRadar` / `b3_options_strategy_radar_singleton`: BS 252du + Selic (`0.1475`), fallback 3 níveis (`MT5_LIVE → MT5_EOD → B3_EOD_FALLBACK`), 12 estratégias + 5 `validated_setups` + Top 10 screener. |
| **Diário Zero-Repintura** | `core/b3_options_journal.py`, `data/b3_options_radar_journal.json` | Registro causal (`AUTO_RADAR`, `REAL`, `PAPER`) com congelamento de book na entrada e MTM conservador (venda no `bid`, compra no `ask`, status `BOOK_OK` / `EOD_REF` / `SEM_BOOK`). |
| **API FastAPI** | `server.py` | `GET /api/options-strategy-radar/analyze` e `GET /api/options-strategy-radar/screener` (porta `8080`). |
| **Proxy Público** | `scripts/painel_publico.py` | Expõe rotas seguras em `5199` (`walls.css-pro.com.br`), TTL 45s (`analyze`) / 180s (`screener`), sanitizando `force` via `_safe_query`. |
| **Frontend UI** | `regime-dashboard/src/components/OptionsStrategyRadarPanel.jsx` | Painel **Radar Opções** (Screener Top 10, Diagnóstico, **Setups Validados 4A**, 12 Cards + Payoff Canvas, OI espelhado, Paper Positions). |
| **Build Público** | `regime-dashboard/build-publico.mjs` | Gera `dist-publico/` com `VITE_MANUAL_ONLY="1"` para o túnel público. |
| **Dados Live/Cache** | `gex/data/Posi*.csv`, `data/b3_iv_history_60d.json` | OI oficial B3 (`Total de posições`, coberto/descoberto) + histórico causal 60d de IV ATM. |
| **Pesquisa 4 Anos** | `research/bt_battery_data.py`, `research/bt_battery_4y_b3.py`, `research/bt_battery_analyze.py` | Extração `COTAHIST A2023–A2026`, simulação de `23.620` trades (3 regimes de custo) e análise Walk-Forward + bootstrap. |
| **Curvas & Carteira** | `research/plot_battery_4y_equity_curves.py`, `research/bt_battery_portfolio_sim.py` | Curvas por estratégia/ativo, heatmap e simulação causal de teto (5/6 ops simultâneas) e juros compostos. |
| **Estudo TERF (`PETR4`)** | `research/bt_terf_petr4_4y.py`, `data/reports/bt_terf_petr4_4y_*` | Backtest causal 4A (`2023–2026`) do Collar Calendário (`+1 PETR4 + 1 Put Longa ~165d - 1 Call Curta ~35d`) com proventos reconstruídos via `PREEXE` e benchmark Selic/CDI, B&H e Covered Call. |
| **Testes** | `tests/test_b3_options_strategy_radar.py` | Suíte unitária (BS, vencimentos com feriado, fallback EOD, screener, setups validados). |

---

## 3. Como Chegamos Até Aqui (Timeline de Decisões Provadas)

1. **Adaptação B3 & Top 10:** troca de 365d para **252 du** (`np.busday_count`), **Selic 14,75%**, regra de vencimento mensal com antecipação de feriado (`is_monthly_expiry`) e universo `DEFAULT_SYMBOLS` = `PETR4`, `VALE3`, `BOVA11`, `BBAS3`, `BBDC4`, `ITUB4`, `B3SA3`, `MGLU3`, `ABEV3`, `CSAN3` (`SMAL11` excluído após constatar 0 opções `SMAL*` no MT5 XP).
2. **Deploy Seguro no Painel Público:** integração no `App.jsx` (`isManual` + `!isManual`), cache em `painel_publico.py` sem expor rotas privadas ou `force=1`, mantendo `cloudflared.exe` e `keep_dashboards_alive.py` intactos.
3. **Teste de Calibração Direcional (`KEEP_BASE`):** tentativa de recalibrar `dir_score` para B3 (`scoring_mode="b3"`) gerou overfitting em `PETR4` e degradou o PF OOS mensal (`VALE3 + BBAS3`) de `0,93` para `0,56`. **Decisão:** manter `scoring_mode="legacy_nse"` no score geral e criar uma camada ortogonal baseada apenas em setups validados em 4 anos.
4. **Bateria Completa 4 Anos (`23.620` trades `COTAHIST` + `13.441` trades OTM):** descobrimos 5 leis estruturais (`ticket >= R$ 25`, crédito = 0 aprovados, `TP50`/`TIME_5DU` > `D-1`, Walls apenas referência, ortogonalidade) e aprovamos **4 setups Walk-Forward (`2023–24 → 2025 → 2026`, `4/4` anos positivos, `boot_p = 0,0005` combinados)**, posteriormente ampliados para **5 setups** com a inclusão de **`BT_BULL_CALL_OTM_15_35DU`** (`bull_call_otm_near` ~`+2%` OTM, `13–45 du`, `Ticket >= R$ 25`, `VRP >= +3 & IVR >= 50%`, `TP +100% / SL -50%`, `4/4` anos positivos, `PF 4A 2,47`, `OOS 2,64`, `Stress 2,14`, `boot_p = 0,0005`).
5. **Simulação de Carteira Real com Teto:** teto de **6 posições simultâneas (máx. 2/ativo)** derrubou o risco aberto máximo de `R$ 17.000` para `R$ 6.000 (-64,7%)` (`CAGR 55,73%` fixo; `72,64%` em compostos `5%` com banca de `R$ 20k`). Na verificação incremental com **`BT_BULL_CALL_OTM_15_35DU`**, o Sharpe subiu de `2,40 -> 2,54` (`PF 1,69 -> 1,71`, `Stress 1,36 -> 1,37`, `CAGR 49,4% -> 50,8%`) em lote fixo e `2,07 -> 2,09` (`PF 1,70 -> 1,76`, `Stress 1,42 -> 1,49`, `CAGR 77,9% -> 79,8%`) em compostos `5%`. Ao estender **`BT_LONG_STRADDLE_35DU`** para a janela **`19–46 du`** (`DTE_21 + DTE_35`, `n=122`, `WR 59,8%`, `PF 4A 2,15`, `OOS 2,85`, `Stress 2,58`), o Sharpe Cap-6 subiu de `2,54 -> 2,73` (`PF 1,71 -> 1,81`, `Stress 1,37 -> 1,46`, `DD -20,6% -> -17,2%`, `CAGR 50,8% -> 55,2%`) em lote fixo e `2,09 -> 2,19` (`PF 1,76 -> 1,83`, `Stress 1,49 -> 1,58`, `DD -19,0% -> -16,5%`, `CAGR 79,8% -> 87,0%`) em compostos `5%`.

---

## 4. Invariantes e Regras de Higiene de Dados B3 (Nunca Violar)

1. **Ticks After-Hours no MT5:** fora do pregão `symbol_info_tick` pode retornar `0.0` ou tick velho; sempre validar horário BRT e data do tick antes de aceitar preço vivo, caindo para `TIMEFRAME_D1`.
2. **Coluna OI nos CSVs da B3:** `Contratos em aberto` vem com `"-"`; ler `Total de posições`, `Quantidade coberta` e `Quantidade descoberta` (`skiprows=2`, `latin1`, `sep=";"`).
3. **Spot Nominal vs Ajustado:** `COTAHIST` traz preços **nominais** que casam com o `PREEXE` (strike) corrigido por proventos. Nunca comparar histórico ajustado do MT5 contra strikes nominais sem ajuste de compatibilidade.
4. **Filtro `ESPECI` no `COTAHIST`:** usar exatamente `PN` (`PETR4`, `BBDC4`, `ITUB4`), `CI` (`BOVA11`) e `ON` (`VALE3`, `BBAS3`, `B3SA3`, `MGLU3`, `ABEV3`, `CSAN3`).
5. **Splits Causais:** sempre rodar `detect_splits_and_build_adj_closes` nos backtests e bloquear trades que cruzem datas de split/grupamento (`BBAS3 2024-04-16`, `MGLU3 2024-05-27/2026-10-26`, `CSAN3 2026-10-26`).
6. **Look-ahead de IV Rank e OI:** `iv_rank60` e `Posi*.csv` em `t` devem usar estritamente observações com `data < entry_date`.
7. **Padrão Visual UI e Serviços:** qualquer alteração em `regime-dashboard/` deve obedecer estritamente `.agent/rules/magic-walls-design.md` (Ink Azul fosco, sem emojis/gradientes/blur/glow, pesos `400/500/600`) e rodar `node build-publico.mjs` ao final. **Nunca** matar `cloudflared.exe` nem `keep_dashboards_alive.py`.
8. **Liquidez Real vs. Séries Semanais (`W1–W4`) e Book 2 Pontas:** cadastro no catálogo MT5 (`b3_options_catalog_cache.json`) **não** garante liquidez; séries semanais longas (`20–45 du`, ex.: `VALEA558W3`, `PETRA411W3`) costumam ter `bid = ask = last = 0` e geram `SEM BOOK 2P` / `Sem cot.` no diário. Nos setups validados com liquidez real (`qty >= 1000` ou `totneg >= 3`), operações de `5 du` são `~77–78%` semanais, enquanto o **`BT_LONG_STRADDLE_35DU` (`19–46 du`) é `90,2%` mensal**. Nunca registrar `AUTO_RADAR` ou `PAPER` em `BS_THEORETICAL` ou série semanal sem `BOOK_OK` nas duas pontas; em prazos `>= 19 du`, priorizar sempre vencimento mensal (`is_monthly_expiry`), aceitando semanal apenas com book vivo em `CE` e `PE` (ex.: `ITUB4 W3`). Limpar registros `MANUAL` legados salvos apenas no `localStorage` (`mw_options_radar_paper_v1`) quando apontarem para séries `W*` sem cotação.
9. **Backtests com Ação + Opção Longa (`COTAHIST` Nominal):**
   - **Proventos exatos via `PREEXE`:** reconstruir ex-dividendos/JCP pelas quedas de strike do mesmo `ticker` em pregões consecutivos (`gap == 1`, `d_strike < -0,005`, `n_tickers >= 5`; em `PETR4 2023–2026`, `18` eventos = `R$ 21,11/ação`), creditando em caixa na data ex e ajustando pelo mesmo valor o `strike` de opções que não negociaram no dia antes de calcular BS ou valor intrínseco.
   - **Liquidez da perna longa (`120–220d`):** mesmo em `PETR4` (put longa negociada em `965/985` pregões), o mesmo ticker negocia em mediana apenas `3` pregões na janela (`55,3%` das saídas em 35d exigem BS fallback). Sempre separar saída antecipada (com haircut explícito de liquidez/BS) de carrego até o vencimento da longa (`100%` liquidação intrínseca real, `0%` BS).
   - **Benchmarks obrigatórios:** comparar estratégias que imobilizam 100% do capital contra curva diária histórica da **Selic/CDI** (`252 du`), **Buy & Hold com reinvestimento de dividendos**, **Lançamento Coberto puro** e sensibilidade a **IR de `15%` sobre proventos**.

---

## 5. Protocolo Obrigatório para Novos Estudos de Opções

Siga o fluxo **`Propose → Simulate → Walk-Forward → Cap Stress → Adopt/Reject`**:
1. **Propose:** defina hipótese única (estrutura, janela DTE, regra de entrada causal e regra de saída ativa) e confira a tabela de Caminhos Mortos (Seção 7) antes de codar.
2. **Simulate:** teste sobre `COTAHIST` nominal com liquidez mínima (`qty >= 1000` ou `totneg >= 3`, largura `>= max(0.40, 2% spot)`) e calcule `GROSS`, `NET_REAL` (`max(0.01, 1.5%)` + `0.06%`) e `NET_STRESS` (`max(0.02, 2.5%)` + `0.06%`).
3. **Walk-Forward:** aprovação exige `passed_wf == True` (`Treino 23–24 PF >= 1,20`, `Validação 25 PF >= 1,05`, `OOS 26 PF >= 1,05`, `OOS 25+26 PF >= 1,10`), `oos2y_stress_pf >= 1,02`, `oos2y_boot_p < 0,05` e consistência anual (`>= 3/4` anos positivos).
4. **Cap Stress:** rode em `research/bt_battery_portfolio_sim.py` com teto de **6 posições simultâneas (2/ativo)** e prioridade causal; confirme que o novo setup **eleva ou preserva** `Sharpe`, `Ret/DD` e `PF Stress` sem inflar o drawdown.
5. **Adopt / Reject:** só integre em `_evaluate_validated_setups_4y` de `core/b3_options_strategy_radar.py` após passar nos 4 gates acima; caso contrário, registre `KEEP_BASE` e anote nos Caminhos Mortos.

---

## 6. Comandos Prontos de Manutenção e Verificação (PowerShell 5.1)

```powershell
# 1. Atualizar histórico causal de 60d de IV (quando necessário)
.\.venv\Scripts\python.exe research\seed_iv_history_60d.py

# 2. Re-rodar bateria de 4 anos no COTAHIST (23.620 trades)
.\.venv\Scripts\python.exe research\bt_battery_4y_b3.py

# 3. Rodar análise Walk-Forward + bootstrap + teste OI 2026
.\.venv\Scripts\python.exe research\bt_battery_analyze.py

# 4. Gerar curvas por estratégia, ativo e heatmap
.\.venv\Scripts\python.exe research\plot_battery_4y_equity_curves.py

# 5. Rodar simulação causal com teto operacional (Cap 5/6) e banca real
.\.venv\Scripts\python.exe research\bt_battery_portfolio_sim.py

# 6. Rodar testes unitários do motor B3 (sempre após editar core/ ou server.py)
.\.venv\Scripts\python.exe -m unittest tests\test_b3_options_strategy_radar.py -v

# 7. Build público do painel após editar regime-dashboard/src/
cd regime-dashboard; node build-publico.mjs; cd ..
```

---

## 7. Registro de Caminhos Mortos (`hurt`)

Rejeite imediatamente propostas baseadas em qualquer um destes padrões já reprovados nos dados reais:
- **Travas a crédito em ações B3 (`bull_put_credit`, `bear_call_credit`):** `0` setups aprovados no Walk-Forward (`PF líquido 0,41–0,87`).
- **Travas sistemáticas em ações `< R$ 25` (`BBDC4`, `MGLU3`, `ABEV3`, `B3SA3`, `CSAN3`):** largura `~R$ 0,50` não absorve slippage de 2 pernas (`PF líquido 0,76–0,87`, `Stress 0,43–0,53`).
- **Recalibrar pesos direcionais do radar geral (`scoring_mode="b3"`):** gera overfitting e piora Out-of-Sample.
- **Usar Walls/OI como veto rígido contra sinais validados:** corta rompimentos de máxima lucratividade (`PF 2,41 → 1,54` em 2026).
- **Carregar travas compradas/straddles até `D-1`:** perde sistematicamente para `TP 50%` e `TIME_5DU`.
- **`SMAL11` no universo MT5:** ativo existe à vista, porém sem grade de opções `SMAL*` no MT5 XP.
- **`Bear Put OTM` sistemática isolada (`bear_put_otm_near/mid/deep`, estilo hedge EverHedge BOVA11):** expectativa negativa como sinal automático de compra (`PF NET_REAL 0,48–0,82` em `HIGH_PX`; `BOVA11 DTE_35 PF 0,37`), aprovando `0` setups no Walk-Forward. Manter apenas para uso manual/hedge no Simulador de Montagem.
- **`Long Iron Butterfly` 4 pernas (`Gradiente Linear`, compra ATM + venda asas OTM):** dominada pelo **`Long Straddle` 2 pernas** em `NET_REAL` e `NET_STRESS` devido ao slippage adicional nas duas asas OTM. Manter a janela expandida `19–46 du` apenas no Straddle 2 pernas.
- **TERF (`Collar Calendário` EverHedge em `PETR4`, `+1 ação + 1 Put Longa ~165d - 1 Call Curta ~35d`):**
  - *Giro mensal (`TERF_M1_EXP` / `TERF_M1_TP4`, sair de tudo em `~35d`):* **reprovada (`hurt`)** — `+59,5% NET_REAL` / `+34,0% NET_STRESS` vs `+62,4% CDI` (`2023–2026`); o spread de entrar e girar mensalmente uma Put longa ilíquida corrói o prêmio (os "12% ao mês" citados em material educacional são apenas o teto pontual do lançamento coberto isolado).
  - *Carrego até o vencimento da Put com rolagem da Call (`TERF_M2_ROLL`, ~6m):* **não é setup de alfa para o Radar** (`Sharpe vs CDI 0,18–0,27`, `+72,8%` a `+81,9%` em 4A, ou `+58,95%` com IR `15%` em proventos), funcionando apenas como **hedge patrimonial defensivo** (`Max DD -12,2%` vs `-32,1% B&H` e `+0,42%` no tombo de `-32,05%` de `PETR4` em out–nov/2026).
- *(Nota diagnóstica de ativo × setup)*: `BOVA11` especificamente em `BT_BULL_CALL_ATM_5DU` apresentou `PF 0,44` já no treino `2023–24` e `0,57` nos 4 anos (`-R$ 5.870`).
