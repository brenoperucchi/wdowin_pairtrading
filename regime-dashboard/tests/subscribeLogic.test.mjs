import test from "node:test";
import assert from "node:assert/strict";
import { chosenPlanKey, readUtm, signupBody, signupError, subscribeHref, validateSignup, wizardStep } from "../src/billing/subscribeLogic.js";

const GOOD = { full_name: "Fulano de Tal", email: "fulano@exemplo.com.br", phone: "(11) 98765-4321", password: "senha-forte-1", accept_terms: true };

test("quem já tem sessão cai direto no pagamento; os demais começam pela conta", () => {
    assert.equal(wizardStep({ loggedIn: true }), "payment");
    assert.equal(wizardStep({ loggedIn: false }), "account");
});

test("plano da URL só vale se existir e estiver à venda", () => {
    const plans = [{ key: "core", available: true }, { key: "pro", available: true }, { key: "quant", available: false }];
    assert.equal(chosenPlanKey("PRO", plans), "pro");
    assert.equal(chosenPlanKey("quant", plans), "");
    assert.equal(chosenPlanKey("nada", plans), "");
    assert.equal(chosenPlanKey("", plans), "");
    assert.equal(chosenPlanKey("pro", null), "");
});

test("validação do cadastro", () => {
    assert.deepEqual(validateSignup(GOOD), {});
    assert.deepEqual(Object.keys(validateSignup({})).sort(), ["accept_terms", "email", "full_name", "password", "phone"]);
    assert.ok(validateSignup({ ...GOOD, phone: "123" }).phone);
    assert.deepEqual(validateSignup({ ...GOOD, phone: "+55 11 98765-4321" }), {});
    assert.ok(validateSignup({ ...GOOD, password: "curta" }).password);
    assert.ok(validateSignup({ ...GOOD, email: "x@y" }).email);
    assert.ok(validateSignup({ ...GOOD, accept_terms: false }).accept_terms);
});

test("corpo do cadastro leva plano, termos e campanha", () => {
    const b = signupBody(GOOD, { plan: "pro", termsVersion: "2026.11", deviceFp: "fp", utm: { utm_source: "ig" } });
    assert.equal(b.plan, "pro");
    assert.equal(b.terms_version, "2026.11");
    assert.equal(b.accept_terms, true);
    assert.equal(b.utm_source, "ig");
    assert.equal(b.full_name, "Fulano de Tal");
});

test("conta já existente manda para o login; erro desconhecido usa a mensagem do servidor", () => {
    assert.equal(signupError("ACCOUNT_EXISTS").switchToLogin, true);
    assert.equal(signupError("PHONE_IN_USE").switchToLogin, false);
    assert.match(signupError("PHONE_IN_USE").message, /WhatsApp/);
    assert.equal(signupError("INVALID_EMAIL", "E-mail ruim").message, "E-mail ruim");
    assert.match(signupError("X", "").message, /Não foi possível/);
});

test("campanha e plano sobrevivem na URL", () => {
    assert.deepEqual(readUtm("?plan=pro&utm_source=ig&utm_campaign=bf&x=1"), { utm_source: "ig", utm_medium: "", utm_campaign: "bf", ref: "" });
    assert.equal(subscribeHref("pro"), "/subscribe?plan=pro");
    assert.equal(subscribeHref("pro", "", { utm_source: "ig", ref: "" }), "/subscribe?plan=pro&utm_source=ig");
});
