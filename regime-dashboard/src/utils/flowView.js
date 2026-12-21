// Visão do subpainel de fluxo no cockpit completo (issue #5 do Miqueias, 21/12/2026). O merge de 18/12 deixou o
// subpainel preso em SWING_DIVERGENCIA (onde ficam os marcadores C1/V2 das operações) e o botão "Hist + linha" só
// trocava o rótulo. Agora o mesmo botão percorre: Fluxo + operações → Hist + linha → Linha → Histograma → volta.
export const FLOW_VIEW_LABEL = { HIST_LINE: "Hist + linha", LINE: "Linha", HIST: "Histograma" };

export function flowViewLabel(flowSubMode, smWinVisualMode) {
    if (flowSubMode !== "JANELA_ASG") return "Fluxo + operações";
    return FLOW_VIEW_LABEL[smWinVisualMode] || FLOW_VIEW_LABEL.HIST_LINE;
}

/** Próximo estado do botão: {flowSubMode, smWinVisualMode}. */
export function nextFlowView(flowSubMode, smWinVisualMode) {
    if (flowSubMode !== "JANELA_ASG") return { flowSubMode: "JANELA_ASG", smWinVisualMode: "HIST_LINE" };
    if (smWinVisualMode === "HIST_LINE") return { flowSubMode, smWinVisualMode: "LINE" };
    if (smWinVisualMode === "LINE") return { flowSubMode, smWinVisualMode: "HIST" };
    return { flowSubMode: "SWING_DIVERGENCIA", smWinVisualMode: "HIST_LINE" };
}
