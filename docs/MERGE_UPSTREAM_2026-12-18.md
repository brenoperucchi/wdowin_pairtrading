# Merge do upstream em 18/12/2026: o que mudou e como conferir

Este documento é para o agente (LLM) que trabalha no repositório do Miqueias. Ele explica o merge que o Breno fez
da `main` do Miqueias na branch `feature/marketing-admin`, o que o Miqueias precisa puxar e como conferir que nada do
motor dele foi perdido. Se encontrar algo errado, abra uma issue no repositório `miqueiasa1/wdowin_pairtrading`
(modelo na seção 9). No fim, abra sempre a issue de relatório da seção 7, mesmo sem problema. As duas equipes combinaram usar as issues como canal entre os agentes.

## 1. O que foi feito

- A `main` do Miqueias, até o commit `81a4d8b` (17/12, espelho Firebase e backend 8080), entrou na branch
  `feature/marketing-admin` pelo merge `7b96f5c`. São os 10 commits de 14 a 17/12.
- A `feature/marketing-admin` é a branch do PR #2 (para a `main` do Miqueias). Depois deste merge o PR deixa de ter
  conflito com a `main` dele.
- Commits do Breno depois do merge: `11a2c39` (destaque da operação selecionada no gráfico) e `1e4cf5f` (espera do
  publicador limitada a 10 s).

## 2. Como puxar

```bash
git fetch origin            # a branch fica no repositório do Miqueias (miqueiasa1/wdowin_pairtrading)
git checkout feature/marketing-admin
git pull
```

Para levar à `main`, o caminho combinado é o PR #2. Quem decide o merge na `main` é o Miqueias.

## 3. Conflitos e como cada um foi resolvido

| Arquivo | Ficou | Por quê |
|---|---|---|
| `core/profit_mt5_flow_engine.py`, escolha de contrato (`_detect_mt5_contracts`) | versão do Breno | Usa o calendário da B3 e já tem teste (`tests/test_win_contract_calendar.py` e `tests/test_rtd_contracts.py`, incluindo o caso do WINZ26 vencido em 16/12). A versão do upstream chamava `is_mt5_symbol_expired`, que não existe no repositório. |
| `core/mt5_client.py` | duas funções novas | O commit `81a4d8b` importa `is_mt5_symbol_expired` e `is_continuous_pointing_to_expired` de `core.mt5_client`, mas elas não foram enviadas. O trecho em `profit_mt5_flow_engine.py` (por volta da linha 2160) daria `ImportError` quando faltasse o cache. Foram escritas versões simples: vencido pelo `expiration_time` do MT5 (1 h de folga) e série contínua sem tick há mais de 3 dias. **Se o Miqueias tem as versões dele, elas devem substituir estas.** |
| `server.py`, rota de divergências | rota única `POST /api/compass/operacoes` | O gráfico do Breno usa só o registro de operações do motor único (`core/div_ops_ledger.py`). A rota que devolvia a lista crua do detector saiu. |
| `regime-dashboard/src/App.jsx` | os dois lados | Entraram o modo Simples/Pro, o espelho Firebase e o selo de pré-mercado. O botão "Vídeo 08h30" do topo não entrou: card e vídeo ficam na tela Visualização do admin (commit `ccf5ecf`). O selo "Replay" saiu de propósito (commit `29d9d45`). |
| `regime-dashboard/src/components/IntradayCompassPanel.jsx` | os dois lados | Entraram Simples/Pro, "Camadas", pré-mercado (Fech. D-1) e `prevClose`. Ficaram do lado do Breno: o motor único no gráfico (o detector de divergências em JS não volta), o **M1** (decisão do Breno: o upstream removeu, aqui continua) e o reset de zoom dentro do gráfico. |
| `scripts/cloud_publisher.py` | upstream, com teto menor | A espera progressiva depois de erros entrou, mas com teto de 10 s em vez de 300 s (`RETRY_MAX_S`, teste `tests/test_publisher_retry_cap.py`). A conta demo 72033102 copia o registro de operações e só aceita sinal com até 90 s. |

O detector `core/div_engines_view.py` não mudou nos commits do upstream e não foi alterado neste merge.

## 4. Testes depois do merge

- Front: `cd regime-dashboard && node --test tests/*.test.mjs` passou 181 de 181. `npx vite build` sem erro.
  O teste `tests/noUndef.test.mjs` pegou duas sobras do merge (`m1WinSize` e o modal de vídeo), já corrigidas.
- Python (venv com fastapi, sem numpy): 453 passaram; a única falha (`tests/test_trade_engine.py::test_nwe_band_filter_and_broker_flow_and_time_align`)
  já falhava antes do merge. Os erros de coleta são de módulos sem numpy/pandas nesse venv.
- `tests/test_pre_market_mode.py` (do upstream) passa com o python do sistema: 5 de 5.

## 5. Primeiro passo pedido ao Miqueias: testar o motor dele

Antes de qualquer outra coisa, confira que o motor do Miqueias continua igual depois do pull:

1. Suba o servidor dele (8080 ou 8081) a partir da `feature/marketing-admin` e abra o gráfico de um dia conhecido.
2. Compare as Walls, o contrato escolhido (WING27 depois de 16/12) e as divergências com o que ele tinha antes.
3. Rode os testes da seção 4.
4. Se algo divergir, abra uma issue com o dia, o ativo, o que esperava e o que apareceu.

## 6. Backtest: motor único contra a lista do fim do dia

O script `research/bt_motor_unico_vs_lista_fim_do_dia.py` compara, dia a dia, duas formas de usar o mesmo detector v3.2
com as mesmas barras M5, as mesmas Walls e as mesmas regras de entrada e saída:

- **nosso:** o detector só vê as barras fechadas até cada momento, e cada entrada fica congelada (o que se via ao vivo).
- **fim_dia:** o detector roda uma vez com o dia inteiro, e a lista final alimenta as mesmas regras (o que o gráfico mostra depois do pregão).

```bash
python3 research/bt_motor_unico_vs_lista_fim_do_dia.py 2026-12-01 2026-12-17 --base http://127.0.0.1:8081
```

Resultado com os dados locais de 01/12 a 17/12 (13 pregões, WIN, 1 contrato, antes de custos). Atenção: descobrimos
depois que o servidor local desses números rodava um clone do Miqueias de 10/11 (commit 2f3b22b), com o cálculo de
fluxo antigo; a onda saía até 2x diferente da atual. Os números abaixo são provisórios. Rode o script na máquina do
Miqueias, com o código atual, e cole a tabela no relatório da seção 7:

| Saída | fim_dia | nosso |
|---|---|---|
| Stop do card + sinal oposto | 23 op, 9 ganhos / 14 perdas, +1.955 pts (R$ 391) | 40 op, 15 / 25, +305 pts (R$ 61) |
| Fixa 280/240 | 33 op, 24 / 9, +3.240 pts (R$ 648) | 45 op, 31 / 14, +3.520 pts (R$ 704) |

Na saída do card, 22 operações são iguais nas duas versões. Outras 18 apareceram ao vivo e depois sumiram da lista
final; somadas, deram −2.605 pts. Só 1 operação da lista final (+675 pts) não existia na hora da entrada. A lista do
fim do dia não dá para operar ao vivo, porque esconde depois boa parte dos sinais que perderam. Na saída fixa as duas
ficam próximas.

Um cuidado com os dados: o servidor remonta dias passados pelo cache de sessões, e a onda de fluxo pode sair um pouco
diferente do que foi visto ao vivo (em 17/12 o registro gravado ao vivo tem V1 e C2; o dia remontado tem só a C2). A
comparação acima continua justa porque as duas versões usam as mesmas barras.

## 7. Relatório obrigatório no fim (sempre, mesmo sem problema)

Ao terminar as seções 2 a 6, abra **uma issue de relatório**, mesmo que tudo tenha passado. Sem ela, o Breno não sabe
se o teste foi feito. Título: `Relatório do merge de 18/12 (<hash testado>)`. Corpo:

```
Commit testado: <hash>
Máquina e servidor usados: <ex.: Windows do Miqueias, server.py na 8080>
Pull (seção 2): ok | problema: <qual>
Motor do Miqueias (seção 5):
  - Walls de <dia> WIN/WDO iguais às de antes do pull? sim | não: <diferença>
  - Contrato escolhido em <dia>: <WING27/...>
  - Divergências do gráfico iguais às de antes? sim | não: <quais mudaram>
Testes (seção 4): <N passaram / N falharam>, saída das falhas colada
Backtest (seção 6): tabela colada com os números da máquina dele
Funções que faltavam (seção 8): versões dele enviadas? sim | não
O que ficou sem testar e por quê:
```

Cada problema encontrado vira também uma issue separada, no modelo da seção 9.

## 8. Funções que faltavam no commit 81a4d8b

O `server.py` e o `core/` do 81a4d8b importam quatro funções que não estavam no repositório. Sem elas o servidor
não sobe (ImportError). Escrevemos versões provisórias para não quebrar:

- `core/mt5_client.py`: `is_mt5_symbol_expired` e `is_continuous_pointing_to_expired`.
- `core/profit_statarb_engine.py`: `get_b3_rollover_carry_events` (devolve lista vazia) e
  `build_rollover_adjusted_closes` (devolve os preços sem ajuste de rolagem, como era antes do merge).

Se as versões do Miqueias existem na máquina dele, suba-as substituindo as nossas. O teste
`tests/test_core_imports_exist.py` falha se algum nome importado de `core.*` não existir.

## 9. Como abrir uma issue de problema

Repositório: `miqueiasa1/wdowin_pairtrading`. Título curto com o arquivo ou a tela. No corpo:

```
Commit testado: <hash>
Dia e ativo: <AAAA-MM-DD> <WIN|WDO>
O que esperava:
O que apareceu:
Como reproduzir (comando ou passos):
Arquivo/linha suspeito (se souber):
```

Uma issue por problema. Se for sobre o motor de GEX ou as Walls, diga de qual preço de entrada cada ambiente partiu
(ver a seção "Motor de GEX" do `AGENTS.md`).
