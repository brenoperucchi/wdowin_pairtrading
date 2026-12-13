// Card do Instagram: operações com rótulo de letra da direção + número único em sequência (C1, V2, C3, V4).
// Dados reais: barras M5 do WIN em 30/11/2026 e as 4 divergências que o card mostrou nesse dia.
// Antes, as operações eram numeradas 1..4 sem letra (uma compra e a venda seguinte pareciam entrada e saída da
// mesma operação) e, numa segunda versão, a contagem era por direção (C1 e V1 pareciam a mesma operação).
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

test("rótulos: letra da direção + número único em sequência (C1, V2, C3, V4)", () => {
    const { activeSignals } = buildInstagramSignals(bars, DIVS, "WIN", null);
    assert.deepEqual(activeSignals.map((s) => s.label), ["C1", "V2", "C3", "V4"]);
    assert.deepEqual(activeSignals.map((s) => s.entryTime), ["10:10", "10:25", "10:30", "10:50"]);
    assert.equal(new Set(activeSignals.map((s) => s.label.slice(1))).size, activeSignals.length);
});

test("os pontos de cada operação continuam o melhor ponto (+835, +155, +610, +740)", () => {
    const { activeSignals, summary } = buildInstagramSignals(bars, DIVS, "WIN", null);
    assert.deepEqual(activeSignals.map((s) => s.mfePts), [835, 155, 610, 740]);
    assert.equal(summary.netPts, 2340);
});

test("ciente: a barra M5 só fecha 5 min depois do horário que ela carrega", () => {
    const { activeSignals } = buildInstagramSignals(bars, DIVS, "WIN", null);
    assert.deepEqual(activeSignals.map((s) => s.knownTime), ["10:15", "10:30", "10:35", "10:55"]);
});

test("excluir uma operação renumera a sequência", () => {
    const all = buildInstagramSignals(bars, DIVS, "WIN", null).allSignals;
    const v2 = all.find((s) => s.label === "V2");
    const { activeSignals } = buildInstagramSignals(bars, DIVS, "WIN", new Set([v2.id]));
    assert.deepEqual(activeSignals.map((s) => s.label), ["C1", "C2", "V3"]);
    // sem a V2, o sinal oposto à C1 passa a ser a V4 antiga (10:50): janela da C1 vai até ali
    assert.equal(activeSignals[0].windowEndTime, "10:50");
});

test("stop tocado continua sendo a perda da operação", () => {
    const b = [
        { time: "10:00", open: 1000, high: 1010, low: 990, close: 1000 },
        { time: "10:05", open: 1000, high: 1005, low: 700, close: 750 },
        { time: "10:10", open: 750, high: 760, low: 740, close: 750 },
    ];
    const d = [{ type: "BULL_DIV", confTime: "10:00", currTime: "10:00", prevTime: "10:00", currPrice: 990, prevPrice: 1000, anchor: "WALL" }];
    const { activeSignals } = buildInstagramSignals(b, d, "WIN", null);
    assert.equal(activeSignals[0].isStopped, true);
    assert.ok(activeSignals[0].resultPts < 0);
});

test("legenda do post: rótulo, melhor ponto e total, sem 'revertendo'", () => {
    const { activeSignals, summary } = buildInstagramSignals(bars, DIVS, "WIN", null);
    const cap = buildInstagramCaption({
        symKey: "WIN", dateInfo: { short: "30/11/2026", weekday: "Seg" }, activeSignals, summary, handle: "@x",
    });
    assert.match(cap, /• C1 · 10:10 · W Compra .* maior movimento a favor \(hipotético\) \+835 pts/);
    assert.match(cap, /• V2 · 10:25 · W Venda .* maior movimento a favor \(hipotético\) \+155 pts/);
    assert.match(cap, /Total: 4 sinais/);
    assert.doesNotMatch(cap, /evertendo/);
    assert.doesNotMatch(cap, /#1/);
});
