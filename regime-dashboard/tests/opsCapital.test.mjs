// Capital do dia sai das operações do motor único (registro), não das estratégias EST do signals_log (18/12/2026).
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { opsCapital } from "../src/utils/opsLedger.js";

const FIX = path.join(path.dirname(fileURLToPath(import.meta.url)), "fixtures");
const { ledger, bars } = JSON.parse(fs.readFileSync(path.join(FIX, "ops_ledger_WIN_2026-12-16.json"), "utf8"));

test("saída fixa de 16/12: saldo, razão e DD a partir das 4 operações", () => {
    const c = opsCapital(ledger.exits.fixo.ops, bars, "WIN", 1);
    assert.deepEqual(c.rows.map((r) => [r.label, r.pts]), [["V1", 240], ["C2", -280], ["C3", 240], ["V4", 240]]);
    assert.equal(c.totalPts, 440);
    assert.equal(c.totalBrl, 88);
    assert.equal(Number(c.profitFactor.toFixed(2)), 2.57);
    assert.equal(c.maxDdBrl, 56);
    assert.deepEqual(c.points.map((p) => p.time), ["09:00", "10:15", "14:50", "15:45", "16:30"]);
});

test("contratos multiplicam o R$; WDO usa R$ 10 por ponto", () => {
    assert.equal(opsCapital(ledger.exits.fixo.ops, bars, "WIN", 5).totalBrl, 440);
    assert.equal(opsCapital([{ label: "C1", side: 1, status: "ENCERRADA", pts: 2.5, entry_price: 5700, entry_time: "10:00", exit_time: "10:30" }], [], "WDO", 1).totalBrl, 25);
});

test("operação aberta é marcada no último fechamento", () => {
    const ops = [{ label: "V1", side: -1, status: "EM_OPERACAO", entry_price: 1000, entry_time: "10:00" }];
    const c = opsCapital(ops, [{ time: "10:00", close: 1000 }, { time: "10:05", close: 990 }], "WIN", 1);
    assert.equal(c.rows[0].open, true);
    assert.equal(c.totalPts, 10);
    assert.equal(c.rows[0].exitTime, "10:05");
});
