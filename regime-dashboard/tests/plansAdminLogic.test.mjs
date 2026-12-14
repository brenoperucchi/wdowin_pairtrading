import test from "node:test";
import assert from "node:assert/strict";
import { buildPlanPatch, draftError, featuresFromText, isPlanDirty, planStatus, planToDraft } from "../src/admin/plansAdminLogic.js";

const saved = { key: "core", name: "CORE", cycle: "MONTHLY", price_cents: 9999, enabled: true, tagline: "x", features: ["a", "b"], highlight: false, promo_label: "", sellable: true };

test("rascunho espelha o plano salvo e não está sujo", () => {
    const d = planToDraft(saved);
    assert.deepEqual([d.price, d.featuresText, d.enabled], ["99,99", "a\nb", true]);
    assert.equal(isPlanDirty(d, saved), false);
    assert.deepEqual(buildPlanPatch(d, saved), { patch: {} });
});

test("o patch leva só o que mudou", () => {
    const d = { ...planToDraft(saved), price: "129,90", promo_label: " Black Friday ", featuresText: "a\n\n b \nc", highlight: true };
    assert.deepEqual(buildPlanPatch(d, saved).patch, { price_cents: 12990, promo_label: "Black Friday", features: ["a", "b", "c"], highlight: true });
});

test("preço vazio tira o plano da venda (price_cents null)", () => {
    assert.deepEqual(buildPlanPatch({ ...planToDraft(saved), price: "" }, saved).patch, { price_cents: null });
});

test("desativar manda enabled false e mantém o preço", () => {
    assert.deepEqual(buildPlanPatch({ ...planToDraft(saved), enabled: false }, saved).patch, { enabled: false });
});

test("validações de preenchimento", () => {
    const d = planToDraft(saved);
    assert.match(draftError({ ...d, price: "abc" }), /Valor inválido/);
    assert.match(draftError({ ...d, tagline: "x".repeat(121) }), /frase/);
    assert.match(draftError({ ...d, featuresText: Array(9).fill("i").join("\n") }), /No máximo 8/);
    assert.match(draftError({ ...d, promo_label: "x".repeat(31) }), /promoção/);
    assert.equal(draftError(d), "");
    assert.ok(buildPlanPatch({ ...d, price: "abc" }, saved).error);
});

test("situação do plano", () => {
    assert.deepEqual(planStatus(saved), { label: "À venda", tone: "ok" });
    assert.equal(planStatus({ ...saved, promo_label: "Black Friday" }).label, "À venda · Black Friday");
    assert.equal(planStatus({ ...saved, sellable: false, enabled: false }).label, "Desativado");
    assert.equal(planStatus({ ...saved, sellable: false, price_cents: null }).tone, "warn");
    assert.deepEqual(featuresFromText(" a \n\nb"), ["a", "b"]);
});

test("dias do teste grátis: inteiro de 1 a 30", async () => {
    const { parseTrialDays, trialDaysError } = await import("../src/admin/plansAdminLogic.js");
    assert.equal(parseTrialDays("7"), 7);
    assert.equal(parseTrialDays(" 30 "), 30);
    for (const bad of ["", "0", "31", "-1", "7,5", "abc", "1000"]) assert.equal(parseTrialDays(bad), null, bad);
    assert.match(trialDaysError("0"), /1 a 30/);
    assert.equal(trialDaysError("7"), "");
});
