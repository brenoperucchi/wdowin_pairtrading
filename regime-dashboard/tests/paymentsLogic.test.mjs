// Lógica pura da tela /admin/payments: filtros na URL, rótulos e formatação.
import test from "node:test";
import assert from "node:assert/strict";
import {
    CATEGORY_LABEL, CATEGORY_TONE, PAGE_SIZE, STATUS_FILTERS,
    billingTypeLabel, chargeStatus, customersQuery, eventStatus, formatDate, formatMoney, isResendable,
    eventsQuery, matchLabel, pageCount, readEventFilter, readPage, readStatusFilter, readTab, readUserId,
} from "../src/admin/paymentsLogic.js";

test("URL editada à mão nunca quebra a tela: valor desconhecido volta ao padrão", () => {
    assert.equal(readTab("events"), "events");
    assert.equal(readTab("qualquer"), "customers");
    assert.equal(readStatusFilter("overdue"), "overdue");
    assert.equal(readStatusFilter("<script>"), "all");
    assert.equal(readEventFilter("failed"), "failed");
    assert.equal(readEventFilter(""), "all");
    assert.equal(readPage("3"), 3);
    for (const bad of ["0", "-2", "abc", "", null, undefined]) assert.equal(readPage(bad), 1, String(bad));
});

test("consulta de clientes: filtro, busca e página viram parâmetros da API", () => {
    assert.equal(customersQuery({ status: "all", q: "", page: 1 }), `limit=${PAGE_SIZE}&offset=0`);
    assert.equal(customersQuery({ status: "overdue", q: "ana", page: 3 }), `category=overdue&q=ana&limit=${PAGE_SIZE}&offset=${2 * PAGE_SIZE}`);
    assert.equal(customersQuery({ status: "not_paying", q: "a b&c", page: 1 }), `category=not_paying&q=a+b%26c&limit=${PAGE_SIZE}&offset=0`);
});

test("quantidade de páginas nunca é menor que 1", () => {
    assert.equal(pageCount(0), 1);
    assert.equal(pageCount(PAGE_SIZE), 1);
    assert.equal(pageCount(PAGE_SIZE + 1), 2);
});

test("todo filtro de situação tem rótulo e toda categoria tem rótulo e tom", () => {
    for (const k of Object.keys(CATEGORY_LABEL)) assert.ok(CATEGORY_TONE[k], k);
    for (const f of STATUS_FILTERS) assert.ok(f === "all" || f === "not_paying" || CATEGORY_LABEL[f], f);
});

test("situação da cobrança da Asaas em português; desconhecida aparece como veio", () => {
    assert.deepEqual(chargeStatus("RECEIVED"), { label: "Pago", tone: "ok" });
    assert.deepEqual(chargeStatus("OVERDUE"), { label: "Vencida", tone: "warn" });
    assert.deepEqual(chargeStatus("NOVO_STATUS"), { label: "NOVO_STATUS", tone: "muted" });
    assert.equal(billingTypeLabel("PIX"), "Pix");
    assert.equal(billingTypeLabel("CREDIT_CARD"), "Cartão");
});

test("só cobrança em aberto e com link pode ser reenviada", () => {
    const base = { invoice_url: "https://x/i/1", status: "PENDING", deleted: false };
    assert.equal(isResendable(base), true);
    assert.equal(isResendable({ ...base, status: "OVERDUE" }), true);
    assert.equal(isResendable({ ...base, status: "RECEIVED" }), false);
    assert.equal(isResendable({ ...base, deleted: true }), false);
    assert.equal(isResendable({ ...base, invoice_url: "" }), false);
    assert.equal(isResendable(null), false);
});

test("avisos de pagamento: falha em destaque", () => {
    assert.equal(eventStatus("failed").tone, "neg");
    assert.equal(eventStatus("processed").label, "Processado");
    assert.equal(eventStatus("skipped").label, "Sem efeito");
});

test("data sem deslocar o dia por fuso e dinheiro em reais", () => {
    assert.equal(formatDate("2026-12-01"), "01/12/2026");
    assert.equal(formatDate("2026-12-01T00:30:00+00:00"), "01/12/2026");
    assert.equal(formatDate(null), "—");
    assert.match(formatMoney(97), /97,00/);
    assert.equal(formatMoney("x"), "—");
});

test("filtro de avisos por cliente: id válido vira user_id; lixo na URL é ignorado", () => {
    assert.equal(readUserId("7"), 7);
    for (const bad of ["0", "-1", "abc", "", null, undefined]) assert.equal(readUserId(bad), 0, String(bad));
    assert.equal(eventsQuery({ status: "all", user: 0 }), "limit=200");
    assert.equal(eventsQuery({ status: "failed", user: 7 }), "status=failed&user_id=7&limit=200");
});

test("como o aviso foi ligado ao cliente", () => {
    assert.equal(matchLabel("reference"), "pela referência da cobrança");
    assert.equal(matchLabel("subscription"), "pela assinatura");
    assert.equal(matchLabel(""), "");
});
