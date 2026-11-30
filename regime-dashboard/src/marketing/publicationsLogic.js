// Lógica pura da tela de Publicações (/admin/marketing): junta os posts do sistema com as mídias que a Meta
// devolveu, filtra e soma as métricas. Sem React nem rede, para ser testada.
import { hrefForRoute } from "../routes.js";
import { isOpenPost } from "./postState.js";

export const PAGE_SIZE = 25;
export const STATUS_FILTERS = ["all", "open", "published", "removed", "closed"];
export const SOURCE_FILTERS = ["all", "system", "external"];
export const ASSET_FILTERS = ["all", "WIN", "WDO"];

export const FILTER_LABEL = {
    status: { all: "Todas", open: "Em aberto", published: "Publicadas", removed: "Removidas no Instagram", closed: "Rejeitadas" },
    source: { all: "Todas as origens", system: "Feitas no sistema", external: "Fora do sistema" },
    asset: { all: "Todos os ativos", WIN: "WIN", WDO: "WDO" },
};

export const METRIC_COLUMNS = [
    ["views", "Visualizações"],
    ["reach", "Alcance"],
    ["likes", "Curtidas"],
    ["comments", "Comentários"],
    ["saved", "Salvos"],
    ["shares", "Compart."],
];

const pick = (value, allowed, fallback) => (allowed.includes(value) ? value : fallback);
export const readStatus = (v) => pick(v, STATUS_FILTERS, "all");
export const readSource = (v) => pick(v, SOURCE_FILTERS, "all");
export const readAsset = (v) => pick(String(v || "").toUpperCase(), ASSET_FILTERS, "all");
export function readPage(v) {
    const n = Number.parseInt(v, 10);
    return Number.isFinite(n) && n >= 1 ? n : 1;
}

/** Ativo de uma mídia que veio de fora do sistema, lido da legenda ("Mini-Índice (WIN)"); vazio se não achar. */
export function inferAsset(caption) {
    const m = /\b(WIN|WDO)\b/.exec(String(caption || "").toUpperCase());
    return m ? m[1] : "";
}

/** Valor de uma métrica da linha. Curtidas e comentários vêm da própria mídia, mesmo sem a permissão de métricas. */
export function metricValue(row, name) {
    const remote = row.remote;
    if (!remote) return null;
    const v = remote.metrics?.[name];
    if (v !== undefined && v !== null) return Number(v);
    if (name === "likes" && remote.like_count != null) return Number(remote.like_count);
    if (name === "comments" && remote.comments_count != null) return Number(remote.comments_count);
    return null;
}

function rowFromPost(p) {
    const removed = Boolean(p.remote?.missing);
    return {
        key: `p:${p.id}`,
        source: "system",
        id: p.id,
        post: p,
        remote: p.remote || null,
        date: p.published_at || p.ref_date || p.created_at || "",
        asset: p.asset || "",
        kind: p.kind,
        status: removed ? "removed" : p.status,
        caption: p.caption || "",
        permalink: p.remote?.permalink || "",
    };
}

function rowFromRemote(r) {
    return {
        key: `r:${r.external_id}`,
        source: "external",
        id: r.external_id,
        post: null,
        remote: r,
        date: r.posted_at || "",
        asset: inferAsset(r.caption),
        kind: "",
        status: r.missing ? "removed" : "published",
        caption: r.caption || "",
        permalink: r.permalink || "",
    };
}

/** Linhas da tabela: posts do sistema e mídias de fora, da mais nova para a mais antiga. */
export function buildRows(posts, external) {
    const rows = [...(posts || []).map(rowFromPost), ...(external || []).map(rowFromRemote)];
    return rows.sort((a, b) => String(b.date).localeCompare(String(a.date)));
}

export function matchesFilters(row, { status = "all", source = "all", asset = "all" }) {
    if (source !== "all" && row.source !== source) return false;
    if (asset !== "all" && row.asset !== asset) return false;
    if (status === "all") return true;
    if (status === "open") return row.source === "system" && isOpenPost(row.post) && row.status !== "removed";
    if (status === "published") return row.status === "published";
    if (status === "removed") return row.status === "removed";
    if (status === "closed") return row.status === "rejected";
    return true;
}

export const filterRows = (rows, filters) => rows.filter((r) => matchesFilters(r, filters));

/** Totais do que está no ar (as removidas não contam): publicações, visualizações, alcance, interações e quantas estão em aberto. */
export function summarize(rows) {
    const live = rows.filter((r) => r.status === "published");
    const sum = (names) => live.reduce((acc, r) => acc + names.reduce((s, n) => s + (metricValue(r, n) || 0), 0), 0);
    return {
        published: live.length,
        views: sum(["views"]),
        reach: sum(["reach"]),
        interactions: sum(["likes", "comments", "saved", "shares"]),
        open: rows.filter((r) => matchesFilters(r, { status: "open" })).length,
        removed: rows.filter((r) => r.status === "removed").length,
        withMetrics: live.filter((r) => metricValue(r, "views") !== null || metricValue(r, "reach") !== null).length,
    };
}

export function pageSlice(rows, page) {
    const pages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
    const p = Math.min(Math.max(1, page), pages);
    return { items: rows.slice((p - 1) * PAGE_SIZE, p * PAGE_SIZE), page: p, pages };
}

export function formatCount(value) {
    return value === null || value === undefined || Number.isNaN(Number(value)) ? "—" : Number(value).toLocaleString("pt-BR");
}

/** Endereço do estúdio (Criar) já no ativo, no dia e no post. Só vale para o post de fim do dia de WIN/WDO. */
export function studioLink(row) {
    const p = row.post;
    if (!p || p.kind !== "end_of_day" || !["WIN", "WDO"].includes(p.asset)) return "";
    return hrefForRoute("adminMarketingCreate", { tab: p.asset.toLowerCase(), date: p.ref_date, post: p.id });
}

/** O que cada ação permite, por situação (a mesma regra do servidor, para o botão já nascer certo). */
export function rowActions(row) {
    const p = row.post;
    const status = p?.status;
    return {
        openInstagram: Boolean(row.permalink) && row.status !== "removed",
        openStudio: Boolean(studioLink(row)),
        withdraw: status === "approved",
        remove: ["draft", "rejected", "failed"].includes(status),
        // Publicado e ainda no ar: apaga do Instagram pela API (irreversível; o registro do post fica aqui).
        removeOnInstagram: status === "published" && row.status !== "removed" && Boolean(p?.external_id),
        removeBlockedReason:
            status === "publishing"
                ? "Está sendo publicada agora. Espere terminar."
                : status === "approved"
                    ? "Tire da fila antes de apagar."
                    : status === "published" && row.status !== "removed" && !p?.external_id
                        ? "Esta publicação não tem o id do Instagram: apague no app do Instagram."
                        : "",
    };
}

/** Texto amigável para um erro da sincronização com a Meta. */
export function explainSyncError(message) {
    const m = String(message || "");
    if (/permission|OAuthException (10|200|190)\b|META_PERMISSION/i.test(m)) {
        return "O token da Meta não tem permissão para ler as publicações ou as métricas (ou venceu). É preciso renovar o token com as permissões de leitura e de métricas.";
    }
    if (/NOT_CONFIGURED|não está configurado/i.test(m)) return "O Instagram não está configurado no servidor.";
    return m || "Não foi possível atualizar.";
}

/** Primeira linha não vazia da legenda, cortada em `max` caracteres (com reticências). */
export function captionPreview(caption, max = 90) {
    const first = String(caption || "").split(/\r?\n/).map((l) => l.trim()).find(Boolean) || "";
    return first.length > max ? `${first.slice(0, max - 1).trimEnd()}…` : first;
}

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

/** Resultado de "Atualizar métricas" em uma frase: "N publicações lidas, M com métricas, K removidas no Instagram". */
export function syncSummary(result) {
    const n = Number(result?.synced) || 0;
    const m = Number(result?.with_metrics) || 0;
    const k = Number(result?.removed_on_instagram) || 0;
    return `${plural(n, "publicação lida", "publicações lidas")}, ${m} com métricas, ${plural(k, "removida no Instagram", "removidas no Instagram")}`;
}

// Nomes das ações do registro de um post (store de marketing) em português; o que não estiver aqui aparece como veio.
export const EVENT_LABEL = {
    created: "Criado",
    caption_edited: "Legenda editada",
    media_uploaded: "Imagem anexada",
    approved: "Aprovado",
    approval_reset: "Aprovação desfeita",
    rejected: "Rejeitado",
    withdrawn: "Tirado da fila",
    retry_requested: "Voltou para rascunho",
    publish_started: "Publicação iniciada",
    dry_run_publish: "Simulação de envio",
    published: "Publicado",
    publish_failed: "Falha ao publicar",
};

export const eventLabel = (action) => EVENT_LABEL[action] || String(action || "");

/** Detalhe de um evento em texto curto: o servidor manda JSON em string; só mostra erro e motivo, que são o que ajuda a pessoa. */
export function eventDetail(detail) {
    let d = detail;
    if (typeof d === "string") {
        try {
            d = JSON.parse(d);
        } catch {
            return d;
        }
    }
    if (!d || typeof d !== "object") return "";
    return [d.error, d.why].filter((v) => typeof v === "string" && v).join(" · ");
}
