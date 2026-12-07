# Caminhos Mortos Banidos na Pesquisa Causal

- id: `dead_ends_causal_research`
- domain: `research-causal`
- tags: anti-lookahead, dead-ends, causalidade
- verdict: `hurt`

## What each edit did
- component: research/convergencia_causal/*
  change: Testes com colunas nao-causais/lookahead, veto same_t<2, sinais M1 puros e dependencia de Porte Profit
  observed: Colunas lookahead invalidam paridade live; veto same_t<2 corta trades validos; M1 puro eleva ruido; Porte depende de corretoras ausentes no MT5
  verdict: hurt

## Transferable lesson
- **cue**: Antes de propor nova feature, filtro de barra ou fonte de dados no pipeline causal M5
- **lesson**: Rejeitar imediatamente features com lookahead, sinais M1 isolados, veto same_t<2 ou colunas exclusivas do Profit (Porte)
- **evidence**: Auditorias das Fases 0 a 8 e testes de paridade causal (0 repaints exigido em todos os gates)
- **confidence**: high
- **scope**: procedure
