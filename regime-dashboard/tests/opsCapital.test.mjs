// Capital do dia sai das operações do motor único (registro), não das estratégias EST do signals_log (18/12/2026).
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { opsCapital, opsCapitalDay, opsExcursion } from "../src/utils/opsLedger.js";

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

// Capital do dia com escolha de estratégia, ordem de horário e MFE/MAE (pedido do Breno, 18/12/2026)
test("todas as estratégias: soma as duas saídas, curva na ordem de fechamento, lista das mais novas para as mais antigas", () => {
    const c = opsCapitalDay(ledger, bars, "WIN", 1, "todas", "desc");
    assert.equal(c.count, 7);
    assert.equal(c.totalPts, 800);
    assert.equal(c.totalBrl, 160);
    assert.equal(c.byStrategy.card_op.pts, 360);
    assert.equal(c.byStrategy.fixo.pts, 440);
    assert.deepEqual(c.rows.map((r) => `${r.strategy}:${r.label}@${r.entryTime}`), [
        "Estratégia 1:V3@16:05", "Estratégia 2:V4@16:05", "Estratégia 1:C2@15:10", "Estratégia 2:C3@15:10",
        "Estratégia 2:C2@14:45", "Estratégia 1:V1@10:15", "Estratégia 2:V1@10:15",
    ]);
    const times = c.points.map((p) => p.time);
    assert.deepEqual(times, [...times].sort());
    assert.equal(c.points.at(-1).pts, 800);
});

test("uma estratégia só e ordem das mais antigas primeiro", () => {
    const c = opsCapitalDay(ledger, bars, "WIN", 1, "card_op", "asc");
    assert.deepEqual(c.rows.map((r) => r.label), ["V1", "C2", "V3"]);
    assert.equal(c.totalPts, 360);
    assert.equal(Number(c.winRate.toFixed(2)), 0.67);
    assert.deepEqual([...new Set(opsCapitalDay(ledger, bars, "WDO", 1, "todas").rows.map((r) => r.exitId))], ["card_op"]);
    assert.deepEqual(opsCapitalDay(null, bars, "WIN").rows, []);
});

test("MFE e MAE: alvo e stop limitam o lado que fechou na barra da saída", () => {
    const fixo = Object.fromEntries(ledger.exits.fixo.ops.map((o) => [o.label, o]));
    const alvo = opsExcursion(fixo.V1, bars);
    assert.equal(alvo.mfe, 240);
    assert.ok(alvo.mae <= 0);
    assert.equal(opsExcursion(fixo.C2, bars).mae, -280);
    const aberta = opsExcursion({ side: 1, status: "EM_OPERACAO", entry_price: 1000, entry_time: "10:00" },
        [{ time: "10:00", high: 1030, low: 990 }, { time: "10:05", high: 1050, low: 1010 }], "10:05");
    assert.deepEqual(aberta, { mfe: 50, mae: -10 });
});
