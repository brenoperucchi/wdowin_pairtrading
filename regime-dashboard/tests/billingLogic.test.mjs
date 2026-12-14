import test from "node:test";
import assert from "node:assert/strict";
import {
    buildCheckoutBody, canSubmitCheckout, errorMessage, formatBrl, isConfirmed, isValidDocument,
    isChoosable, maskDocument, methodNeedsDocument, onlyDigits, planCardState, restrictedMessage,
} from "../src/billing/billingLogic.js";
import { TEXT } from "../src/billing/billingText.js";

const core = { key: "core", name: "CORE", cycle: "MONTHLY", price_cents: 9700, available: true };
const quant = { key: "quant", name: "QUANT", cycle: "MONTHLY", price_cents: 0, available: false };

test("só Pix e boleto pedem CPF/CNPJ; cartão vai direto à página da Asaas", () => {
    assert.equal(methodNeedsDocument("card"), false);
    assert.equal(canSubmitCheckout({ plan: { key: "core", available: true }, method: "card", document: "123", submitting: false }), false);
    assert.equal(canSubmitCheckout({ plan: { key: "core", available: true }, method: "card", document: "", submitting: false }), true);
    assert.equal(buildCheckoutBody({ plan: { key: "core" }, method: "card", document: "111.444.777-35" }).cpf_cnpj, "11144477735");
    assert.equal(buildCheckoutBody({ plan: { key: "core" }, method: "card", document: "" }).cpf_cnpj, undefined);
    assert.equal(methodNeedsDocument("pix"), true);
    assert.equal(methodNeedsDocument("boleto"), true);
});

test("no cartão o documento é opcional: só segue se for válido", () => {
    assert.deepEqual(buildCheckoutBody({ plan: core, method: "card", document: "111.444.777-35" }), { plan: "core", method: "card", cpf_cnpj: "11144477735" });
    assert.deepEqual(buildCheckoutBody({ plan: core, method: "card", document: "123" }), { plan: "core", method: "card" });
    assert.deepEqual(buildCheckoutBody({ plan: core, method: "pix", document: "111.444.777-35" }), { plan: "core", method: "pix", cpf_cnpj: "11144477735" });
});

test("validação de CPF e CNPJ bate com a do servidor", () => {
    assert.equal(isValidDocument("111.444.777-35"), true);
    assert.equal(isValidDocument("11.222.333/0001-81"), true);
    for (const bad of ["", "123", "111.444.777-36", "00000000000", "11.222.333/0001-82", "11111111111111"]) {
        assert.equal(isValidDocument(bad), false, bad);
    }
});

test("máscara de CPF e CNPJ enquanto digita", () => {
    assert.equal(maskDocument("11144477735"), "111.444.777-35");
    assert.equal(maskDocument("1114"), "111.4");
    assert.equal(maskDocument("11222333000181"), "11.222.333/0001-81");
    assert.equal(maskDocument("abc"), "");
    assert.equal(onlyDigits(maskDocument("11222333000181999")), "11222333000181");
});

test("o botão só habilita com plano disponível, meio escolhido e documento válido quando precisa", () => {
    const ok = { plan: core, method: "card", document: "", submitting: false };
    assert.equal(canSubmitCheckout(ok), true);
    assert.equal(canSubmitCheckout({ ...ok, plan: quant }), false);
    assert.equal(canSubmitCheckout({ ...ok, plan: null }), false);
    assert.equal(canSubmitCheckout({ ...ok, submitting: true }), false);
    assert.equal(canSubmitCheckout({ ...ok, method: "pix" }), false);
    assert.equal(canSubmitCheckout({ ...ok, method: "pix", document: "111.444.777-35" }), true);
});

test("estado do cartão do plano espelha a regra do servidor", () => {
    const pro = { ...core, key: "pro" };
    const active = (plan) => ({ plan, active: true });
    assert.equal(planCardState(pro, active("pro")), "current");
    assert.equal(planCardState(core, active("pro")), "included");
    assert.equal(planCardState(pro, active("core")), "upgrade");
    assert.equal(planCardState(core, active("trial")), "subscribe");
    assert.equal(planCardState(core, active("none")), "subscribe");
    assert.equal(planCardState(core, null), "subscribe");
    assert.equal(planCardState(quant, active("pro")), "unavailable");
    // plano suspenso ou vencido: pode assinar de novo, até o mesmo plano
    assert.equal(planCardState(pro, { plan: "pro", active: false }), "subscribe");
});

test("só subscribe e upgrade podem ser escolhidos", () => {
    assert.deepEqual(["subscribe", "upgrade", "current", "included", "unavailable"].map(isChoosable), [true, true, false, false, false]);
});

test("mensagens de erro: código conhecido tem texto próprio, desconhecido usa o detalhe e depois o padrão", () => {
    assert.equal(errorMessage("ALREADY_SUBSCRIBED", "x"), TEXT.errors.ALREADY_SUBSCRIBED);
    assert.equal(errorMessage("OUTRO", "detalhe do servidor"), "detalhe do servidor");
    assert.equal(errorMessage("OUTRO", ""), TEXT.errorFallback);
});

test("a tela de sucesso só libera com plano pago ativo", () => {
    assert.equal(isConfirmed({ active: true, plan: "pro" }), true);
    assert.equal(isConfirmed({ active: true, plan: "trial" }), false);
    assert.equal(isConfirmed({ active: false, plan: "pro" }), false);
    assert.equal(isConfirmed(null), false);
});

test("formatação em reais e mensagem de restrição", () => {
    assert.match(formatBrl(9700), /97,00/);
    assert.equal(restrictedMessage("TRIAL_EXPIRED"), TEXT.restrictedTrial);
    assert.equal(restrictedMessage("SUBSCRIPTION_INACTIVE"), TEXT.restrictedInactive);
});
