---
description: Princípios operacionais inspirados no Harness² (orçamento de contexto, KEEP_BASE e isolamento INV vs DOM)
---

# Princípios de Harness (Harness²)

1. **Economia de Contexto**: Texto sempre ativo é caro. Prefira na ordem: `Skill` sob demanda → `Script` determinístico → `Subagent` para leitura pesada → `Hook` no loop de ferramentas → `Rule` sempre ativa (curta; se adicionar regra aqui, corte outra).
2. **`KEEP_BASE` é Padrão**: Manter o campeão atual (`WYK80_DELTA20` + `TP_NEXT_ANY_F15`) sem alterar produção é um resultado válido e esperado. Só promova após contraste direto contra `BASE` com zero repaints e preservação de platô.
3. **Anti-Confounding (`INV` vs `DOM`)**: Nunca misture alterações de mecânica/gestão (`INV`: SL, TP, janelas, tooling) com alterações de domínio/sinal (`DOM`: pesos Wyckoff/Delta, divergência) no mesmo probe inicial. Isole antes de compor.
4. **Prose pode ser pulada; Hooks não**: Invariantes determinísticos de ambiente, sintaxe, anti-slop e terminologia vivem em `.agent/hooks.json`.
5. **Inteligência Semântica (CodeGraph)**: Antes de varrer arquivos manualmente com grep/leitura para entender fluxos, callers ou raio de impacto, consulte o MCP `codegraph_explore` (com `projectPath`) ou os comandos `codegraph impact <simbolo>` / `codegraph affected`.
6. **Identidade Única (`Magic Walls`)**: Nunca usar o nome legado `Jumba` em arquivos, perfis, logs, indicadores ou interfaces — o nome oficial do sistema é **Magic Walls** (`MagicWalls_*`, `MW_*`).

Ao propor melhorias no sistema, rodar experimentos causais de estratégia ou consolidar aprendizados de uma sessão, carregue a skill `harness-loop` e consulte `.agent/library/INDEX.md`.
Ao manter o Radar de Opções B3, atualizar caches IV/OI ou pesquisar estratégias de opções B3, carregue a skill `b3-options-research-ops`.
Ao editar EAs/indicadores em `mt5/`, validar estratégias no Strategy Tester ou gerar perfis nos terminais MT5 (Real `2004051` / Demo `62033102`), carregue a skill `mt5-magicwalls-ops`.
