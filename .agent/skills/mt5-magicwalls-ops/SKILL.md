---
name: mt5-magicwalls-ops
description: >-
  Runbook operacional e invariantes de paridade MT5 para o sistema Magic Walls (EAs MQL5,
  Strategy Tester offline, Fluxo 80/20 vs Sem-Fluxo, Monitor Live e perfis Real 2004051 vs
  Demo 62033102). Ative ao editar arquivos em mt5/, validar estratégias no Strategy Tester
  ou gerar/sincronizar perfis nos terminais MT5.
---

# Magic Walls — Operações MT5, Paridade & Deploy Seguro

## 1. Mapa Fixo de Terminais & Separação Real vs Demo
- **REAL `2004051` (`XPMT5-PRD`)**: hash `FB9A56D617EDDDFE29EE54EBEFFE96C1` (`C:\Program Files\MetaTrader 5 Terminal`) → recebe **apenas `MagicWalls_9_Real`** (100% Sem-Fluxo 80/20, sem `WDO-07`, zero `CopyTicksRange`, zero SmartGrid).
- **DEMO `62033102` (`XPMT5-DEMO`)**: hash `84C7E99445FB5608A3EF549AD3602AC1` (`C:\Program Files\MetaTrader 5 Terminal - milhao`) → recebe **apenas `MagicWalls_13_Demo`** (13 robôs Master, sem `WDO-07` e `T1`, mantendo `C8`, incluindo Fluxo 80/20 e Painel).
- **Tester Offline Isolado**: hash `5DAC0E7DCAAAECC3D89822F8044C30A4` (`C:\Program Files\MetaTrader 5 Terminal - milhao - Copia\terminal64.exe`).
- **Compilador**: `C:\Program Files\MetaTrader 5 Terminal\metaeditor64.exe` (usar `/inc:"...\MQL5"` quando compilar no Tester isolado).
- **Proibições absolutas**:
  - **NUNCA** matar ou reiniciar terminais MT5 abertos pelo usuário.
  - **NUNCA** rodar 2 instâncias do Strategy Tester simultaneamente no mesmo terminal offline (executar sempre em fila sequencial).
  - **NUNCA** deixar perfis antigos/órfãos acumulando nos terminais; manter apenas o perfil ativo de cada conta.

## 2. Protocolo de Backtest Honesto & Alinhamento Python × MT5
1. **Usar `Model=1` (`1 Minute OHLC`) em `WIN$N` / `WDO$N`**, nunca `Model=4` (ticks reais falham em contratos sintéticos contínuos na XPMT5-DEMO).
2. **Fluxo 80/20 no Tester vs Live**: via `MagicWalls_MT5Flow_Lib.mqh`, o Tester lê `(buy_vol, sell_vol)` causal da barra fechada em `Common\Files\magicwalls_flow_m5_{win|wdo}_history.csv`; o Live lê nativamente via `CopyTicksRange(TICK_FLAG_BUY/SELL)`.
3. **EAs Sem-Fluxo (`EST-04`, `WDO-07`, `WDO-10`, `C4-WIN`, `C5-WDO`)**: passar obrigatoriamente `need_flow = false` em `OnClosedBar` / `ReplayTodayClosedBars` para usar `b.real_volume` nativo na VWAP e **zero chamadas a `CopyTicksRange`**.
4. **Proibido promover apenas por backtest Python**: toda estratégia/filtro novo precisa passar 1-a-1 no Strategy Tester real do MT5 (custo líquido B3 via `parse_mt5_htm_trades(..., cost_mode="net")`) e ser auditada **mês a mês no OOS** (rejeitar falsos positivos que cortam lucro em meses OOS apenas por cortar um pico de DD).
5. **Paridade Live = Backtest**:
   - **Proibido** desvio `if(!MQLInfoInteger(MQL_TESTER))` em regras de gestão (ex.: BE de robôs M5 deve rodar **100% no fechamento da barra M5** no Live e no Tester).
   - Qualquer segunda perna de grid deve ser ordem `LIMIT` nativa no preço exato (nunca a mercado por toque intrabar).

## 3. Checklist de Segurança MQL5 (Todo EA Novo ou Editado)
- **Warmup mid-session**: chamar `ReplayTodayClosedBars(_Symbol, g_flow, need_flow)` no `OnInit()` quando `!MQL_TESTER` para reconstruir VWAP/ATR/NWE/Fluxo desde as 09:00 em reinícios no meio do pregão.
- **Stop Diário + Rate Limit**: usar `CMWLabExec` (respeita `MW_DAILY_STOP_GLOBAL` / `WIN` / `WDO` e trava `<= 6 ordens/60s`) e garantir faixa de magics `88000..88299` / `89000..89299` no Monitor.
- **Kill-Switch isolado**: EAs experimentais ou de alta frequência (ex.: `L3`) devem usar `SetKillScope("<TAG>")` para nunca paralisar o portfólio oficial.
- **Proteção contra reentrada fantasma**: manter `HasInFlightMarketOrderForSlot`, `IsPendingOrderType` e SL Guard nos Cores.
- **UX limpa**: `InpShowHud = false` por padrão nos EAs de WIN; ao iniciar nova fase de carteira, unificar `InpHistoryStartDate`, `valid_from` e versão do CSV de persistência no Monitor.
- **Compilação & Sync**: sempre rodar `python -u mt5/build_xp_profiles_11_8.py` (0 erros) e auditar os `.chr` gerados (`symbol`, `InpUseUcFilter`, `InpPortfolioMode`, `InpPairSymbol`) antes de concluir.
