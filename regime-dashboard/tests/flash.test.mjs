import test from "node:test";
import assert from "node:assert/strict";
import { flashDirection, ageSeconds, STALE_AFTER_SEC, SHOW_AGE_AFTER_SEC } from "../src/utils/flash.js";

test("flashDirection: sobe, cai, igual e primeira leitura", () => {
    assert.equal(flashDirection(164000, 164005), "up");
    assert.equal(flashDirection(164005, 164000), "down");
    assert.equal(flashDirection(164005, 164005), "");
    assert.equal(flashDirection(undefined, 164005), "");
    assert.equal(flashDirection(null, 164005), "");
});

test("flashDirection: valor não numérico não pisca", () => {
    assert.equal(flashDirection("—", 164005), "");
    assert.equal(flashDirection(164005, NaN), "");
});

test("ageSeconds: null sem dado e nunca negativo", () => {
    assert.equal(ageSeconds(0, 1000), null);
    assert.equal(ageSeconds(1000, 13000), 12);
    assert.equal(ageSeconds(5000, 1000), 0);
});

test("limites: o rótulo aparece antes de a bolinha ficar âmbar", () => {
    assert.ok(SHOW_AGE_AFTER_SEC < STALE_AFTER_SEC);
});
