// A carteira das estratégias antigas (portfolio_4_sistematicas) fica fora desta versão: o painel não pede a rota
// /api/compass/portfolio-backtest (404 a cada 60 s na nuvem) nem mostra o cartão, mesmo se o motor mandar os dados.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";

const read = (p) => fs.readFileSync(new URL(p, import.meta.url), "utf8");

test("carteira antiga desligada por um interruptor único", async () => {
    const { SHOW_LEGACY_PORTFOLIO } = await import("../src/utils/legacyPortfolio.js");
    assert.equal(SHOW_LEGACY_PORTFOLIO, false);
});

test("o painel não consulta a rota da carteira antiga", () => {
    const app = read("../src/App.jsx");
    const effect = app.slice(app.lastIndexOf("useEffect(", app.indexOf("async function fetchPortfolioBt")), app.indexOf("async function fetchPortfolioBt"));
    assert.match(effect, /if \(!SHOW_LEGACY_PORTFOLIO \|\|[^)]*\) return undefined;/);
});

test("nem o cartão nem o calendário recebem a carteira antiga", () => {
    const app = read("../src/App.jsx");
    const panel = read("../src/components/IntradayCompassPanel.jsx");
    assert.match(app, /const effectivePortfolioData = SHOW_LEGACY_PORTFOLIO\s*\?/);
    assert.match(panel, /\{SHOW_LEGACY_PORTFOLIO && !isManualHost && \(\s*<Portfolio4SistematicasPanel/);
});
