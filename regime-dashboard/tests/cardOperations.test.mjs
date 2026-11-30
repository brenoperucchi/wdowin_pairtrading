// Card do Instagram: operações com rótulo por direção (C1, V1, C2, V2) e resultado "revertendo".
// Dados reais: barras M5 do WIN em 30/11/2026 e as 4 divergências que o card mostrou nesse dia.
// Antes, as operações eram numeradas 1..4 em sequência e só existia o melhor ponto (teto): uma compra e a venda
// seguinte pareciam entrada e saída da mesma operação, e a operação que andou 585 pts contra aparecia como +155.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { buildInstagramSignals, buildInstagramCaption } from "../src/utils/instagramSignalMetrics.js";

const FIX = path.join(path.dirname(fileURLToPath(import.meta.url)), "fixtures");
const bars = JSON.parse(fs.readFileSync(path.join(FIX, "bars_WIN_2026-11-30.json"), "utf8"));
const div = (type, conf, curr, prev, currPrice, prevPrice, anchor) => ({
    type, confTime: conf, currTime: curr, prevTime: prev, currPrice, prevPrice, anchor,
});
const DIVS = [
    div("BULL_DIV", "10:10", "10:10", "10:00", 177825, 178165, "WALL"),
    div("BEAR_DIV", "10:25", "10:20", "10:10", 178670, 178585, "WALL"),
    div("BULL_DIV", "10:30", "10:30", "10:00", 177805, 178165, "WALL"),
    div("BEAR_DIV", "10:50", "10:45", "09:35", 179155, 178875, "WALL + EXTREMO"),
];
const lastClose = bars[bars.length - 1].close;

test("rótulos por direção: C1, V1, C2, V2 (e não 1, 2, 3, 4 em sequência)", () => {
    const { activeSignals } = buildInstagramSignals(bars, DIVS, "WIN", null);
    assert.deepEqual(activeSignals.map((s) => s.label), ["C1", "V1", "C2", "V2"]);
    assert.deepEqual(activeSignals.map((s) => s.entryTime), ["10:10", "10:25", "10:30", "10:50"]);
});

test("o melhor ponto continua igual ao do card antigo (+835, +155, +610, +740)", () => {
    const { activeSignals, summary } = buildInstagramSignals(bars, DIVS, "WIN", null);
    assert.deepEqual(activeSignals.map((s) => s.mfePts), [835, 155, 610, 740]);
    assert.equal(summary.netPts, 2340);
});

test("revertendo: sai no preço de entrada do sinal oposto; a venda que andou contra aparece negativa", () => {
    const { activeSignals, summary } = buildInstagramSignals(bars, DIVS, "WIN", null);
    const [c1, v1, c2, v2] = activeSignals;
    assert.equal(c1.reversePts, 125);   // 177.835 -> 177.960 (entrada de V1)
    assert.equal(v1.reversePts, -585);  // 177.960 -> 178.545 (entrada de C2): o card antigo mostrava +155
    assert.equal(c2.reversePts, 180);   // 178.545 -> 178.725 (entrada de V2)
    assert.equal(c1.reverseExitPrice, v1.entryPrice);
    assert.equal(v1.reverseExitPrice, c2.entryPrice);
    assert.equal(v2.reverseOpen, true); // última: sem sinal oposto, fica aberta no último fechamento
    assert.equal(v2.reversePts, v2.entryPrice - lastClose);
    assert.equal(summary.reverseNetPts, 125 - 585 + 180 + (v2.entryPrice - lastClose));
});

test("ciente: a barra M5 só fecha 5 min depois do horário que ela carrega", () => {
    const { activeSignals } = buildInstagramSignals(bars, DIVS, "WIN", null);
    assert.deepEqual(activeSignals.map((s) => s.knownTime), ["10:15", "10:30", "10:35", "10:55"]);
});

test("excluir uma operação renumera os rótulos por direção e recalcula o revertendo", () => {
    const all = buildInstagramSignals(bars, DIVS, "WIN", null).allSignals;
    const v1 = all.find((s) => s.label === "V1");
    const { activeSignals } = buildInstagramSignals(bars, DIVS, "WIN", new Set([v1.id]));
    assert.deepEqual(activeSignals.map((s) => s.label), ["C1", "C2", "V1"]);
    // sem V1, o sinal oposto à C1 passa a ser V2 (10:50): C1 sai a 178.725
    assert.equal(activeSignals[0].reverseExitPrice, 178725);
});

test("stop tocado continua sendo a perda realizada no revertendo", () => {
    const b = [
        { time: "10:00", open: 1000, high: 1010, low: 990, close: 1000 },
        { time: "10:05", open: 1000, high: 1005, low: 700, close: 750 },
        { time: "10:10", open: 750, high: 760, low: 740, close: 750 },
    ];
    const d = [{ type: "BULL_DIV", confTime: "10:00", currTime: "10:00", prevTime: "10:00", currPrice: 990, prevPrice: 1000, anchor: "WALL" }];
    const { activeSignals } = buildInstagramSignals(b, d, "WIN", null);
    assert.equal(activeSignals[0].isStopped, true);
    assert.equal(activeSignals[0].reversePts, activeSignals[0].resultPts);
    assert.ok(activeSignals[0].reversePts < 0);
});

test("legenda do post: rótulo C1/V1, melhor ponto e revertendo lado a lado", () => {
    const { activeSignals, summary } = buildInstagramSignals(bars, DIVS, "WIN", null);
    const cap = buildInstagramCaption({
        symKey: "WIN", dateInfo: { short: "30/11/2026", weekday: "Seg" }, activeSignals, summary, handle: "@x",
    });
    assert.match(cap, /• C1 · 10:10 · W Compra .* melhor ponto \+835 pts · revertendo \+125 pts/);
    assert.match(cap, /• V1 · 10:25 · W Venda .* revertendo -585 pts/);
    assert.match(cap, /Total: 4 operações/);
    assert.match(cap, /revertendo no sinal oposto/);
    assert.doesNotMatch(cap, /#1/);
});
