import test from "node:test";
import assert from "node:assert/strict";
import {
    auditLine, buildSaveBody, centsToField, changedPlans, environmentLabel, errorMessage, isDirty, isProductionKey,
    parsePriceToCents, plansToDraft,
} from "../src/admin/asaasLogic.js";

test("preço em reais vira centavos, com vírgula, ponto ou R$", () => {
    assert.equal(parsePriceToCents("97"), 9700);
    assert.equal(parsePriceToCents("97,00"), 9700);
    assert.equal(parsePriceToCents("97.5"), 9750);
    assert.equal(parsePriceToCents("R$ 1.997,50"), 199750);
    assert.equal(parsePriceToCents("0"), null);
    assert.equal(parsePriceToCents(""), null);
    assert.equal(parsePriceToCents("abc"), null);
    assert.equal(parsePriceToCents("97,555"), null);
});

test("centavos voltam para o campo no formato brasileiro", () => {
    assert.equal(centsToField(9700), "97,00");
    assert.equal(centsToField(199750), "1.997,50");
    assert.equal(centsToField(null), "");
});

test("segredo em branco não entra no corpo (mantém o salvo)", () => {
    const r = buildSaveBody({ form: { asaas_api_key: "", asaas_webhook_token: "", app_base_url: "https://x.com" }, plansDraft: {}, savedPlans: {} });
    assert.deepEqual(r.body, { app_base_url: "https://x.com" });
});

test("nada preenchido = nada para salvar", () => {
    const r = buildSaveBody({ form: { asaas_api_key: "  " }, plansDraft: plansToDraft({}), savedPlans: {} });
    assert.equal(r.error, "Nada para salvar.");
    assert.equal(isDirty({ form: {}, plansDraft: plansToDraft({}), savedPlans: {} }), false);
});

test("só os planos que mudaram vão ao servidor; preço vazio tira da venda", () => {
    const saved = { core: { price_cents: 9700, cycle: "MONTHLY" }, pro: { price_cents: 19700, cycle: "MONTHLY" } };
    const draft = plansToDraft(saved);
    draft.core.price = "";            // tirar CORE da venda
    draft.pro.cycle = "YEARLY";       // mudar o ciclo do PRO
    draft.quant.price = "497,00";     // pôr o QUANT à venda
    const r = changedPlans(draft, saved);
    assert.deepEqual(r.plans, { core: {}, pro: { price_cents: 19700, cycle: "YEARLY" }, quant: { price_cents: 49700, cycle: "MONTHLY" } });
});

test("preço digitado errado bloqueia com mensagem do plano", () => {
    const draft = plansToDraft({});
    draft.pro.price = "dezenove";
    const r = buildSaveBody({ form: {}, plansDraft: draft, savedPlans: {} });
    assert.match(r.error, /PRO/);
});

test("confirmação de produção só vai no corpo quando marcada", () => {
    const base = { form: { asaas_api_key: "$aact_prod_x" }, plansDraft: plansToDraft({}), savedPlans: {} };
    assert.equal(buildSaveBody(base).body.confirm_production, undefined);
    assert.equal(buildSaveBody({ ...base, confirmProduction: true }).body.confirm_production, true);
});

test("reconhece chave de produção e de sandbox", () => {
    assert.equal(isProductionKey("$aact_prod_abc"), true);
    assert.equal(isProductionKey("$aact_hmlg_abc"), false);
    assert.equal(isProductionKey("qualquer"), false);
});

test("rótulo do ambiente", () => {
    assert.equal(environmentLabel("production").label, "PRODUÇÃO");
    assert.equal(environmentLabel("sandbox").label, "SANDBOX");
    assert.equal(environmentLabel(null).label, "SEM CHAVE");
});

test("histórico legível, sem valor de segredo", () => {
    assert.equal(auditLine({ actor: "ana@mw.com", action: "alterada", key: "asaas_api_key", detail: "final 1111" }), "ana@mw.com alterou a chave da API (final 1111)");
    assert.equal(auditLine({ actor: "admin_api", action: "removida", key: "asaas_webhook_token", detail: "" }), "admin_api removeu o token do webhook");
});

test("erro CONFIRM_PRODUCTION é reconhecido pelo código, não pelo texto", () => {
    const e = new Error("qualquer texto"); e.code = "CONFIRM_PRODUCTION";
    assert.equal(errorMessage(e), "confirm_production");
    assert.equal(errorMessage(new Error("Falhou")), "Falhou");
});

test("Requisições: resultado, título e URL do filtro", async () => {
    const { outcomeInfo, requestTitle, requestsUrl, directionLabel } = await import("../src/admin/asaasLogic.js");
    assert.deepEqual(outcomeInfo({ outcome: "invalid_token", status_code: 401 }), { tone: "neg", label: "Token recusado" });
    assert.deepEqual(outcomeInfo({ outcome: "processed", status_code: 200 }), { tone: "ok", label: "Processado" });
    assert.equal(outcomeInfo({ outcome: "", status_code: 502 }).tone, "neg");
    assert.equal(outcomeInfo({ outcome: "", status_code: 0 }).tone, "neg");
    assert.equal(outcomeInfo({ outcome: "", status_code: 200 }).tone, "ok");
    assert.equal(requestTitle({ direction: "in", event_type: "PAYMENT_RECEIVED" }), "PAYMENT_RECEIVED");
    assert.equal(requestTitle({ direction: "in", event_type: "" }), "Aviso da Asaas");
    assert.equal(requestTitle({ direction: "out", method: "POST", path: "/v3/customers" }), "POST /v3/customers");
    assert.equal(directionLabel("in"), "Recebida");
    assert.equal(requestsUrl(""), "/billing/asaas/requests?limit=100");
    assert.equal(requestsUrl("in"), "/billing/asaas/requests?limit=100&direction=in");
    assert.equal(requestsUrl("errors"), "/billing/asaas/requests?limit=100&errors=true");
});
