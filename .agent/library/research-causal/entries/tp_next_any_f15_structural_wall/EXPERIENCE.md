# Saida Estrutural na Proxima Wall/MidWall (TP_NEXT_ANY_F15)

- id: `tp_next_any_f15_structural_wall`
- domain: `research-causal`
- tags: wall, midwall, tp_next_any_f15, gestao
- verdict: `helped`

## What each edit did
- component: research/convergencia_causal/phase7_wall_sl_tp_and_gamma.py
  change: Alvo estrutural TP_NEXT_ANY_F15 (proxima Wall ou MidWall respeitando piso 1.5R/ATR) com SL 1.0 ATR
  observed: Fase 9B em 80/20: N=344 PF_L=1.54 +R$ 6.468 DD=-R$ 482 Ret/DD=13.42x, plato de gestao 27/27 PASS, 0 repaints
  verdict: helped

## Transferable lesson
- **cue**: Quando definir gerenciamento de saida (TP/SL) para o setup de confluencia WIN x WDO
- **lesson**: Preferir saida estrutural TP_NEXT_ANY_F15 com SL 1.0 ATR sobre alvos curtos sem ancora estrutural e validar vizinhanca 3x3x3
- **evidence**: Fase 7 (162 configs) e Fase 9B Bloco 3 (27 vizinhos SL x TP x LB_par todos PASS)
- **confidence**: high
- **scope**: workspace_fact
