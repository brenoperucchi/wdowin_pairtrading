# Fluxo 100% MT5 Puro 80% Wyckoff + 20% Delta sem Porte

- id: `wyckoff80_delta20_mt5_pure`
- domain: `research-causal`
- tags: fluxo, mt5, wyckoff, delta, phase9b
- verdict: `helped`

## What each edit did
- component: core/gex_live_dealer_engine.py + core/div_wall_signal.py
  change: Substituiu mix 45/25/30 com Porte e colunas Profit por 0.80*phi_wyk + 0.20*delta puro MT5
  observed: Fase 9/9B (224d): plato 7/7 de 90/10 a 60/40; em 80/20: 1.5R N=344 PF=1.64 Ret/DD=12.60x (12/12M); Wall TP Ret/DD=13.42x; 27/27 onda; 0 repaints
  verdict: helped

## Transferable lesson
- **cue**: Quando avaliar ou calibrar componentes do fluxo intraday ou divergencia em dados MT5 sem saldo de corretoras Profit
- **lesson**: Usar exclusivamente o fluxo 100% MT5 puro 80% Wyckoff + 20% Delta (sem Porte) validado no plato 90/10..60/40
- **evidence**: research/convergencia_causal/phase9b_plateau_wyk_delta.py blocos 1-4 (224 pregoes, 592 checks de paridade, MT5_TICKS 11d PF=1.82)
- **confidence**: high
- **scope**: workspace_fact
