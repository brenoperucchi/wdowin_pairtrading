# Contrato de Imutabilidade awaiting_open vs open(t+1)

- id: `awaiting_open_parity_contract`
- domain: `dashboard-ui`
- tags: paridade, narrator, m5, no-repaint
- verdict: `helped`

## What each edit did
- component: core/confluence_narrator.py
  change: Exibir close(t) com rotulo Prox M5 no fechamento da barra sinal t e travar em open(t+1) apos fechamento de t+1
  observed: 100% de match com Fase 9B em 2026-12-01 e 2026-11-17 com 0 repaints de direcao e lado
  verdict: helped

## Transferable lesson
- **cue**: Ao auditar paridade entre backtest causal M5 e o narrador ao vivo bar-a-bar
- **lesson**: Verificar imutabilidade de (dir, side_label) desde t e imutabilidade completa de title apos o fechamento de t+1 (awaiting_open -> open(t+1))
- **evidence**: Testes de paridade da Fase 9B em 2026-12-01 e 2026-11-17 (0 repaints)
- **confidence**: high
- **scope**: workspace_fact
