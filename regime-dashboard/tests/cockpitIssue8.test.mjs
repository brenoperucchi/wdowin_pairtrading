// Issue #8 do Miqueias (22/12/2026): limpeza do Cockpit no terminal completo. Garante que um merge não traga de volta.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const panel = fs.readFileSync(new URL("../src/components/IntradayCompassPanel.jsx", import.meta.url), "utf8");
const app = fs.readFileSync(new URL("../src/App.jsx", import.meta.url), "utf8");

test("sem Matador na barra superior", () => {
    assert.doesNotMatch(app, /SetupMatadorPanel/);
    assert.doesNotMatch(app, />\s*Matador\s*</);
});

test("sem botão e gaveta Walls: XX%, sem Viradas e sem Eventos Wall", () => {
    for (const re of [/showEodScoreDrawer/, /showWindowFlips/, /showWallBattleLabels/, /Vol Normal/, />\s*Viradas\s*</, />\s*Eventos Wall\s*</]) {
        assert.doesNotMatch(panel, re);
    }
});

test("Walls sem polaridade e sem textos de Δ sobre a linha", () => {
    assert.doesNotMatch(panel, /wallColorMode/);
    assert.doesNotMatch(panel, /Walls polaridade/);
    assert.doesNotMatch(panel, /deltaShort/);
    assert.match(panel, /const lineStrokeCol = wallsHostLineCol;/);
});

test("Capital do dia e lado a lado continuam", () => {
    assert.match(panel, /OpsCapitalDrawer/);
    assert.match(app, /Lado a lado/);
});

test("modo único Pro, sem os botões Simples/Pro", () => {
    assert.match(app, /const isSimpleMode = false;/);
    assert.doesNotMatch(app, /Modo de exibição do painel/);
    assert.doesNotMatch(app, /onChangeSimpleMode/);
});

test("visão dupla: sem o card da carteira antiga e com Empilhado/Lado a lado no terminal completo", () => {
    assert.doesNotMatch(panel, /CombinedPortfolioDayCard/);
    assert.match(panel, /typeof onChangeDualLayout === "function"/);
    assert.match(panel, /className=\{dualLayout === "split" \? "mw-grid-dual-split"/);
    assert.match(app, /useUrlParam\("layout"\)/);
    assert.match(app, /onChangeDualLayout=\{!isManual && canSplitDual \? setDualLayout : undefined\}/);
});

test("linha de divergência ligada por padrão (só desliga se o usuário escolheu desligar)", () => {
    assert.match(panel, /getItem\("div_lines_5176"\) !== "0"/);
    assert.doesNotMatch(panel, /getItem\("div_lines_5176"\) === "1"/);
});

test("zonas de reversão liberadas no terminal completo (regra do terminalMode, não a porta 5178)", () => {
    assert.match(panel, /const enableReversalZones = !isWallsHost \|\| isManualChartMode\(\);/);
});

test("gaveta do terminal completo traz a leitura do fluxo sem as estratégias antigas", () => {
    assert.match(panel, /<AsgCockpitHud\s+flowOnly/);
    assert.match(panel, /\{!flowOnly && <div className="mw-mono"/); // sem o mix L1 NWE30 / L2 750p
    assert.match(panel, /\{!flowOnly && <div style=\{\{/); // sem assertividade e sinais do dia
});

test("Camadas recolhidas por padrão (?camadas=1 abre); fora delas só o botão Operações", () => {
    assert.match(panel, /useUrlParam\("camadas"\)/);
    assert.match(panel, /data-testid="layers-toggle"/);
    assert.match(panel, /\{showExtraLayers && <button[\s\S]{0,200}data-testid="candle-palette"/);
    assert.match(panel, /\{enableReversalZones && showExtraLayers && \(/);
    assert.doesNotMatch(panel, /\(!simpleMode \|\| showExtraLayers\)/);
});

test("Camadas aberto fica destacado com a cor cheia de destaque", () => {
    assert.match(panel, /aria-expanded=\{showExtraLayers\}[\s\S]{0,400}background: "var\(--mw-accent\)"/);
});

test("Resumo do dia na barra (saldo das Estratégias 1 e 2) e aba da gaveta com capital e W/L", () => {
    assert.match(panel, /data-testid="ops-summary-toggle"/);
    assert.match(panel, /opsCapitalDay\(ledgerForDay,/);
    const drawer = fs.readFileSync(new URL("../src/components/OpsCapitalDrawer.jsx", import.meta.url), "utf8");
    assert.match(drawer, /data-testid="ops-capital-summary"/);
    assert.doesNotMatch(drawer, />\s*Negociações\s*</);
});

test("terminal completo: coluna lateral ao lado do gráfico (aberta por padrão, ?capital=0 recolhe para a faixa)", () => {
    assert.match(panel, /function lateralOpenFor\(capitalParam, isSideBySide\)/);
    assert.match(panel, /data-testid="lateral-column"/);
    assert.match(panel, /data-testid="lateral-strip"/);
    assert.match(panel, /<OpsCapitalPanel asset=\{lateralAsset\}/);
    assert.match(panel, /lateralOpen \? "2\.1fr 1fr" : "minmax\(0, 1fr\) 44px"/);
});

test("Resumo aberto fica destacado com a cor cheia, como o Camadas", () => {
    assert.match(panel, /data-testid="ops-summary-toggle"[\s\S]{0,500}aria-expanded=\{isOpen\}[\s\S]{0,300}background: "var\(--mw-accent\)"/);
});
