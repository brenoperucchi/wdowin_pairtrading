# Lock Single-Thread MT5 e Protecao Estrita da Porta 5175

- id: `mt5_single_thread_and_port_guard`
- domain: `mt5-backend`
- tags: mt5, server, lock, regra-de-ouro
- verdict: `helped`

## What each edit did
- component: server.py + .agent/hooks.json
  change: Uso de _single_mt5_executor(max_workers=1) + mt5_lock com C:\Python313\python.exe e bloqueio PreToolUse na porta 5175
  observed: Previne segfaults na DLL C++ do MetaTrader 5 e protege o servico intocavel na porta isolada
  verdict: helped

## Transferable lesson
- **cue**: Ao reiniciar, depurar ou chamar endpoints do backend FastAPI (porta 8080) e ferramentas MT5
- **lesson**: Executar server.py via C:\Python313\python.exe respeitando lock single-thread MT5 e nunca tocar na porta 5175
- **evidence**: Regra permanente statarb-2026-system.md e operacao estavel do servidor live na porta 8080
- **confidence**: high
- **scope**: workspace_fact
