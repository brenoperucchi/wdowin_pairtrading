# Aviso para agentes (LLMs): estado atual deste repositório

Leia antes de commitar, fazer push, fazer deploy ou mexer no motor de GEX. Atualizado em 28/11/2026.

## Qual branch usamos

- **Trabalhamos na `feature/marketing-admin`.** Ela está publicada no `origin` (brenoperucchi) e no `upstream` (miqueiasa1).
- **O PR #2** (`feature/marketing-admin` para a `main` do Miqueias) está **aberto e sem revisão**. Quem mescla é o Miqueias, ou o Breno por decisão dele. Nunca mescle o PR sozinho.
- **A base real é o `upstream/main`.** Ele já foi trazido para a nossa branch no merge `56d5ba6` (commit dele: `41f70cd`). Antes de começar, rode `git fetch upstream` e veja se há commits novos em `HEAD..upstream/main`.
- **Não use como base:** a `main` local (9 commits atrás do `upstream/main`) e a `origin/main` (12 atrás). A worktree `../wdowin_pairtrading-miqueias` (branch `miqueias`) também é antiga. As branches `feature/ks4-deploy` e `breno-pre-upstream` são históricas.
- **Push para o `upstream` só quando o Breno pedir.** Ele é o repositório do Miqueias.

## Deploy no ks4 (produção)

- Use sempre `deploy/ks4/deploy.sh` (alvos `server`, `front`, `engine`, `all`; guia em `deploy/ks4/DEPLOY.md`). Nunca copie arquivos para o servidor à mão.
- O script só sobe commit **limpo e já enviado a um remoto**. Alteração não commitada bloqueia o deploy.
- **Enquanto o PR #2 não for mesclado, todo deploy precisa de `--force`**, porque o commit não está em `upstream/main`. Isso é esperado. Não force por outro motivo.
- O servidor não aceita o `python3` do sistema nos testes: use `PYTHON=<python com pytest e fastapi>`. Esse venv não tem pandas, então `tests/test_b3_parser_catalog_fallback.py` é pulado nele e roda com o `python3` do sistema.
- Deploy só com pedido explícito do Breno. O horário de pregão (09:00 a 18:40) bloqueia reinício sem `--force`.

## Motor de GEX (roda no ks4, container `mt5-a`, Wine)

- Os arquivos `gex/engine/*.py` e `core/*.py` precisam estar **iguais ao commit** no servidor. O `deploy.sh` compara os hashes (`deploy/ks4/engine_drift.py`) e recusa o deploy se estiverem atrás. Para sincronizar: `deploy.sh engine`.
- Em 28/11 o motor do ks4 estava uma versão atrás e as Walls divergiam das do Miqueias sem aviso. Não repita isso: depois de mexer no motor, suba com `deploy.sh engine`.
- **Convenção das Walls do pregão D:** posições em aberto de D-1 mais o preço M5 das 16:55 de D-1. O cálculo (`walls_calculator.py`, `main.py`) é o mesmo do Miqueias.
- **Quando o MT5 está desatualizado**, o `main.py` busca o IBOV no Yahoo e sintetiza `WIN = IBOV × fator anterior`. Foi isso que gerou as Walls dele de 27/11, deslocadas das nossas. Se as Walls de dois ambientes divergirem, confira primeiro de qual preço de entrada cada um partiu, antes de mexer no cálculo.
- **A B3 parou de publicar o `InstrumentsConsolidatedFile` depois de 12/11/2026** (a tabela vem vazia e o download dá 400). O parser resolve strike e vencimento pelo MT5 e guarda em `gex/data/b3_ibov_instruments_cache.json` (fora do git, no ks4). Se o log mostrar `ATENCAO ... fallback legado`, as Walls estão degradadas: o legado deduz do ticker e descarta as semanais.
- **MaxGamma e MinGamma só valem até ±15% do WIN** (`EXTREME_BAND` em `walls_calculator.py`) e o pico precisa estar no interior da banda. Sem pico, o nível é omitido da lista e o log avisa (commit `299549e`, teste `tests/test_walls_maxgamma_band.py`). Antes, em 26/11, o MaxGamma saía em 225.353 (+34% do WIN). Quem consome a lista não pode assumir que o MaxGamma sempre existe. Em 27/11 o MaxGamma ainda fica na borda da janela local de +4,5%, caso não tratado. O WDO usa `b3_history_calculator.py` e não tem esse limite.
- Os dias de 26 e 27/11 foram recalculados no ks4 (backup em `/home/app/walls-recalc-backup-20261128-1040`). Não recalcule dias antigos sem pedido.

## Regras de trabalho

- **Depois de todo pull/merge do `upstream`, confira a baseline do motor único** (dezembro de 2026, capturada em 18/12
  no commit `6ef2f6a` com o dado da produção):
  `python research/baseline_motor_unico.py conferir --dir research/baselines/motor_unico_2026-12 --base http://127.0.0.1:8081`
  (use o python do venv com numpy). `[motor]` diferente = o código do motor mudou; só `[dados]` diferente = mudou o
  servidor (onda de fluxo, Walls ou barras). Qualquer diferença vai para o Breno antes de deploy.

- **Bug corrigido leva teste de regressão permanente** que falha antes e passa depois. Itens que já temos: `tests/test_engine_drift.py`, `tests/test_b3_parser_catalog_fallback.py`, `tests/test_walls_maxgamma_band.py` e `regime-dashboard/tests/noUndef.test.mjs` (variável indefinida no front).
- **Teste local no navegador:** só o front na porta 8101 e a API na 8100. Não suba instâncias em outras portas. O dia 27/11 não existe no serviço local; só no ks4.
- **Texto que sai da máquina** (PR, comentário, commit em remoto, mensagem a terceiros) só é publicado com o aval do Breno. Mostre o rascunho antes.
- **Nunca** rode `rm -rf` com caminho montado por variável. Use caminho literal.
