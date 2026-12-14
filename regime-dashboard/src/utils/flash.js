// Direção do "pisca" quando um número muda: "up" subiu, "down" caiu, "" nada a mostrar.
// Não pisca na primeira leitura nem quando o valor não é numérico ou ficou igual.
export function flashDirection(prev, next) {
    if (prev === undefined || prev === null || next === undefined || next === null) return "";
    const a = Number(prev);
    const b = Number(next);
    if (!Number.isFinite(a) || !Number.isFinite(b) || a === b) return "";
    return b > a ? "up" : "down";
}

// Idade do último dado recebido, em segundos inteiros; null enquanto nada chegou.
export function ageSeconds(lastAtMs, nowMs) {
    if (!lastAtMs) return null;
    return Math.max(0, Math.round((nowMs - lastAtMs) / 1000));
}

export const STALE_AFTER_SEC = 15; // sem dado novo por tanto tempo, a bolinha fica âmbar
export const SHOW_AGE_AFTER_SEC = 6; // a partir daqui o rótulo mostra "há N s"
