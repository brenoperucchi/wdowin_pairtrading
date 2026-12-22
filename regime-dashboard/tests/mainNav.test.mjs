import test from "node:test";
import assert from "node:assert/strict";
import { mainNavItems, activeNavKey } from "../src/utils/mainNav.js";

const all = () => true;
const keys = (c) => mainNavItems(c).map((i) => i.key);

// Issue #8 (22/12/2026): Raio-X e Stat-Arb saíram da barra do topo; o admin chega neles por /admin/sitemap.
test("admin vê Magic Walls, Radar e Administração (sem Assinatura, sem Raio-X e Stat-Arb)", () => {
    assert.deepEqual(keys({ isAdmin: true, restricted: false, canUse: all }), ["charts", "radar-opcoes", "admin"]);
});

test("usuário comum vê Assinatura no lugar de Administração", () => {
    const k = keys({ isAdmin: false, restricted: false, canUse: all });
    assert.equal(k.at(-1), "subscription");
    assert.ok(!k.includes("admin"));
});

test("sessão restrita não vê Assinatura nem Administração", () => {
    const k = keys({ isAdmin: false, restricted: true, canUse: all });
    assert.ok(!k.includes("subscription") && !k.includes("admin"));
});

test("itens de gráfico respeitam o recurso do plano; Magic Walls sempre aparece", () => {
    const k = keys({ isAdmin: false, restricted: false, canUse: (f) => f === "radar" });
    assert.deepEqual(k, ["charts", "radar-opcoes", "subscription"]);
});

test("item ativo: rota manda; nos gráficos, ?tab= escolhe", () => {
    assert.equal(activeNavKey({ onAdminPath: true, tabParam: "xray" }), "admin");
    assert.equal(activeNavKey({ onSubscriptionPath: true }), "subscription");
    assert.equal(activeNavKey({ onChartsPath: true, tabParam: "" }), "charts");
    assert.equal(activeNavKey({ onChartsPath: true, tabParam: "cockpit" }), "charts");
    assert.equal(activeNavKey({ onChartsPath: true, tabParam: "radar-opcoes" }), "radar-opcoes");
    assert.equal(activeNavKey({ onChartsPath: true, tabParam: "stat-arb" }), "charts");
    assert.equal(activeNavKey({}), "");
});
