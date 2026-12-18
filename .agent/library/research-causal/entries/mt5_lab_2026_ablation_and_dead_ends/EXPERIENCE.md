# Ablacao MT5 2026: Aprovados 1-a-1 vs Caminhos Mortos e Falsos Positivos

- id: `mt5_lab_2026_ablation_and_dead_ends`
- domain: `research-causal`
- tags: mt5-parity, dead-ends, ultra-clean, painel-win, trend-hedge
- verdict: `hurt`

## What each edit did
- component: mt5/Experts/MagicWalls_Lab (15 EAs)
  change: Validacao 1-a-1 Python x MT5 Strategy Tester (224 pregoes, liquido B3)
  observed: Aprovados: EST04/07/WDO07/10 UC, PAINEL_WIN (8.94x), C4_WIN (4.60x), C5_WDO (5.12x), T3_WIN (3.85x), T1_WIN (W20 +1999), C8_WIN, C1_WIN; reprovados: PAINEL_WDO, T3_WDO, T2_WIN
  verdict: helped
- component: EST-14 + EST-13 abs_nwe_dist<=1.5
  change: Auditoria forense de 260 filtros e cortes mensais OOS
  observed: EST-14 0/260 com plato; EST-13 cortou +R$ 550 em 5/5 meses OOS (falso positivo de pico DD)
  verdict: hurt

## Transferable lesson
- **cue**: Ao pesquisar filtros estruturais ou novas estrategias WIN/WDO antes de portar para MQL5 ou promover a producao
- **lesson**: Validar 1-a-1 no MT5 Strategy Tester e auditar OOS mes a mes; descartar EST-14 (0/260 filtros), filtro abs_nwe_dist<=1.5 no EST-13 (cortou lucro em 5/5 meses OOS), Gamma POS/NEG binario nos antigos (0/13), divergencia como filtro generico (91% falha OOS) e PAINEL_WDO/T3_WDO/T2_WIN (quebraram no MT5)
- **evidence**: Pesquisa 3 agentes + validacao real MT5 224d (15 Lab EAs): Real 10 Sem-Fluxo 33.50x (DD 931, 12/12M) e Demo 15 Master 38.31x (OOS 31.22x, W20 -73%); PAINEL_WIN 8.94x vs PAINEL_WDO OOS +R$ 10
- **confidence**: high
- **scope**: workspace_fact
