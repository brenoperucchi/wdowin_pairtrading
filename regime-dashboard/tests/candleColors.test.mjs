// Issue #8 do Miqueias: seletor único de cor dos candles (coloridos ou branco/cinza), para todas as visões.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { candlePaletteFromParam, nextCandleParam, candleLabel, candleColors } from "../src/utils/candleColors.js";

test("sem parâmetro, o assinante vê branco/cinza e o terminal completo vê colorido (como antes)", () => {
    assert.equal(candlePaletteFromParam("", { isWallsHost: true }), "mono");
    assert.equal(candlePaletteFromParam("", { isWallsHost: false }), "color");
    assert.equal(candlePaletteFromParam("lixo", { isWallsHost: true }), "mono");
});

test("o parâmetro da URL vale nas duas visões", () => {
    assert.equal(candlePaletteFromParam("color", { isWallsHost: true }), "color");
    assert.equal(candlePaletteFromParam("mono", { isWallsHost: false }), "mono");
});

test("o botão alterna e volta ao padrão da visão sem deixar parâmetro sobrando", () => {
    assert.equal(nextCandleParam("mono", { isWallsHost: true }), "color");
    assert.equal(nextCandleParam("color", { isWallsHost: true }), "");
    assert.equal(nextCandleParam("color", { isWallsHost: false }), "mono");
    assert.equal(nextCandleParam("mono", { isWallsHost: false }), "");
    assert.equal(candleLabel("color"), "Candles coloridos");
    assert.equal(candleLabel("mono"), "Candles branco/cinza");
});

test("cores pedidas na issue", () => {
    assert.deepEqual(candleColors({ palette: "color", isBull: true }).fill, "#4cc38a");
    assert.deepEqual(candleColors({ palette: "color", isBull: false }).fill, "#e5484d");
    const up = candleColors({ palette: "mono", isBull: true });
    const dn = candleColors({ palette: "mono", isBull: false });
    assert.equal(up.fill, "#cbd5e1"); assert.equal(up.wick, "#cbd5e1");
    assert.equal(dn.fill, "#475569"); assert.equal(dn.wick, "#64748b");
});

test("no colorido, Barras fluxo continua pintando pela janela de fluxo", () => {
    assert.equal(candleColors({ palette: "color", flowMode: "JANELA", isBull: true, state: -1 }).fill, "#e5484d");
    assert.equal(candleColors({ palette: "color", flowMode: "JANELA", isBull: false, state: 0 }).fill, "#848da2");
});

test("o painel usa o seletor e o botão aparece fora do bloco só do terminal completo", () => {
    const src = fs.readFileSync(new URL("../src/components/IntradayCompassPanel.jsx", import.meta.url), "utf8");
    assert.match(src, /useUrlParam\("candles"\)/);
    assert.match(src, /candleColors\(\{/);
    assert.match(src, /data-testid="candle-palette"/);
});
