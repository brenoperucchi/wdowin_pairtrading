/**
 * Altura (em px da janela) do meio da parte visível do gráfico, para a aba ficar presa nele e não no meio da janela
 * (em monitor alto o meio da janela fica abaixo do gráfico; pedido do Breno, 18/12/2026). Se quase nada do gráfico
 * está na tela, a aba acompanha o meio do gráfico, mesmo fora da tela. Sem âncora, devolve null (fica no meio da janela).
 */
export function anchorMiddle(rect, viewportH, minVisible = 120) {
    if (!rect || !(rect.height > 0)) return null;
    const lo = Math.max(rect.top, 0);
    const hi = Math.min(rect.bottom, viewportH);
    return hi - lo >= minVisible ? (lo + hi) / 2 : rect.top + rect.height / 2;
}
