# Manual Ilustrado Passo a Passo · Painel Magic Walls (`WIN × WDO` + `Radar Opções B3`)

> **Como usar este guia:** este manual foi feito para consulta diária durante o pregão em **[https://walls.css-pro.com.br/](https://walls.css-pro.com.br/)**. Ele traduz cada bloco da tela em **ações práticas**, passo a passo, da abertura (`09:00`) até a gestão de opções (`10:30–16:45`).

---

## Capítulo 1 — Raio-X Completo da Tela Real

Quando você abre [walls.css-pro.com.br](https://walls.css-pro.com.br/), todas as informações aparecem em **5 blocos** de cima para baixo:

![Raio-X Anotado do Painel Ao Vivo](./manual_figures/manual_fig1_raiox_painel.png)

| Zona | Nome na Tela | Para que serve em 1 frase |
|---|---|---|
| **1** | **Barra Superior** | Alterna entre `Walls` (WIN/WDO) e `Radar Opções` (Ações B3), muda visão (`Dupla / WIN / WDO`) e seleciona `Hoje` ou `Replay`. |
| **2** | **Contexto Opções `BOVA11 · WIN`** | Mede quanta amplitude o dia precifica (`Range Implícito`), força de tendência (`VRP`) e risco de dia serrado (`Skew`). |
| **3** | **Confluência ao Vivo `WIN × WDO`** | O motor operacional `4/4` (fluxo `80/20` no fechamento M5): dá **Entrada**, **Stop (1 ATR)** e **Alvo Wall**. |
| **4** | **Cabeçalho + Placar EOD** | Mostra preço atual, VWAP, níveis institucionais (`Sup/Res`, `FlipWall`, `Call/PutWall`) e se as Walls têm segurado nos últimos **20 toques**. |
| **5** | **Gráfico `M5` + Fluxo Smart Money** | Mostra onde o preço entra em zona de defesa (vermelha no topo / verde no fundo) e se a onda do fluxo confirma divergência (`1, 2, 3`). |

---

## Capítulo 2 — Passo 1 do Dia (`09:00`): Lendo o Termômetro `BOVA11`

Logo abaixo do menu superior está a faixa **`Contexto Opções BOVA11 · WIN`** (marcada como **`Apoio visual · KEEP_BASE`**).

*Regra importante:* ela **não bloqueia nenhuma operação** do painel — serve exclusivamente para calibrar sua **expectativa de alvo** no WIN antes de clicar.

![Como Ler o Termômetro BOVA11 WIN](./manual_figures/manual_fig2_termometro_bova11.png)

### Como ler na prática:
1. **Olhe o badge de Amplitude:**
   - **Verde (`Amplitude Alta`):** opções precificam movimento grande (`>= 1,25%` ou `IVR >= 66%`). Quando entrar um trade `4/4` no WIN, vale **segurar até a `Wall W2 / MidWall` ou `W3`** em vez de zerar cedo.
   - **Azul (`Amplitude Normal`):** alvos padrão do card.
   - **Âmbar (`Vol Comprimida`):** mercado espera range menor (`< 1,00%`). Prefira **realizações mais curtas** na `Wall W1 / MidWall`.
2. **Olhe `VRP` e `Skew 5%`:**
   - **`VRP <= 0` (`Tendência ativa`):** volatilidade real já superou a implícita — ambiente com deslocamento limpo (melhor regime no OOS de 2026).
   - **`Skew >= P75` (alerta âmbar):** institucional pagando caro por proteção — cuidado com dias travados/violinados nos dois lados.

---

## Capítulo 3 — Passo 2 do Dia (`09:05–16:45`): Operando o Sinal `4/4` (`WIN` / `WDO`)

O painel de futuros nunca antecipa movimento no meio do candle. Ele espera o **fechamento da barra `M5`** e só libera entrada quando todos os **4 critérios** fecham ao mesmo tempo (`4/4`):

![Anatomia de um Sinal 4/4 Perfeito](./manual_figures/manual_fig3_anatomia_sinal_4de4.png)

### Passo a passo quando tocar um sinal:
1. **Confirme o `4/4` no Card (`Confluência ao Vivo`):**
   - `[1] Gatilho Wall/Div`: preço tocou Wall/Zona e o fluxo `80/20` fez divergência (ex.: fundo `#2` no fluxo mais alto que `#1`, enquanto o preço testava o fundo da **Zona Estendida Verde**).
   - `[2] Par Oposto (30m)`: nos últimos 30 minutos, o par contrário (`WDO` no caso de sinal no `WIN`) rejeitou uma Wall do lado oposto — confirma rotação sincronizada.
   - `[3] Absorção (Delta)`: mostra que grandes lotes seguraram a agressão anterior.
   - `[4] Espaço VWAP >= 0,8 ATR`: garante pista livre para o preço respirar antes da VWAP.
2. **Confira o `Placar EOD` e o `Gamma`:**
   - Se o `Placar EOD` mostra `W2/W3` segurando bem (ex.: `65%` nos últimos 20 toques) e o sinal nasceu dentro da **Zona Estendida** (faixa verde para compra / faixa vermelha para venda), a probabilidade estrutural está a favor.
   - **`Gamma NEG`** indica oscilações mais amplas abaixo do `FlipWall`; **`Gamma POS`** indica movimento mais contido pelas Walls.
3. **Execute exatamente os números do card:**
   - Use **`ENTRADA`**, **`STOP (1 ATR)`** e **`ALVO WALL`** (usando `BOVA11` para decidir se alonga até `W2` ou realiza na `MidWall`).

---

## Capítulo 4 — Passo 3 do Dia (`10:30–16:45`): Operando a Aba `Radar Opções`

Clique em **`Radar Opções`** no menu superior (ou no botão à direita da faixa `BOVA11`) para entrar no cockpit de **travas e straddles com risco travado** nas ações mais líquidas da B3.

![Fluxo Passo a Passo da Aba Radar Opções e Teto 6](./manual_figures/manual_fig4_fluxo_radar_opcoes.png)

### Passo a passo dentro do `Radar Opções`:
1. **Configure sua banca no `Cockpit de Banca & Teto Operacional`:**
   - Padrão de **R\$ 20.000** com juros compostos de **5% por operação** (risco inicial **R\$ 1.000/op**, teto R\$ 2.500/op) e trava de **Teto 6 (máx. 6 abertas · máx. 2 por ativo)**.
   - Alterne entre `Carteira REAL` e `Simulado PAPER`.
2. **Olhe primeiro o quadro `Oportunidades Validadas Hoje`:**
   - Varre automaticamente `5 du`, `15 du` e `35 du` nos 10 ativos líquidos na prioridade causal (`ITM 15du > Straddle 35du > Bear Put 5du > ATM 5du`).
3. **Verifique 3 itens antes de montar na corretora:**
   - **Teto 6 verde (`Livre X/6`)** e no máximo `2` operações no mesmo ativo.
   - **Spread do book:** até `~4%` é tranquilo; acima disso, clique **`Copiar`** e apregoe no **mid-price**.
   - **Lote automático:** já sai em múltiplos de `100` opções respeitando seus `5%` de risco.
4. **Registre com `+ REAL` / `+ PAPER`:**
   - Atualiza P&L ao vivo via `/quotes` e exibe alertas automáticos **`BATEU TP 50%`**, **`BATEU STOP -50%`** e **`SAIR HOJE (Prazo)`**.

---

## Capítulo 5 — Os 4 Setups Validados em Desenho (Payoff e Regras)

Estes são os **4 setups** aprovados no **Walk-Forward (`2023–24 → 2025 → 2026`)** positivos em **4/4 anos** após custos reais e estressados (`23.620` trades `COTAHIST`):

![Mapa Visual de Payoff dos 4 Setups Validados](./manual_figures/manual_fig5_payoff_4_setups.png)

| Ordem | Setup | Quando monta | Quando sai (Obrigatório) | Papel na Carteira |
|---:|---|---|---|---|
| **#1** | **Trava Alta ITM 15du** | `12–18 du`, `VRP >= +3`, `IVR >= 50%` (Todos os ativos) | **`TP +50%`** do lucro máx. ou **`D-1`** | Alta taxa de acerto (**74,5%** WR · `OOS PF 2,44`) |
| **#2** | **Long Straddle 35du** | `28–46 du`, `Spot >= R\$ 25`, EMA20/50 + Vol alta | **`TP +50%`** do débito ou **`5 du`** antes do venc. | Captura explosões direcionais (`Stress PF 1,73`) |
| **#3** | **Trava Baixa ITM 5du** | `3–7 du`, `Spot >= R\$ 25`, `R/R >= 0,85x` | **`TP +50%`** do lucro máx. ou **`D-1`** | Proteção e lucro em quedas (`62,1%` WR · `43/45` meses) |
| **#4** | **Trava Alta ATM 5du** | `3–7 du`, `Spot >= R\$ 25`, **sem `BOVA11`**, `IVR <= 35%`, `VRP <= 0` | **`TP +50%`** ou **`Stop -50%`** ou **`D-1`** | Assimetria explosiva (**1,80x** payoff) |

---

## Capítulo 6 — Fluxograma da Rotina Diária & 7 Regras de Disciplina

```mermaid
flowchart LR
    A["09:00 · Termometro BOVA11"] --> B{"Amplitude Alta ou Vol Comprimida?"}
    B -->|"Alta / VRP <= 0"| C["WIN: mirar Wall W2 / MidWall"]
    B -->|"Comprimida ou Skew >= P75"| D["WIN: alvo curto W1 + cautela"]
    C --> E["09:05-16:45 · Aguardar Sinal 4/4 M5 Fechado"]
    D --> E
    E --> F["10:30-16:45 · Checar Aba Radar Opcoes"]
    F --> G{"Oportunidade Ativa e Teto 6 Livre?"}
    G -->|"Sim e Spread OK"| H["Copiar Ordem · Lote 5% · Apregoar TP 50%"]
    G -->|"Nao"| I["Acompanhar Posicoes Abertas (TP / SL / D-1)"]
```

### Checklist Imprimível — As 7 Regras de Ouro
1. **No WIN/WDO:** nunca entre antes de fechar o candle **`M5`** nem fora da janela `09:05–16:45`.
2. **Termômetro `BOVA11`:** use apenas para calibrar tamanho do alvo (`W1` vs `W2/W3`), nunca para desligar o robô.
3. **Ativos de opções:** concentre travas direcionais em **`PETR4`, `ITUB4`, `VALE3`, `BBAS3` (quando `>= R\$ 25`) e `BOVA11`**, lembrando que **`BOVA11` não opera na `ATM 5du`**.
4. **Respeite o Teto 6:** máximo **6 operações abertas** e **2 no mesmo ativo** (risco total travado em até `30%` da banca).
5. **Zero trava a crédito:** nunca monte *Bull Put* ou *Bear Call* a crédito em ações da B3 (`PF` líquido `< 0,87` nos testes de 4 anos).
6. **Nunca leve para o exercício (`D0`):** zere travas no máximo em **`D-1`** e o `Straddle 35du` com **`5 du`** restantes.
7. **Feche o ciclo no painel:** sempre clique em **`Encerrar`** ao sair de uma operação de opção para que o diário atualize sua banca e recalcule seus `5%` automaticamente.
