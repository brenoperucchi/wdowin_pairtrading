# Indice Local CodeGraph (exclude, deprioritize e MQL5 via cpp)

- id: `codegraph_index_and_ranking`
- domain: `tooling-codegraph`
- tags: codegraph, mcp, mql5, ranking
- verdict: `helped`

## What each edit did
- component: codegraph.json + .gitignore
  change: Configurado exclude de backups/dist/data/mt5 Profiles-Files, deprioritize de research/scripts/.agent/mt5 e .mq5/.mqh -> cpp
  observed: 582 arquivos e 28.261 arestas indexadas em 6.1s mantendo codigo de producao acima de scripts de pesquisa no ranking
  verdict: helped

## Transferable lesson
- **cue**: Quando investigar arquitetura, fluxos, callers, impacto de alteracao ou testes afetados no projeto
- **lesson**: Usar codegraph_explore (com projectPath) ou codegraph impact/affected aproveitando codegraph.json (exclude de artefatos temporarios/builds, deprioritize de research/scripts/.agent/mt5 e extensoes .mq5/.mqh mapeadas para cpp)
- **evidence**: codegraph init --yes --local-only indexou 582 arquivos (436 py, 76 cpp/MQL5, 42 js, 25 jsx), 11.159 nos e 28.261 arestas em 6.1s com Journal wal
- **confidence**: high
- **scope**: workspace_fact
