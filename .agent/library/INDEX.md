# Workspace Experience Library (Harness²)

Persistent cross-session lessons distilled from verified executions (`helped | hurt | no_observed_effect | confounded`).

## Domains

| Domain | Entries | Index |
|---|---:|---|
| `dashboard-ui` | 2 | [dashboard-ui/INDEX.md](./dashboard-ui/INDEX.md) |
| `mt5-backend` | 2 | [mt5-backend/INDEX.md](./mt5-backend/INDEX.md) |
| `research-causal` | 4 | [research-causal/INDEX.md](./research-causal/INDEX.md) |
| `tooling-codegraph` | 1 | [tooling-codegraph/INDEX.md](./tooling-codegraph/INDEX.md) |

**Total entries**: 9

## Entries Summary

- **[dashboard-ui/awaiting_open_parity_contract](./dashboard-ui/entries/awaiting_open_parity_contract/EXPERIENCE.md)** (`helped`, `high`): Verificar imutabilidade de (dir, side_label) desde t e imutabilidade completa de title apos o fechamento de t+1 (awaiting_open -> open(t+1))
- **[dashboard-ui/three_vite_bundles_and_terminology](./dashboard-ui/entries/three_vite_bundles_and_terminology/EXPERIENCE.md)** (`helped`, `high`): Reconstruir os 3 bundles Vite (dist, dist-publico, dist-publico-5176), respeitar Ink Azul anti-slop e usar apenas Divergencia, FORTE/MEDIA/LEVE/MID e Janela Fluxo
- **[mt5-backend/mt5_single_thread_and_port_guard](./mt5-backend/entries/mt5_single_thread_and_port_guard/EXPERIENCE.md)** (`helped`, `high`): Executar server.py via C:\Python313\python.exe respeitando lock single-thread MT5 e nunca tocar na porta 5175
- **[mt5-backend/mt5_tester_parity_and_be_m5](./mt5-backend/entries/mt5_tester_parity_and_be_m5/EXPERIENCE.md)** (`helped`, `high`): Usar Model=1 (1m OHLC) em WIN$N/WDO$N (nunca Model=4), manter BE 100% no fechamento M5 sem branch !MQL_TESTER, executar Perna 2 como ordem LIMIT nativa e usar need_flow=false (b.real_volume na VWAP) em EAs sem fluxo 80/20
- **[research-causal/dead_ends_causal_research](./research-causal/entries/dead_ends_causal_research/EXPERIENCE.md)** (`hurt`, `high`): Rejeitar imediatamente features com lookahead, sinais M1 isolados, veto same_t<2 ou colunas exclusivas do Profit (Porte)
- **[research-causal/mt5_lab_2026_ablation_and_dead_ends](./research-causal/entries/mt5_lab_2026_ablation_and_dead_ends/EXPERIENCE.md)** (`hurt`, `high`): Validar 1-a-1 no MT5 Strategy Tester e auditar OOS mes a mes; descartar EST-14 (0/260 filtros), filtro abs_nwe_dist<=1.5 no EST-13 (cortou lucro em 5/5 meses OOS), Gamma POS/NEG binario nos antigos (0/13), divergencia como filtro generico (91% falha OOS) e PAINEL_WDO/T3_WDO/T2_WIN (quebraram no MT5)
- **[research-causal/tp_next_any_f15_structural_wall](./research-causal/entries/tp_next_any_f15_structural_wall/EXPERIENCE.md)** (`helped`, `high`): Preferir saida estrutural TP_NEXT_ANY_F15 com SL 1.0 ATR sobre alvos curtos sem ancora estrutural e validar vizinhanca 3x3x3
- **[research-causal/wyckoff80_delta20_mt5_pure](./research-causal/entries/wyckoff80_delta20_mt5_pure/EXPERIENCE.md)** (`helped`, `high`): Usar exclusivamente o fluxo 100% MT5 puro 80% Wyckoff + 20% Delta (sem Porte) validado no plato 90/10..60/40
- **[tooling-codegraph/codegraph_index_and_ranking](./tooling-codegraph/entries/codegraph_index_and_ranking/EXPERIENCE.md)** (`helped`, `high`): Usar codegraph_explore (com projectPath) ou codegraph impact/affected aproveitando codegraph.json (exclude de artefatos temporarios/builds, deprioritize de research/scripts/.agent/mt5 e extensoes .mq5/.mqh mapeadas para cpp)
