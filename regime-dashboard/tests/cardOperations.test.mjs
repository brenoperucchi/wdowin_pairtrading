// Card do Instagram e legenda a partir do motor único (core/div_ops_ledger.py), via src/utils/opsLedger.js.
// Registro real do WIN em 16/12/2026, gerado pelo motor Python (mesmo resultado do estudo de regras de entrada).
// Antes o card mostrava o "melhor ponto" (hipotético, não executável); agora mostra a saída real de cada operação.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { buildInstagramCaption } from "../src/utils/instagramSignalMetrics.js";
import { describeOpsRule, ledgerToSignals } from "../src/utils/opsLedger.js";

const FIX = path.join(path.dirname(fileURLToPath(import.meta.url)), "fixtures");
const { ledger, bars } = JSON.parse(fs.readFileSync(path.join(FIX, "ops_ledger_WIN_2026-12-16.json"), "utf8"));
const dateInfo = { short: "16/12/2026", weekday: "Qua" };

test("saída fixa: rótulos, entradas e resultado real de cada operação", () => {
    const { activeSignals, summary } = ledgerToSignals(ledger, "fixo", bars, "WIN");
    assert.deepEqual(activeSignals.map((s) => s.label), ["V1", "C2", "C3", "V4"]);
    assert.deepEqual(activeSignals.map((s) => s.entryTime), ["10:15", "14:45", "15:10", "16:05"]);
    assert.deepEqual(activeSignals.map((s) => s.resultPts), [240, -280, 240, 240]);
    assert.deepEqual(activeSignals.map((s) => s.exitReason), ["alvo", "stop", "alvo", "alvo"]);
    assert.equal(summary.netPts, 440);
    assert.equal(summary.winCount, 3);
    assert.equal(summary.lossCount, 1);
});

test("stop do card + oposto: saída negativa sem stop continua negativa (não vira 'sem desfecho')", () => {
    const { activeSignals, summary } = ledgerToSignals(ledger, "card_op", bars, "WIN");
    assert.deepEqual(activeSignals.map((s) => [s.label, s.exitReason, s.resultPts]), [["V1", "oposto", 70], ["C2", "oposto", 605], ["V3", "stop", -315]]);
    assert.equal(summary.netPts, 360);
    assert.equal(summary.bestSignal.label, "C2");
});

test("excluir uma operação do card não renumera e recalcula o total", () => {
    const all = ledgerToSignals(ledger, "fixo", bars, "WIN").allSignals;
    const c2 = all.find((s) => s.label === "C2");
    const { activeSignals, summary } = ledgerToSignals(ledger, "fixo", bars, "WIN", new Set([c2.id]));
    assert.deepEqual(activeSignals.map((s) => s.label), ["V1", "C3", "V4"]);
    assert.equal(summary.netPts, 720);
});

test("operação ainda aberta usa o último fechamento e aparece como em operação", () => {
    const led = JSON.parse(JSON.stringify(ledger));
    const op = led.exits.fixo.ops[3];
    op.status = "EM_OPERACAO";
    for (const k of ["exit_time", "exit_price", "exit_reason", "pts", "pts_net"]) delete op[k];
    const upTo = bars.filter((b) => b.time <= "16:15");
    const { activeSignals, summary } = ledgerToSignals(led, "fixo", upTo, "WIN");
    const v4 = activeSignals[3];
    assert.equal(v4.isOpen, true);
    assert.equal(v4.resultPts, Math.round(-(upTo[upTo.length - 1].close - op.entry_price)));
    assert.equal(summary.openCount, 1);
    assert.equal(summary.netPts, 200); // só as encerradas
    const cap = buildInstagramCaption({ symKey: "WIN", dateInfo, activeSignals, summary, handle: "@x" });
    assert.match(cap, /• V4 · 16:05 .* em operação/);
    assert.match(cap, /1 em operação/);
});

test("legenda do post: saída real, total e regra; nada de 'hipotético' ou 'maior movimento'", () => {
    const { activeSignals, summary } = ledgerToSignals(ledger, "fixo", bars, "WIN");
    const cap = buildInstagramCaption({ symKey: "WIN", dateInfo, activeSignals, summary, handle: "@x", ruleText: describeOpsRule("WIN", "fixo") });
    assert.match(cap, /• V1 · 10:15 · .*Venda .* → Alvo \+240 pts/);
    assert.match(cap, /• C2 · 14:45 · .*Compra .* → Stop -280 pts/);
    assert.match(cap, /Total: 4 operações \(3 positivas, 1 negativa\) · Resultado do dia: \+440 pts/);
    assert.match(cap, /stop 280 pts, alvo 240 pts/);
    assert.doesNotMatch(cap, /hipot|maior movimento|melhor ponto/i);
});
