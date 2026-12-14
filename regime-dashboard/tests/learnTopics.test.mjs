import test from "node:test";
import assert from "node:assert/strict";
import { LEARN_TOPICS, learnView, topicByRouteKey, LEARN_INTRO } from "../src/portal/learnTopics.js";
import { ROUTE_PATHS, routeKeyFromPathname } from "../src/routes.js";

test("cada tópico tem rota própria e a rota devolve o tópico", () => {
    assert.equal(LEARN_TOPICS.length, 6);
    for (const t of LEARN_TOPICS) {
        assert.ok(ROUTE_PATHS[t.routeKey], t.key);
        assert.equal(ROUTE_PATHS[t.routeKey], `/learn/${t.key}`);
        assert.equal(routeKeyFromPathname(`/learn/${t.key}`, ""), t.routeKey);
        assert.equal(topicByRouteKey(t.routeKey).key, t.key);
        assert.ok(t.label && t.summary);
    }
    assert.equal(new Set(LEARN_TOPICS.map((t) => t.key)).size, LEARN_TOPICS.length);
});

test("estado da página Conheça", () => {
    assert.equal(learnView("learn"), "recent-sessions"); // /learn abre direto os 30 pregões
    assert.equal(learnView("learnFaq"), "faq");
    assert.equal(learnView("charts"), "");
    assert.equal(learnView("notFound"), "");
});

test("texto de apresentação não promete resultado", () => {
    const all = LEARN_INTRO + LEARN_TOPICS.map((t) => t.summary).join(" ");
    assert.doesNotMatch(all, /garant|lucro certo|sem risco|robô/i);
    assert.match(LEARN_INTRO, /indicador de apoio/);
});
