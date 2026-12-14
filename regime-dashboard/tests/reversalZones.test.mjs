import test from "node:test";
import assert from "node:assert/strict";
import { buildReversalBoxes, reversalLabel, visiblePriceRange } from "../src/utils/reversalZones.js";

const W = (price, width, extra = {}) => ({ type: "Wall", price, width, gex: 1e6, ...extra });
const walls = [W(168000, 3), W(172000, 2), W(166000, 1, { gex: 9e6 }), W(174000, 1, { gex: 2e6 }), { type: "GammaFlip", price: 170000 }, { type: "MidWall", price: 169000, width: 2 }];

test("Wall de largura 2 e 3 vira caixa de ±meia-largura; lado pelo preço de referência", () => {
    const b = buildReversalBoxes({ walls, refPx: 170000, symKey: "WIN" });
    const w3 = b.find((x) => x.px === 168000);
    const w2 = b.find((x) => x.px === 172000);
    assert.deepEqual([w3.tier, w3.side, w3.topP, w3.botP], ["W3", "support", 168200, 167800]);
    assert.deepEqual([w2.tier, w2.side, w2.topP, w2.botP], ["W2", "resistance", 172200, 171800]);
    assert.equal(b.some((x) => x.px === 169000 || x.px === 170000), false, "MidWall e FlipWall não viram zona");
    assert.deepEqual(b.map((x) => x.px), [...b.map((x) => x.px)].sort((p, q) => q - p));
});

test("alta volatilidade estende a caixa W2 para fora (resistência para cima, suporte para baixo)", () => {
    const audit = { adaptive_half_width_pts: 200, high_vol_mode: true, extension_beyond_pts: 500 };
    const b = buildReversalBoxes({ walls: [W(172000, 2), W(168000, 2)], refPx: 170000, audit, symKey: "WIN" });
    const res = b.find((x) => x.px === 172000);
    const sup = b.find((x) => x.px === 168000);
    assert.deepEqual([res.topP, res.botP, res.isExtended], [172500, 171800, true]);
    assert.deepEqual([sup.topP, sup.botP], [168200, 167500]);
});

test("sem Wall de largura 2/3 de um lado, entra a W1 de maior |GEX| daquele lado (zona local)", () => {
    const b = buildReversalBoxes({ walls: [W(172000, 2), W(166000, 1, { gex: 9e6 }), W(165000, 1, { gex: 1e6 })], refPx: 170000, symKey: "WIN" });
    const sup = b.find((x) => x.side === "support");
    assert.deepEqual([sup.px, sup.tier, sup.isLocalFallback], [166000, "W1", true]);
    const off = buildReversalBoxes({ walls: [W(172000, 2), W(166000, 1)], refPx: 170000, audit: { w1_fallback_active: false }, symKey: "WIN" });
    assert.equal(off.some((x) => x.side === "support"), false);
});

test("a W1 de reserva respeita o alcance (1,2 × a amplitude de 20 dias)", () => {
    const audit = { range_20d_pts: 1000 };
    const b = buildReversalBoxes({ walls: [W(172000, 2), W(160000, 1)], refPx: 170000, audit, symKey: "WIN" });
    assert.equal(b.some((x) => x.side === "support"), false);
});

test("|GEX| vem da auditoria da data quando existe", () => {
    const audit = { walls_gex_by_date: { "2026-11-25": [[168010, 7e6]] } };
    const [b] = buildReversalBoxes({ walls: [W(168000, 2)], refPx: 170000, audit, symKey: "WIN", dateKey: "2026-11-25" });
    assert.equal(b.absGex, 7e6);
});

test("dólar usa meia-largura de 4 pontos por padrão; faixa visível filtra caixas fora", () => {
    const [b] = buildReversalBoxes({ walls: [W(5.0 * 1000, 2)], refPx: 5100, symKey: "WDO" });
    assert.deepEqual([b.topP, b.botP], [5004, 4996]);
    assert.equal(buildReversalBoxes({ walls: [W(180000, 2)], refPx: 170000, symKey: "WIN", minP: 165000, maxP: 175000 }).length, 0);
});

test("faixa de preço do card e etiqueta pública sem compra/venda", () => {
    const r = visiblePriceRange([{ high: 1000, low: 900 }], false);
    assert.equal(r.minP, 900 - 120 * 0.19);
    assert.deepEqual(visiblePriceRange([], false), { minP: -Infinity, maxP: Infinity });
    const label = reversalLabel({ side: "support", tier: "W2", botP: 167800, topP: 168200 }, 0);
    assert.match(label, /SUPORTE/);
    assert.doesNotMatch(label, /COMPRA|VENDA/);
    assert.match(reversalLabel({ side: "resistance", tier: "W1", isLocalFallback: true, botP: 1, topP: 2 }), /ZONA LOCAL · RESISTÊNCIA · W1/);
});

import { findFreeLabelSpot } from "../src/utils/reversalZones.js";

test("etiqueta da zona desvia de marcador e de pílula em vez de ficar por cima", () => {
    const base = { xFrom: 10, xTo: 410, labelW: 150, labelH: 22, top: 0, bottom: 300, step: 56 };
    // livre: fica na primeira posição da primeira altura
    assert.deepEqual(findFreeLabelSpot({ ...base, ys: [100], obstacles: [] }), { x: 10, y: 100, w: 150, h: 22 });
    // pílula "C1 +520" em cima da posição da esquerda: anda para a direita, na mesma altura
    const blocked = findFreeLabelSpot({ ...base, ys: [100], obstacles: [{ x: 0, y: 95, w: 130, h: 26 }] });
    assert.ok(blocked.x >= 130 && blocked.y === 100, JSON.stringify(blocked));
    // faixa inteira ocupada na primeira altura: usa a segunda
    const second = findFreeLabelSpot({ ...base, ys: [100, 200], obstacles: [{ x: 0, y: 90, w: 420, h: 40 }] });
    assert.equal(second.y, 200);
    // altura fora da área do preço é descartada
    assert.equal(findFreeLabelSpot({ ...base, ys: [-30, 290], obstacles: [] }), null);
    // sem lugar nenhum: some a etiqueta (null)
    assert.equal(findFreeLabelSpot({ ...base, ys: [100], obstacles: [{ x: 0, y: 0, w: 420, h: 300 }] }), null);
});

import { auditFromResponse } from "../src/utils/reversalZones.js";

test("auditoria: aceita o formato direto e o do morning-brief; recusa vazio ou com erro", () => {
    const audit = { ok: true, assets: { WIN: { ok: true, adaptive_half_width_pts: 180 } } };
    assert.equal(auditFromResponse(audit), audit);
    assert.equal(auditFromResponse({ ok: true, eod_walls_audit: audit }), audit);
    assert.equal(auditFromResponse({ ok: true, eod_walls_audit: {} }), null);
    assert.equal(auditFromResponse({ ok: false, error: "x", assets: {} }), null);
    assert.equal(auditFromResponse(null), null);
});
