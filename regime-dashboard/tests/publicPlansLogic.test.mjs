import test from "node:test";
import assert from "node:assert/strict";
import { buildPlanCards, cycleLabel, formatPriceCents, founderState, subscribeHref, PLAN_COPY, DISCLAIMER } from "../src/billing/publicPlansLogic.js";

test("preço em centavos vira reais no formato brasileiro", () => {
    assert.equal(formatPriceCents(9999), "R$ 99,99");
    assert.equal(formatPriceCents(19999), "R$ 199,99");
    assert.equal(formatPriceCents(29999), "R$ 299,99");
    assert.equal(formatPriceCents(100000), "R$ 1.000,00");
    assert.equal(formatPriceCents(500), "R$ 5,00");
    assert.equal(formatPriceCents(null), "");
    assert.equal(formatPriceCents(0), "");
    assert.equal(cycleLabel("MONTHLY"), "/mês");
    assert.equal(cycleLabel("YEARLY"), "/ano");
});

test("os cartões seguem a ordem Core, Pro, Quant e plano sem preço fica indisponível", () => {
    const cards = buildPlanCards([
        { key: "quant", cycle: "MONTHLY", price_cents: null, available: false },
        { key: "core", cycle: "MONTHLY", price_cents: 9999, available: true },
        { key: "pro", cycle: "MONTHLY", price_cents: 19999, available: true },
        { key: "desconhecido", price_cents: 100, available: true },
    ]);
    assert.deepEqual(cards.map((c) => c.key), ["core", "pro", "quant"]);
    assert.deepEqual(cards.map((c) => c.price), ["R$ 99,99", "R$ 199,99", ""]);
    assert.deepEqual(cards.map((c) => c.available), [true, true, false]);
    assert.equal(cards[1].highlight, true);
});

test("plano marcado como disponível mas sem preço não é vendido", () => {
    const [c] = buildPlanCards([{ key: "core", cycle: "MONTHLY", price_cents: null, available: true }]);
    assert.equal(c.available, false);
});

test("contador da Lista de Fundadores", () => {
    assert.deepEqual(
        (({ show, taken, remaining, percent, headline, detail }) => ({ show, taken, remaining, percent, headline, detail }))(founderState({ limit: 100, taken: 37 })),
        { show: true, taken: 37, remaining: 63, percent: 37, headline: "37 de 100 vagas de Fundador preenchidas", detail: "Restam 63 vagas." },
    );
    assert.equal(founderState({ limit: 100, taken: 99 }).detail, "Resta 1 vaga.");
    const full = founderState({ limit: 100, taken: 140 });
    assert.equal(full.taken, 100);
    assert.equal(full.open, false);
    assert.equal(full.headline, "As 100 vagas de Fundador foram preenchidas");
    assert.equal(founderState({ limit: 100, taken: 0 }).percent, 0);
    assert.equal(founderState({ unavailable: true }).show, false);
    assert.equal(founderState(null).show, false);
});

test("botão Assinar leva ao wizard com o plano e a campanha; texto não promete resultado", () => {
    assert.equal(subscribeHref("pro"), "/subscribe?plan=pro");
    assert.equal(subscribeHref("pro", "", "?utm_source=ig&x=1"), "/subscribe?plan=pro&utm_source=ig");
    const all = JSON.stringify(PLAN_COPY) + DISCLAIMER;
    assert.doesNotMatch(all, /robô|garant|lucro certo|sem risco/i);
    assert.match(DISCLAIMER, /indicador de apoio/);
});

test("texto e destaque vêm do servidor quando o admin preencheu; o fixo cobre o que ficou em branco", () => {
    const cards = buildPlanCards([
        { key: "core", name: "CORE", cycle: "MONTHLY", price_cents: 9999, available: true, tagline: "", features: [], highlight: true, promo_label: "Black Friday" },
        { key: "pro", name: "Pro Plus", cycle: "MONTHLY", price_cents: 19999, available: true, tagline: "Novo texto", features: ["Item A"], highlight: false, promo_label: "" },
    ]);
    const core = cards.find((c) => c.key === "core");
    const pro = cards.find((c) => c.key === "pro");
    assert.equal(core.name, "Core");                        // nome padrão do servidor (CORE) não sobrescreve o texto da vitrine
    assert.equal(core.features.length > 0, true);           // lista vazia: usa o texto fixo
    assert.deepEqual([core.highlight, core.promoLabel], [true, "Black Friday"]);
    assert.deepEqual([pro.name, pro.tagline, pro.features, pro.highlight], ["Pro Plus", "Novo texto", ["Item A"], false]);
});

test("sem destaque no servidor, vale o destaque padrão do texto fixo", () => {
    const cards = buildPlanCards([{ key: "pro", name: "PRO", cycle: "MONTHLY", price_cents: 19999, available: true }]);
    assert.equal(cards[0].highlight, true);
});

test("o benefício do Fundador promete só o preço travado e diz o que acontece ao cancelar", async () => {
    const { founderBenefit } = await import("../src/billing/publicPlansLogic.js");
    const t = founderBenefit(100);
    assert.match(t, /100 primeiros assinantes mantêm o preço de hoje/);
    assert.match(t, /cancela e volta/);
    assert.doesNotMatch(t, /desconto|grátis|vitalício/i);
});

test("recursos marcados no plano aparecem primeiro na vitrine, sem repetir os itens escritos à mão", async () => {
    const { mergeFeatures } = await import("../src/billing/publicPlansLogic.js");
    assert.deepEqual(mergeFeatures(["Cockpit", "Raio-X"], ["Walls ao vivo", "cockpit", " "]), ["Cockpit", "Raio-X", "Walls ao vivo"]);
    assert.deepEqual(mergeFeatures(undefined, ["a"]), ["a"]);
    const [c] = buildPlanCards([{ key: "pro", name: "PRO", cycle: "MONTHLY", price_cents: 19999, available: true, features: ["Walls"], access: ["Radar Opções"] }]);
    assert.deepEqual(c.features, ["Radar Opções", "Walls"]);
});

test("sem recurso marcado e sem item escrito, o plano não mostra lista (nada de texto fixo)", () => {
    const [novo] = buildPlanCards([{ key: "core", name: "CORE", cycle: "MONTHLY", price_cents: 9900, available: true, features: [], access: [] }]);
    assert.deepEqual(novo.features, []);
    const [antigo] = buildPlanCards([{ key: "core", name: "CORE", cycle: "MONTHLY", price_cents: 9900, available: true, features: [] }]);
    assert.deepEqual(antigo.features, PLAN_COPY.core.features);
});
