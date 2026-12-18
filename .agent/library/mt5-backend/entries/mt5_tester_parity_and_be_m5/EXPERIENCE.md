# Paridade MT5 Strategy Tester (BE M5, Perna 2 Limit, Model=1, b.real_volume)

- id: `mt5_tester_parity_and_be_m5`
- domain: `mt5-backend`
- tags: mt5, paridade, be-m5, limit, real-volume
- verdict: `helped`

## What each edit did
- component: mt5/Include/MagicWalls_GEX_NWE_Core.mqh + MagicWalls_WDO_GEX_NWE_Core.mqh
  change: Removeu BE Intrabar exclusivo !MQL_TESTER e converteu Perna 2 SmartGrid para ordem LIMIT nativa
  observed: Paridade Live=BT restaurada (+R$ 2.348/ano recuperados nos 6 elite; adesao 10d alinhada)
  verdict: helped
- component: mt5/Include/MagicWalls_MT5Flow_Lib.mqh
  change: Adicionou need_flow=false (VWAP via b.real_volume), ReplayTodayClosedBars e guarda Stop Diario
  observed: C4_WIN (+4754, 4.08x) e C5_WDO (+2890, 4.70x) com zero CopyTicksRange na Real
  verdict: helped

## Transferable lesson
- **cue**: Ao validar EAs Magic Walls no MT5 Strategy Tester ou implementar gestao de BE/VWAP/Grid em MQL5
- **lesson**: Usar Model=1 (1m OHLC) em WIN$N/WDO$N (nunca Model=4), manter BE 100% no fechamento M5 sem branch !MQL_TESTER, executar Perna 2 como ordem LIMIT nativa e usar need_flow=false (b.real_volume na VWAP) em EAs sem fluxo 80/20
- **evidence**: Auditoria MT5 2026 (239 pregoes, 27 EAs): BE Intrabar Live-only custou -R$ 2.348/ano; Perna 2 a mercado gerou +R$ 13.713 fantasma; C4_WIN (+4754) e C5_WDO (+2890) validados 100% com b.real_volume
- **confidence**: high
- **scope**: workspace_fact
