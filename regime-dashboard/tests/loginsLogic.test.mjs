// Lógica pura da mudança de plano em /admin/users.
import test from "node:test";
import assert from "node:assert/strict";
import { DEFAULT_PLAN_DAYS, blockMessage, clampDays, paymentsLinkFor, planChangeBody, readPlanUser } from "../src/admin/loginsLogic.js";
import { CATEGORY_LABEL, CATEGORY_TONE } from "../src/admin/paymentsLogic.js";

test("todo motivo de bloqueio do servidor tem mensagem; sem bloqueio não há mensagem", () => {
    for (const code of ["ASAAS_ACTIVE", "ADMIN_PLAN", "BLOCKED"]) assert.ok(blockMessage(code).length > 10, code);
    assert.match(blockMessage("ASAAS_ACTIVE"), /Asaas/);
    assert.equal(blockMessage(""), "");
    assert.equal(blockMessage(undefined), "");
});

test("?plan_user= inválido na URL fecha o formulário em vez de quebrar", () => {
    assert.equal(readPlanUser("5"), 5);
    for (const bad of ["0", "-3", "x", "", null, undefined]) assert.equal(readPlanUser(bad), 0, String(bad));
});

test("validade em dias fica entre 1 e 365", () => {
    assert.equal(clampDays("20"), 20);
    assert.equal(clampDays("0"), 1);
    assert.equal(clampDays("99999"), 365);
    assert.equal(clampDays("abc"), DEFAULT_PLAN_DAYS);
});

test("corpo da mudança de plano só aceita plano liberado pelo servidor e nunca admin", () => {
    const ok = ["trial", "core", "pro", "quant"];
    assert.deepEqual(planChangeBody({ plan: "pro", days: "20", reason: "  parceiro " }, ok), { plan: "pro", days: 20, reason: "parceiro" });
    assert.equal(planChangeBody({ plan: "admin", days: 30 }, ok), null);
    assert.equal(planChangeBody({ plan: "", days: 30 }, ok), null);
    assert.equal(planChangeBody({ plan: "pro", days: 30 }, []), null);
});

test("link para Pagamentos leva o e-mail (com caracteres especiais) e o cliente aberto", () => {
    assert.equal(paymentsLinkFor({ id: 7, email: "a+b@x.com" }), "/admin/payments?q=a%2Bb%40x.com&customer=7");
});

test("plano manual tem rótulo e tom na tela de pagamentos", () => {
    assert.equal(CATEGORY_LABEL.manual, "Plano manual");
    assert.ok(CATEGORY_TONE.manual);
});
