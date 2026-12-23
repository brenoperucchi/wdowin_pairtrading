# [Painel Web] Adequação visual do Cockpit (Walls estruturais, lado a lado, limpeza de abas) + Especificação das Estratégias 1 e 2

- **Repositório:** `miqueiasa1/wdowin_pairtrading`
- **Issue:** `#8`
- **URL:** https://github.com/miqueiasa1/wdowin_pairtrading/issues/8
- **Assignee:** `@brenoperucchi`
- **Data:** 2026-12-21
- **Status:** `open`

---

@brenoperucchi

## Contexto
Realizamos uma rodada de limpeza operacional e alinhamento visual no painel local (`regime-dashboard`) com foco em leitura limpa para operação ao vivo. Esta issue consolida as alterações aprovadas para adequar o painel web do **app MagicWalls** (`app.magicwalls.com.br`).

> **Fora do escopo desta issue:** ficam explicitamente **excluídos** o experimento local **GEX v2** (`GEX v1 / GEX v2`) e a simulação local do **Rastro Irado** (`Clima Global & Direção WIN/WDO`).

Além das adequações visuais abaixo, precisamos da especificação técnica completa das **Estratégias 1 e 2** que rodam atualmente no painel web do app MagicWalls para auditoria de paridade e testes de robustez.

---

## Parte 1 — Adequações no Painel Web

### 1. Limpeza de abas e atalhos na barra superior
- [ ] Remover o botão/painel **`Matador`** (`SetupMatadorPanel`).
- [ ] Remover a aba **`Raio-X`**.
- [ ] Remover a aba **`Stat-Arb`**.
- [ ] Manter a navegação focada nas seções ativas (ex.: `Cockpit` / `Walls` e `Radar Opções`).

### 2. Remoção de blocos e controles ruidosos no Cockpit
- [ ] Remover do Cockpit a coluna/tabela lateral de **`Capital do dia`** e **`Nenhuma operação encerrada ou aberta neste pregão.`** (`AsgCockpitHud` + `DailyOperationsEquityChart` e `CombinedPortfolioDayCard` em visão dupla), liberando 100% da largura para o gráfico.
- [ ] Remover da toolbar o botão e a gaveta retrátil **`Walls: 65% · Vol Normal`** (`20t W2/W3` / `showEodScoreDrawer`), mantendo apenas o botão **`Zonas` / `Zonas Reversão`**.
- [ ] Remover os toggles e camadas SVG de **`Viradas`** (`showWindowFlips`) e **`Eventos Wall`** (`showWallBattleLabels`).

### 3. Visão dupla `WIN + WDO` lado a lado
- [ ] Disponibilizar no Cockpit o controle **`Empilhado` / `Lado a lado`** junto ao seletor `WIN + WDO` (em telas largas `>= 1120px`, grid de 2 colunas com `WIN` à esquerda e `WDO` à direita).

### 4. Padronização das Walls por hierarquia estrutural GEX (sem polaridade e sem `Δ`)
- [ ] Remover o toggle **`Walls polaridade / Walls neutro`**, as cores verde/vermelha de polaridade nas linhas/zonas das Walls e todos os textos sobre as linhas (`MW · Defendendo venda/compra`, `Wall gasta`, `em disputa` e `Δ±Xk ▲/▼`).
- [ ] Aplicar linhas limpas por **hierarquia estrutural GEX** (preço apenas na escala do eixo Y à direita + tooltip estrutural no hover):
  - **`GammaFlip`:** dourado (`#d4a259`, `2px`, sólido).
  - **Walls primárias / `CallWall` e `PutWall` dominantes:** branco forte (`rgba(238, 240, 245, 0.88)`, `2.4px` + halo sutil).
  - **Walls secundárias (`W2`):** `rgba(238, 240, 245, 0.50)`, `1.55px`.
  - **Walls menores (`W1`):** `rgba(238, 240, 245, 0.24)`, `0.85px`.
  - **`MidWalls`:** tracejadas discretas (`rgba(238, 240, 245, 0.18)`, `0.85px`).
- **Motivo técnico:** no feed MT5 (sem identificação de corretoras), após o commit `cd8bb20` os campos `inst_*` foram removidos; manter polaridade baseada em heurística OHLC combinada com delta bruto acumulado do dia (`buy_vol - sell_vol` dentro de `±60 pts` no WIN / `±2,5 pts` no WDO) gerava contradição visual na tela (ex.: linha vermelha `"Defendendo venda"` com `Δ+35k ▲` verde logo abaixo) e misturava rompimento com absorção ao longo de todo o pregão.

### 5. Seletor simples de cores dos candles
- [ ] Substituir `Barras padrão / Barras fluxo` por um seletor único com apenas duas opções:
  - **`Candles coloridos`**: alta `#4cc38a` / baixa `#e5484d`.
  - **`Candles branco/cinza`**: alta `#cbd5e1` / baixa `#475569` (pavio `#cbd5e1` / `#64748b`).

> **Referências de código local (branch `main` / trabalho local em `regime-dashboard`):**
> - `regime-dashboard/src/App.jsx` (remoção de `Matador`, `Raio-X`, `Stat-Arb` e repasse de `dualLayout` / `onChangeDualLayout` / `canSplitDual`).
> - `regime-dashboard/src/components/IntradayCompassPanel.jsx` (remoção do sidebar diário no Cockpit, `showEodScoreDrawer`, `Viradas`, `Eventos Wall`, `wallColorMode` + textos `Δ`, adoção da hierarquia estrutural GEX e toggle `COLORIDO` / `MONO`).
> - Alinhamento MT5 já commitado em `cd8bb20` (sem camadas estimadas de `Institucional / Varejo / HFT / RLP` quando não há feed de corretoras).

---

## Parte 2 — Solicitação: Especificações das Estratégias 1 e 2 (App Web MagicWalls)

@brenoperucchi, para fecharmos a auditoria de paridade e os testes de robustez, por favor compartilhe as especificações completas das **Estratégias 1 e 2** que rodam hoje no painel web do **app MagicWalls**.

Para cada uma (**Estratégia 1** e **Estratégia 2**), precisamos de:
1. **Identificação e escopo:** nome/ID interno, ativo(s) (`WIN`, `WDO` ou ambos), timeframe (`M1`, `M5`, etc.) e janela de horário operacional.
2. **Regra exata de entrada:**
   - Condições de gatilho (níveis GEX / Walls / MidWall / GammaFlip, NWE, VWAP, divergência, fluxo / onda 80/20, etc.);
   - Se o sinal confirma apenas em **barra fechada** ou **intrabar** (e se existe possibilidade de repintura);
   - Tipo de ordem (`Market`, `Limit` ou `Stop`) e preço exato de entrada.
3. **Regra exata de saída e gestão:**
   - Stop Loss, Take Profit, Breakeven, Trailing, limite de barras/tempo e horário de encerramento (EOD);
   - Limite de operações por dia e lote padrão.
4. **Origem técnica e validação:**
   - Arquivo/serviço ou endpoint onde a lógica está implementada no app web;
   - Se já existe backtest/validação associada (período, custos considerados e fonte de dados).

---

## Critérios de aceite
- [ ] Topbar sem `Matador`, `Raio-X` e `Stat-Arb`.
- [ ] Cockpit sem tabela lateral de `Capital do dia` / operações em aberto e sem botão/gaveta `Walls: XX% · Vol Normal`.
- [ ] Botões `Empilhado` e `Lado a lado` funcionais em `WIN + WDO`.
- [ ] Walls renderizadas apenas por hierarquia estrutural GEX (zero textos de polaridade/delta) e sem `Viradas` / `Eventos Wall`.
- [ ] Toggle `Candles coloridos` ↔ `Candles branco/cinza` funcional sem erros de console.
- [ ] Especificações completas das Estratégias 1 e 2 respondidas nos comentários desta issue.
