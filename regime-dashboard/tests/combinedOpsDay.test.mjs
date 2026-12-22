// Carteira combinada da visão dupla (22/12/2026): só o registro congelado, WIN (E1+E2) + WDO (E1), 1 contrato.
import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { combinedOpsDay } from "../src/utils/combinedOps.js";

const op = (o) => ({ label: "C1", side: 1, entry_time: "2026-12-22T10:20:00", entry_price: 100, status: "ENCERRADA", ...o });

test("soma WIN e WDO em reais, abertas pelo último preço", () => {
    const win = { exits: { card_op: { ops: [op({ status: "EM_OPERACAO" })] }, fixo: { ops: [op({ pts: 240, exit_time: "2026-12-22T10:25:00", exit_reason: "alvo" })] } } };
    const wdo = { exits: { card_op: { ops: [op({ label: "V1", side: -1, pts: -3, exit_time: "2026-12-22T11:00:00", exit_reason: "stop" })] } } };
    const winBars = [{ time: "10:30", close: 150 }];
    const d = combinedOpsDay(win, wdo, winBars, []);
    assert.equal(d.winBrl, (240 + 50) * 0.2);
    assert.equal(d.wdoBrl, -3 * 10);
    assert.equal(d.totalBrl, d.winBrl + d.wdoBrl);
    assert.equal(d.count, 3);
    assert.equal(d.open, 1);
    assert.equal(d.points.at(-1).open, true);
});

test("sem registro: tudo zero, sem quebrar", () => {
    const d = combinedOpsDay(null, null, [], []);
    assert.equal(d.totalBrl, 0);
    assert.equal(d.count, 0);
    assert.equal(d.points.length, 1);
});

test("o card fica na visão dupla, fora do manual", () => {
    const panel = fs.readFileSync(new URL("../src/components/IntradayCompassPanel.jsx", import.meta.url), "utf8");
    assert.match(panel, /\{!isManualHost && \(\s*<CombinedOpsDayCard/);
});
