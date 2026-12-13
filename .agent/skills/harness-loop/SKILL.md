---
name: harness-loop
description: Ciclo estruturado Propose -> Probe -> Compose (ou KEEP_BASE) -> Reflect para pesquisa causal MT5 e engenharia no projeto WDO x WIN, evitando regressões e repetição de caminhos mortos.
---

# Harness Loop (`Propose → Probe → Compose → Reflect`)

Siga estas 5 etapas sempre que propor alterações na estratégia causal, nos scripts de pesquisa ou nos guardrails do workspace:

## 1. Read Library First
Antes de editar código ou rodar novos backtests, consulte as lições verificadas e os caminhos mortos já provados:
- Leia `.agent/library/INDEX.md` ou busque por tema:
```powershell
python scripts/harness_library.py search <termo>
```
Rejeite de imediato ideias já classificadas como `hurt` (colunas com lookahead, veto `same_t<2`, sinais M1 ruidosos, retorno a `Porte` / saldo Profit).

## 2. Split `INV` vs `DOM`
Classifique a hipótese em uma única dimensão antes de testar:
- **`DOM` (Domínio / Sinal)**: pesos Wyckoff/Delta (`w_wyk`, `w_delta`), curva da onda (`wick_k`, `w_det`, `ef`, `es`) e parâmetros da `Divergência` (`r_atr`, `k_v31`, `max_gap`).
- **`INV` (Invariante / Gestão / Tooling)**: modo de `SL`/`TP` (`sl_mode`, `tp_mode`), lookback do par (`pair_lb`, `pair_min`), filtro VWAP (`vwap_min_atr`), hooks, scripts e validadores.
- **`COMPOSED`**: apenas após provar `DOM` e `INV` separadamente em probes anteriores do mesmo ledger.

## 3. Probe Against `BASE`
- **Pesquisa quantitativa (`dataset_224d.pkl`)**: rode o harness contrastivo contra o campeão congelado em `research/convergencia_causal/champion_manifest.json`:
```powershell
python -u research/convergencia_causal/harness_lab.py --demo
```
Ou para um lote customizado em JSON (`[{"label": "...", "dimension": "DOM|INV", "changes": {...}}]`):
```powershell
python -u research/convergencia_causal/harness_lab.py --spec caminho/do/spec.json
```
- **Código / Superfície / Guardrails**: antes de edições estruturais, avalie o raio de impacto com `codegraph impact <simbolo>` e os testes impactados com `codegraph affected <arquivos>`; em seguida valide hooks, orçamento de contexto, biblioteca e sanidade de produção sem alterar arquivos live:
```powershell
python scripts/harness_surface_check.py
```

## 4. Compose or `KEEP_BASE`
Analise o `REPORT.md` e `ledger.json` gerados em `research/convergencia_causal/runs/<run_id>/`:
- Adote (`ADOPT`) apenas se o candidato passar no `passes_gate` completo (`4/4` trimestres, H1/H2 positivos), manter `>= 11/12` meses positivos, melhorar `Ret/DD` em `>= +3%` sem piorar Max DD acima de `+10%`, preservar `0` repaints e não quebrar o cenário de referência `1.5R`.
- Caso contrário, aceite **`KEEP_BASE`** explicitamente. Nunca ajuste thresholds para forçar aprovação.

## 5. Reflect & Record
Consolide apenas o que o contraste provou com veredito honesto (`helped | hurt | no_observed_effect | confounded`). Nunca atribua confiança `high` quando as evidências estiverem misturadas (`confounded`):
```powershell
python scripts/harness_library.py add --domain <research-causal|dashboard-ui|mt5-backend> --id <slug> --title "<titulo>" --cue "<situacao>" --lesson "<acao verificavel>" --evidence "<arquivo e metricas>" --confidence <high|medium|low> --scope <workspace_fact|procedure> --edit-json "[{\"component\":\"...\",\"change\":\"...\",\"observed\":\"...\",\"verdict\":\"helped|hurt|no_observed_effect|confounded\"}]"
```
Por fim, rode `python scripts/harness_library.py validate` para confirmar consistência e índices sincronizados.
