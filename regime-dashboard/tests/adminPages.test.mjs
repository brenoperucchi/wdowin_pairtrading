import test from "node:test";
import assert from "node:assert/strict";
import { ADMIN_PAGES, ADMIN_SECTIONS, visibleAdminPages, pageKeyFromPathname, pageForPathname, hrefForPage, isAdminUser, isAdminSectionPath } from "../src/admin/adminPages.js";
import { ROUTE_PATHS } from "../src/routes.js";

test("administrador vê Gráficos, Logins, Marketing (Publicações e Criar) e Pagamentos, nessa ordem", () => {
    const pages = visibleAdminPages({ saasEnabled: true, user: { plan: "admin" } });
    assert.deepEqual(pages.map((p) => p.key), ["charts", "users", "performance", "sitemap", "marketingSettings", "marketingTexts", "marketing", "marketingPreview", "marketingCreate", "payments", "plans", "paymentsAsaas"]);
    assert.deepEqual(ADMIN_SECTIONS.map((p) => p.key), ["users", "performance", "sitemap", "marketingSettings", "marketingTexts", "marketing", "marketingPreview", "marketingCreate", "payments", "plans", "paymentsAsaas"]);
});

test("usuário comum, sem login ou plano vazio não vê nenhuma página administrativa", () => {
    for (const user of [{ plan: "core" }, { plan: "pro" }, { plan: "trial" }, { plan: "" }, {}, null, undefined]) {
        assert.deepEqual(visibleAdminPages({ saasEnabled: true, user }), [], JSON.stringify(user));
    }
});

test("sem o modo SaaS a barra não aparece, mesmo com plano admin", () => {
    assert.deepEqual(visibleAdminPages({ saasEnabled: false, user: { plan: "admin" } }), []);
});

test("plano admin é reconhecido sem depender de caixa ou espaços", () => {
    assert.equal(isAdminUser({ plan: " ADMIN " }), true);
    assert.equal(isAdminUser({ plan: "administrador" }), false);
});

test("a página atual vem do caminho da URL; /admin, /manual e desconhecido não destacam nada", () => {
    assert.equal(pageKeyFromPathname("/admin/marketing"), "marketing");
    assert.equal(pageKeyFromPathname("/admin/marketing/create"), "marketingCreate");
    assert.equal(pageKeyFromPathname("/admin/marketing/preview"), "marketingPreview");
    assert.equal(pageKeyFromPathname("/admin/marketing/create/"), "marketingCreate");
    assert.equal(pageKeyFromPathname("/admin/users"), "users");
    assert.equal(pageKeyFromPathname("/admin/users/"), "users");
    assert.equal(pageKeyFromPathname("/admin/payments"), "payments");
    assert.equal(pageKeyFromPathname("/admin/payments/asaas"), "paymentsAsaas");
    assert.equal(pageKeyFromPathname("/"), "charts");
    assert.equal(pageKeyFromPathname("/admin"), "");
    assert.equal(pageKeyFromPathname("/manual"), "");
    assert.equal(pageKeyFromPathname("/qualquer"), "");
    assert.equal(pageForPathname("/admin/marketing").label, "Publicações");
    assert.equal(pageForPathname("/admin/marketing/create").label, "Criar");
});

test("endereços: cada página é o caminho dela, sem ?mode= nem outro parâmetro", () => {
    const [charts, users, performance, sitemap, , , marketing, marketingPreview, marketingCreate, payments] = ADMIN_PAGES;
    assert.equal(hrefForPage(charts), "/");
    assert.equal(hrefForPage(marketing), "/admin/marketing");
    assert.equal(hrefForPage(marketingPreview), "/admin/marketing/preview");
    assert.equal(hrefForPage(marketingCreate), "/admin/marketing/create");
    assert.equal(hrefForPage(users), "/admin/users");
    assert.equal(hrefForPage(performance), "/admin/performance");
    assert.equal(hrefForPage(sitemap), "/admin/sitemap");
    assert.equal(hrefForPage(payments), "/admin/payments");
    for (const p of ADMIN_PAGES) assert.ok(!hrefForPage(p).includes("?"), p.key);
});

test("registro: chaves e rotas são únicas, toda rota existe e as de admin ficam sob /admin", () => {
    const keys = ADMIN_PAGES.map((p) => p.key), routes = ADMIN_PAGES.map((p) => p.route);
    assert.equal(new Set(keys).size, keys.length);
    assert.equal(new Set(routes).size, routes.length);
    for (const p of ADMIN_PAGES) {
        assert.ok(p.label && typeof p.label === "string");
        assert.ok(ROUTE_PATHS[p.route] !== undefined, `rota inexistente: ${p.route}`);
        if (p.key !== "charts") assert.ok(ROUTE_PATHS[p.route].startsWith("/admin/"), p.key);
    }
});

test('o item "Administração" da barra fica ativo em /admin e em qualquer tela sob ele, e só nelas', () => {
    for (const p of ["/admin", "/admin/", "/admin/users", "/admin/marketing", "/admin/marketing/create", "/admin/payments", "/admin/payments/"]) assert.equal(isAdminSectionPath(p), true, p);
    for (const p of ["/", "/manual", "/subscription", "/administrador", "/morning-video"]) assert.equal(isAdminSectionPath(p), false, p);
});

test("Marketing e Pagamentos são grupos; os demais itens não têm grupo", () => {
    const groups = Object.fromEntries(ADMIN_PAGES.map((p) => [p.key, p.group || ""]));
    assert.deepEqual(groups, { charts: "", users: "", performance: "", sitemap: "", marketingSettings: "Marketing", marketingTexts: "Marketing", marketing: "Marketing", marketingPreview: "Marketing", marketingCreate: "Marketing", payments: "Pagamentos", plans: "Pagamentos", paymentsAsaas: "Pagamentos" });
    // Itens do mesmo grupo ficam juntos (o sidebar abre o rótulo quando o grupo muda).
    const seq = ADMIN_SECTIONS.map((p) => p.group || "");
    assert.equal(seq.join("|"), ["", "", "", "Marketing", "Marketing", "Marketing", "Marketing", "Marketing", "Pagamentos", "Pagamentos", "Pagamentos"].join("|"));
});
