// Cor dos candles (issue #8 do Miqueias, 22/12/2026): seletor único "Candles coloridos" / "Candles branco/cinza",
// disponível em todas as visões. A escolha fica na URL (?candles=color|mono); sem o parâmetro, branco/cinza em todas
// as visões (Breno, 22/12: o gráfico branco e preto do Miqueias é mais limpo).
const PALETTES = ["color", "mono"];

export function candlePaletteFromParam(param, _view = {}) {
    if (PALETTES.includes(param)) return param;
    return "mono";
}

/** Valor do parâmetro depois do clique; "" quando a escolha volta a ser o padrão da visão. */
export function nextCandleParam(param, view) {
    const next = candlePaletteFromParam(param, view) === "color" ? "mono" : "color";
    return next === candlePaletteFromParam("", view) ? "" : next;
}

export function candleLabel(palette) {
    return palette === "mono" ? "Candles branco/cinza" : "Candles coloridos";
}

/**
 * @param {{palette:"color"|"mono", flowMode?:string, isBull:boolean, state?:number}} c
 * flowMode "JANELA" (Barras fluxo, só no terminal completo) pinta o colorido pela direção da janela de fluxo.
 */
export function candleColors({ palette, flowMode = "TRADICIONAL", isBull, state = 0 }) {
    if (palette === "mono") {
        return {
            fill: isBull ? "#cbd5e1" : "#475569",
            wick: isBull ? "#cbd5e1" : "#64748b",
            stroke: isBull ? "none" : "#64748b",
            strokeWidth: isBull ? "0" : "0.65",
        };
    }
    const fill = flowMode === "JANELA"
        ? (state > 0 ? "#4cc38a" : state < 0 ? "#e5484d" : "#848da2")
        : (isBull ? "#4cc38a" : "#e5484d");
    return { fill, wick: fill, stroke: "none", strokeWidth: "0" };
}
