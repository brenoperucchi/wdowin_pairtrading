// Zonas de interesse de reversão (W2/W3 e a W1 de reserva), as caixas que o painel de gráficos desenha em volta das Walls.
// Função pura: o painel e o card do Instagram usam a mesma regra. Entrada: Walls do dia, preço de referência (último
// fechamento), a auditoria do fim do dia (`/api/eod-walls-audit`, ativo já escolhido) e a faixa de preço visível.
//   - cada Wall de largura 2 ou 3 vira uma caixa de ±meia-largura adaptativa (estendida para o lado de fora em alta volatilidade);
//   - sem suporte ou sem resistência entre elas, entra a melhor Wall de largura 1 daquele lado (a de maior |GEX| ao alcance).
// Lado: "suporte" fica no preço de referência ou abaixo dele; "resistência", acima.

const num = (v, d = 0) => (Number.isFinite(Number(v)) ? Number(v) : d);

/** Faixa de preço do card: mesma margem do desenho (19% do vão, vão mínimo de 120 pts no índice e 5 no dólar). */
export function visiblePriceRange(bars, isWdo) {
    let lo = Infinity;
    let hi = -Infinity;
    for (const b of bars || []) {
        const h = num(b?.high ?? b?.close, NaN);
        const l = num(b?.low ?? b?.close, NaN);
        if (Number.isFinite(h) && h > hi) hi = h;
        if (Number.isFinite(l) && l < lo) lo = l;
    }
    if (!Number.isFinite(lo) || !Number.isFinite(hi) || hi <= lo) return { minP: -Infinity, maxP: Infinity };
    const pad = Math.max(isWdo ? 5 : 120, hi - lo) * 0.19;
    return { minP: lo - pad, maxP: hi + pad };
}

/** Maior |GEX| conhecido perto do preço: da data do pregão, depois do dia corrente, senão o valor da própria Wall. */
function makeGexLookup(audit, dateKey, tol) {
    const byDate = Array.isArray(audit?.walls_gex_by_date?.[dateKey]) ? audit.walls_gex_by_date[dateKey] : null;
    const current = Array.isArray(audit?.current_walls_gex) ? audit.current_walls_gex : null;
    const nearest = (list, price, read) => {
        let best = 0;
        let bestD = Infinity;
        for (const item of list) {
            const [p, g] = read(item);
            const d = Math.abs(p - price);
            if (d <= tol && d < bestD) {
                bestD = d;
                best = g;
            }
        }
        return best;
    };
    return (px, fallback) => {
        if (byDate?.length) {
            const g = nearest(byDate, px, (pair) => [num(pair[0]), num(pair[1])]);
            if (g > 0) return g;
        }
        if (current?.length) {
            const g = nearest(current, px, (it) => [num(it.price), num(it.abs_gex)]);
            if (g > 0) return g;
        }
        return fallback;
    };
}

const wallGex = (w) => Math.abs(num(w?.gex_raw ?? w?.gex, 0));

/**
 * @returns caixas ordenadas do preço mais alto para o mais baixo:
 *   { px, wd, tier: "W1"|"W2"|"W3", side: "support"|"resistance", absGex, isLocalFallback, isExtended, topP, botP }
 */
export function buildReversalBoxes({ walls, refPx, audit, symKey, dateKey = "", minP = -Infinity, maxP = Infinity } = {}) {
    const isWdo = String(symKey || "").toUpperCase() === "WDO";
    const ref = num(refPx);
    const halfW = num(audit?.adaptive_half_width_pts, isWdo ? 4.0 : 200.0) || (isWdo ? 4.0 : 200.0);
    const range20d = num(audit?.range_20d_pts);
    const reachLim = range20d > 0 ? 1.2 * range20d : 0;
    const isHv = Boolean(audit?.high_vol_mode);
    const extPts = isHv ? num(audit?.extension_beyond_pts, halfW) : halfW;
    const w1FallbackOn = Boolean(audit ? audit.w1_fallback_active : true);
    const lookupGex = makeGexLookup(audit, String(dateKey || "").slice(0, 10), isWdo ? 2.5 : 80.0);

    const mainWalls = (Array.isArray(walls) ? walls : []).filter((w) => w && String(w.type || "") === "Wall" && Number.isFinite(Number(w.price)));
    const tierOf = (wd) => (wd >= 3 ? "W3" : wd === 2 ? "W2" : "W1");

    const boxes = mainWalls
        .filter((w) => num(w.width, 1) >= 2)
        .map((w) => {
            const px = Number(w.price);
            const wd = num(w.width, 2);
            const isSup = ref > 0 ? px <= ref : true;
            const topOff = !isSup && wd === 2 && isHv ? extPts : halfW;
            const botOff = isSup && wd === 2 && isHv ? extPts : halfW;
            return {
                px, wd, tier: tierOf(wd), side: isSup ? "support" : "resistance",
                absGex: lookupGex(px, wallGex(w)),
                isLocalFallback: false, isExtended: Boolean(wd === 2 && isHv),
                topP: px + topOff, botP: px - botOff,
            };
        })
        .filter((b) => b.topP >= minP && b.botP <= maxP);

    if (w1FallbackOn) {
        const pickBestW1 = (wantSup) => {
            const cands = mainWalls
                .filter((w) => num(w.width, 1) === 1)
                .map((w) => ({ px: Number(w.price), absGex: lookupGex(Number(w.price), wallGex(w)) }))
                .filter((c) => {
                    if (ref > 0 && wantSup && c.px > ref) return false;
                    if (ref > 0 && !wantSup && c.px <= ref) return false;
                    if (ref > 0 && reachLim > 0 && Math.abs(c.px - ref) > reachLim) return false;
                    return c.px + halfW >= minP && c.px - halfW <= maxP;
                });
            if (!cands.length) return null;
            const minSep = halfW * 0.25;
            const away = ref > 0 ? cands.filter((c) => Math.abs(c.px - ref) >= minSep) : cands;
            const pool = away.length ? away : cands;
            pool.sort((a, b) => {
                if (Math.abs(b.absGex - a.absGex) > 1e-3) return b.absGex - a.absGex;
                const da = ref > 0 ? Math.abs(a.px - ref) : 0;
                const db = ref > 0 ? Math.abs(b.px - ref) : 0;
                return da - db;
            });
            const best = pool[0];
            return {
                px: best.px, wd: 1, tier: "W1", side: wantSup ? "support" : "resistance", absGex: best.absGex,
                isLocalFallback: true, isExtended: false, topP: best.px + halfW, botP: best.px - halfW,
            };
        };
        if (!boxes.some((b) => b.side === "support")) {
            const fb = pickBestW1(true);
            if (fb) boxes.push(fb);
        }
        if (!boxes.some((b) => b.side === "resistance")) {
            const fb = pickBestW1(false);
            if (fb) boxes.push(fb);
        }
    }
    return boxes.sort((a, b) => b.px - a.px);
}

/** Texto curto da etiqueta, sem "compra"/"venda": o card é público e não recomenda operação. */
export function reversalLabel(box, dec = 0) {
    const side = box.side === "support" ? "SUPORTE" : "RESISTÊNCIA";
    const fmt = (v) => Number(v).toLocaleString("pt-BR", { minimumFractionDigits: dec, maximumFractionDigits: dec });
    const kind = box.isLocalFallback ? "ZONA LOCAL" : box.isExtended ? "ZONA ESTENDIDA" : "ZONA DE REVERSÃO";
    return `${kind} · ${side} · ${box.tier} · ${fmt(box.botP)}–${fmt(box.topP)}`;
}

const overlaps = (a, b, gap = 4) => a.x < b.x + b.w + gap && a.x + a.w + gap > b.x && a.y < b.y + b.h + gap && a.y + a.h + gap > b.y;

/**
 * Primeiro lugar livre para uma etiqueta: varre as alturas candidatas (na ordem) e, em cada uma, as posições à esquerda
 * e ao longo da faixa. Ignora o que sai da área do preço ou encosta em um obstáculo (marcador, pílula de pontos, outra
 * etiqueta). Devolve o retângulo, ou null quando não há lugar (a etiqueta some; a faixa colorida continua).
 */
export function findFreeLabelSpot({ ys, xFrom, xTo, labelW, labelH, top, bottom, obstacles = [], step = 56 }) {
    for (const y of ys) {
        if (y < top || y + labelH > bottom) continue;
        for (let x = xFrom; x + labelW <= xTo; x += step) {
            const cand = { x, y, w: labelW, h: labelH };
            if (!obstacles.some((o) => overlaps(cand, o))) return cand;
        }
    }
    return null;
}

/** A auditoria vem em duas formas: direta (`/api/eod-walls-audit`, servidor local) ou dentro do morning-brief (nuvem, só admin). */
export function auditFromResponse(data) {
    const audit = data && data.assets ? data : data?.eod_walls_audit;
    return audit && audit.ok && audit.assets ? audit : null;
}
