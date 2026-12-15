// Legenda final de um post: texto gerado pelo estúdio + avisos fixos. O servidor recusa legenda sem o aviso.
export const DISCLAIMER = "Conteúdo educacional. Sem recomendação de investimento.";
const PAST_NOTICE = "Resultado passado não garante resultado futuro.";
const DEFAULT_RESULT_NOTICE =
    "Este resumo mostra as entradas sinalizadas pelas Walls, não o resultado de uma conta ou de um robô. " +
    "Os pontos positivos são o MÁXIMO que o preço andou a favor depois do sinal. " +
    "Os stops aparecem com o valor que de fato saiu. Mostramos o dia inteiro. " +
    "É um indicador de apoio ao trader: o ponto de maior movimento é hipotético e não é uma saída executável.";

// Avisos em vigor: o padrão acima, ou o que o admin salvou em Marketing > Textos da legenda (ver useCaptionNotices).
let notices = { result_notice: DEFAULT_RESULT_NOTICE, disclaimer: DISCLAIMER, past_notice: PAST_NOTICE };
export function configureNotices(next) {
    const pick = (k, fallback) => (typeof next?.[k] === "string" && next[k].trim() ? next[k].trim() : fallback);
    notices = {
        result_notice: pick("result_notice", DEFAULT_RESULT_NOTICE),
        // sem a frase que o servidor exige a legenda seria recusada: nesse caso vale o padrão
        disclaimer: pick("disclaimer", DISCLAIMER).toLowerCase().includes(DISCLAIMER.toLowerCase()) ? pick("disclaimer", DISCLAIMER) : DISCLAIMER,
        past_notice: pick("past_notice", PAST_NOTICE),
    };
}

// O painel já traz o parágrafo "Estudo quantitativo…"; o aviso fixo abaixo diz o mesmo, então ele sai para não repetir.
const STUDY_PARAGRAPH_RE = /(?:^|\n)Estudo quantitativo de caráter estritamente educacional\.[^\n]*\n*/u;

function stripPanelDisclaimer(text) {
    return String(text || "")
        .replace(/\n?⚠️?\s*Conteúdo educacional[^\n]*$/u, "")
        .replace(STUDY_PARAGRAPH_RE, "\n\n")
        .trim();
}

export function finalCaption(raw, kind, asset) {
    const body = stripPanelDisclaimer(raw);
    const tags = ["#MagicWalls", asset && /^[A-Z0-9]+$/.test(asset) ? `#${asset}` : "", "#B3"].filter(Boolean).join(" ");
    if (kind === "end_of_day") {
        return `${body}\n\n${notices.result_notice}\n\n${notices.disclaimer} ${notices.past_notice}\n${tags}`;
    }
    const hasNotice = body.includes(DISCLAIMER);
    return hasNotice ? body : `${body}\n\n${notices.disclaimer}\n${tags}`;
}

/** Corpo editável da legenda: tudo antes dos avisos fixos (que o código anexa de novo depois). */
export function captionBody(caption) {
    const text = String(caption || "");
    const cuts = [DEFAULT_RESULT_NOTICE.slice(0, 30), notices.result_notice.slice(0, 30), DISCLAIMER, "⚠️ Conteúdo educacional", "⚠ Conteúdo educacional"]
        .map((marker) => text.indexOf(marker))
        .filter((i) => i >= 0);
    return (cuts.length ? text.slice(0, Math.min(...cuts)) : text).trim();
}

const STUDY_NOTICE_START = "Estudo quantitativo de caráter";

/**
 * Posição do fechamento da IA: o servidor o cola no fim do texto, mas ali o corpo ainda traz o aviso
 * "Estudo quantitativo…" do painel e o convite ficaria no meio dos avisos legais. Aqui ele passa a vir
 * logo antes desse aviso (depois do resumo e da divulgação). Sem o aviso no texto, fica onde está.
 */
export function placeClosing(variantB, closing) {
    const text = String(variantB || "");
    const tail = String(closing || "").trim();
    if (!tail || !text.endsWith(tail)) return text;
    const rest = text.slice(0, text.length - tail.length).trimEnd();
    const at = rest.indexOf(STUDY_NOTICE_START);
    if (at < 0) return text;
    return `${rest.slice(0, at).trimEnd()}\n\n${tail}\n\n${rest.slice(at)}`;
}
