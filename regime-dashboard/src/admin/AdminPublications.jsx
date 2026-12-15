import { Fragment, useCallback, useEffect, useState } from "react";
import { API, call } from "../marketing/marketingApi";
import { countOpenPosts } from "../marketing/postState";
import { OPEN_POSTS_EVENT } from "../marketing/useOpenPostCount";
import { StatusPill } from "../marketing/studio/PostStages";
import { authFetch } from "../utils/saasAuth";
import { useUrlParam, writeParams } from "../utils/urlState";
import { hrefForRoute } from "../routes";
import { formatDate, formatDateTime } from "./paymentsLogic";
import {
    ASSET_FILTERS, FILTER_LABEL, METRIC_COLUMNS, PAGE_SIZE, SOURCE_FILTERS, STATUS_FILTERS,
    buildRows, captionPreview, eventDetail, eventLabel, explainSyncError, filterRows, formatCount, metricValue, pageSlice,
    readAsset, readPage, readSource, readStatus, rowActions, studioLink, summarize, syncSummary,
} from "../marketing/publicationsLogic";

// Publicações (somente plano admin). Caminho /admin/marketing.
// Lista tudo o que está no Instagram da conta (o que o sistema publicou e o que foi postado fora dele) junto com os
// rascunhos do sistema, com as métricas que a Meta devolve. Filtro, página e publicação aberta ficam na URL.
// Criar uma publicação nova é em /admin/marketing/create. O servidor impõe as regras (apagar, tirar da fila).

const TEXT = {
    title: "Publicações",
    subtitle: "O que foi publicado no Instagram, os rascunhos e as métricas de cada post.",
    create: "Nova publicação",
    sync: "Atualizar métricas",
    syncing: "Atualizando…",
    lastSync: "Última atualização",
    never: "ainda não atualizado",
    syncWarn: (why) => `Métricas indisponíveis: ${why} Curtidas e comentários continuam aparecendo.`,
    loading: "Carregando…",
    loadError: "Não foi possível carregar",
    actionError: "A ação não foi concluída",
    empty: "Nenhuma publicação neste filtro.",
    details: "Detalhes",
    hideDetails: "Fechar",
    prev: "Anterior",
    next: "Próxima",
    sourceSystem: "Sistema",
    sourceExternal: "Fora do sistema",
    removedBadge: "Removida no Instagram",
    publishedBadge: "Publicada",
    openInstagram: "Abrir no Instagram",
    openPost: "Ver post ↗",
    openStudio: "Abrir no estúdio",
    withdraw: "Tirar da fila",
    withdrawn: "Publicação tirada da fila: voltou para rascunho.",
    remove: "Apagar",
    removeOnInstagram: "Apagar do Instagram",
    confirmRemoveOnInstagram: "Confirmar: apagar do Instagram",
    removeOnInstagramWarning: "Isto apaga a publicação do Instagram e não tem volta. O registro continua aqui, como removida.",
    removedOnInstagram: "Publicação apagada do Instagram.",
    removedDryRun: "Simulação: nada foi apagado no Instagram.",
    confirmRemove: "Confirmar apagar",
    cancel: "Cancelar",
    removed: "Publicação apagada.",
    caption: "Legenda",
    noCaption: "Sem legenda.",
    preview: "Prévia da imagem",
    timeline: "Linha do tempo",
    noEvents: "Sem registros.",
    metrics: "Métricas",
    error: "Erro",
};

const card = { background: "var(--mw-card)", border: "1px solid var(--mw-hairline)", borderRadius: 10, padding: 14 };
const toolbar = { display: "flex", gap: 12, flexWrap: "wrap", alignItems: "flex-end" };
const fieldLabel = { display: "grid", gap: 4, fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600 };
const th = { textAlign: "left", fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600, padding: "6px 8px", whiteSpace: "nowrap" };
const td = { padding: "8px", fontSize: 13, borderTop: "1px solid var(--mw-hairline)", verticalAlign: "middle" };
const input = { height: 34, boxSizing: "border-box", padding: "0 10px", borderRadius: 6, border: "1px solid var(--mw-hairline-strong)", background: "var(--mw-bg)", color: "var(--mw-text-1)", fontSize: 13 };
const linkBtn = { textDecoration: "none" };
const TONE = { pos: "var(--mw-pos)", neg: "var(--mw-neg)" };

function Badge({ tone, children, testId }) {
    const color = TONE[tone];
    return <span data-testid={testId} style={{ fontSize: 12, padding: "2px 9px", borderRadius: 999, border: `1px solid ${color}`, color, whiteSpace: "nowrap" }}>{children}</span>;
}

// Selo de situação: o do sistema usa o mesmo selo do estúdio; removida e "fora do sistema publicada" têm selo próprio.
function StatusBadge({ row }) {
    if (row.status === "removed") return <Badge tone="neg" testId="status-badge">{TEXT.removedBadge}</Badge>;
    if (row.source === "external") return <Badge tone="pos" testId="status-badge">{TEXT.publishedBadge}</Badge>;
    return <StatusPill status={row.status} />;
}

function Kpi({ label, value, hint, onClick, testId, tone }) {
    const body = (
        <>
            <div style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{label}</div>
            <div style={{ fontSize: 24, fontWeight: 700, color: tone ? TONE[tone] || tone : "var(--mw-text-1)" }}>{value}</div>
            {hint && <div style={{ fontSize: 11, color: "var(--mw-text-3)" }}>{hint}</div>}
        </>
    );
    return onClick ? (
        <button type="button" data-testid={testId} onClick={onClick} style={{ ...card, textAlign: "left", cursor: "pointer", color: "inherit" }}>{body}</button>
    ) : (
        <div data-testid={testId} style={card}>{body}</div>
    );
}

// Imagem do post: precisa de login, então baixa com authFetch e mostra por um endereço de blob (liberado ao sair).
function MediaPreview({ postId }) {
    const [src, setSrc] = useState("");
    useEffect(() => {
        let alive = true;
        let url = "";
        authFetch(`${API}/posts/${postId}/media`)
            .then((res) => (res.ok ? res.blob() : null))
            .then((blob) => {
                if (!blob) return;
                url = URL.createObjectURL(blob);
                if (alive) setSrc(url);
                else URL.revokeObjectURL(url);
            })
            .catch(() => {});
        return () => {
            alive = false;
            if (url) URL.revokeObjectURL(url);
        };
    }, [postId]);
    if (!src) return null;
    return <img src={src} alt={TEXT.preview} data-testid={`publication-media-${postId}`} style={{ width: 180, maxWidth: "100%", borderRadius: 8, border: "1px solid var(--mw-hairline-strong)" }} />;
}

function Details({ row, version, busy, onWithdraw, onRemove, onRemoveOnInstagram }) {
    const post = row.post;
    const postId = post?.id;
    const actions = rowActions(row);
    const studio = studioLink(row);
    const [events, setEvents] = useState([]);
    const [confirming, setConfirming] = useState(false);

    // Linha do tempo do post do sistema: recarrega a cada ação (version sobe).
    useEffect(() => {
        if (!postId) return undefined;
        let alive = true;
        call(`/posts/${postId}`)
            .then((d) => alive && setEvents([...(d.events || [])].reverse()))
            .catch(() => alive && setEvents([]));
        return () => { alive = false; };
    }, [postId, version]);

    return (
        <div data-testid={`publication-details-${row.key}`} style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "flex-start", padding: 4 }}>
            {post?.has_media && <MediaPreview postId={post.id} />}
            <div style={{ flex: 1, minWidth: 260, display: "grid", gap: 12 }}>
                <div>
                    <div style={{ fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600, marginBottom: 4 }}>{TEXT.caption}</div>
                    <div style={{ whiteSpace: "pre-wrap", fontSize: 13 }}>{row.caption || TEXT.noCaption}</div>
                </div>

                {!post && (
                    <div style={{ fontSize: 13, color: "var(--mw-text-2)" }}>
                        <span style={{ color: "var(--mw-text-3)", fontWeight: 600, fontSize: 12 }}>{TEXT.metrics}: </span>
                        {METRIC_COLUMNS.map(([name, label]) => `${label} ${formatCount(metricValue(row, name))}`).join(" · ")}
                    </div>
                )}

                {post?.error && <div style={{ fontSize: 13, color: "var(--mw-neg)" }}>{TEXT.error}: {post.error}</div>}

                {post && (
                    <div>
                        <div style={{ fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600, marginBottom: 4 }}>{TEXT.timeline}</div>
                        {events.length === 0 ? (
                            <div style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{TEXT.noEvents}</div>
                        ) : (
                            <ul data-testid={`publication-events-${post.id}`} style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 3, fontSize: 12, color: "var(--mw-text-2)" }}>
                                {events.map((ev, i) => (
                                    <li key={ev.id ?? i}>
                                        {formatDateTime(ev.at)} · {ev.actor} · {eventLabel(ev.action)}
                                        {eventDetail(ev.detail) ? ` (${eventDetail(ev.detail)})` : ""}
                                    </li>
                                ))}
                            </ul>
                        )}
                    </div>
                )}

                <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                    {actions.openInstagram && (
                        <a className="mw-btn mw-btn-secondary" href={row.permalink} target="_blank" rel="noopener noreferrer" data-testid={`publication-instagram-${row.key}`} style={linkBtn}>{TEXT.openInstagram}</a>
                    )}
                    {actions.openStudio && (
                        <a className="mw-btn mw-btn-secondary" href={studio} data-testid={`publication-studio-${post.id}`} style={linkBtn}>{TEXT.openStudio}</a>
                    )}
                    {actions.withdraw && (
                        <button type="button" className="mw-btn mw-btn-secondary" data-testid={`publication-withdraw-${post.id}`} disabled={busy} onClick={() => onWithdraw(post.id)}>{TEXT.withdraw}</button>
                    )}
                    {actions.remove && !confirming && (
                        <button type="button" className="mw-btn mw-btn-secondary" data-testid={`publication-delete-${post.id}`} disabled={busy} onClick={() => setConfirming(true)}>{TEXT.remove}</button>
                    )}
                    {actions.remove && confirming && (
                        <>
                            <button type="button" className="mw-btn mw-btn-primary" data-testid={`publication-delete-confirm-${post.id}`} disabled={busy} onClick={() => onRemove(post.id)}>{TEXT.confirmRemove}</button>
                            <button type="button" className="mw-btn mw-btn-secondary" data-testid={`publication-delete-cancel-${post.id}`} disabled={busy} onClick={() => setConfirming(false)}>{TEXT.cancel}</button>
                        </>
                    )}
                    {actions.removeOnInstagram && !confirming && (
                        <button type="button" className="mw-btn mw-btn-secondary" style={{ color: "var(--mw-neg)" }} data-testid={`publication-delete-instagram-${post.id}`} disabled={busy} onClick={() => setConfirming(true)}>{TEXT.removeOnInstagram}</button>
                    )}
                    {actions.removeOnInstagram && confirming && (
                        <>
                            <button type="button" className="mw-btn mw-btn-primary" style={{ background: "var(--mw-neg)" }} data-testid={`publication-delete-instagram-confirm-${post.id}`} disabled={busy} onClick={() => onRemoveOnInstagram(post.id)}>{TEXT.confirmRemoveOnInstagram}</button>
                            <button type="button" className="mw-btn mw-btn-secondary" data-testid={`publication-delete-cancel-${post.id}`} disabled={busy} onClick={() => setConfirming(false)}>{TEXT.cancel}</button>
                            <span data-testid={`publication-delete-instagram-warning-${post.id}`} style={{ fontSize: 12, color: "var(--mw-neg)", flexBasis: "100%" }}>{TEXT.removeOnInstagramWarning}</span>
                        </>
                    )}
                    {actions.removeBlockedReason && (
                        <span data-testid={`publication-delete-blocked-${post.id}`} style={{ fontSize: 12, color: "var(--mw-text-3)", flexBasis: "100%" }}>{actions.removeBlockedReason}</span>
                    )}
                </div>
            </div>
        </div>
    );
}

export default function AdminPublications() {
    const [statusParam] = useUrlParam("status");
    const [sourceParam] = useUrlParam("source");
    const [assetParam] = useUrlParam("asset");
    const [pageParam] = useUrlParam("page");
    const [postParam] = useUrlParam("post");
    const status = readStatus(statusParam);
    const source = readSource(sourceParam);
    const asset = readAsset(assetParam);
    const page = readPage(pageParam);

    const [posts, setPosts] = useState([]);
    const [external, setExternal] = useState([]);
    const [lastSync, setLastSync] = useState("");
    const [syncError, setSyncError] = useState("");
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");
    const [message, setMessage] = useState("");
    const [syncing, setSyncing] = useState(false);
    const [busy, setBusy] = useState(false);
    const [version, setVersion] = useState(0); // sobe a cada ação: o detalhe aberto recarrega a linha do tempo

    // Carrega posts do sistema e mídias de fora; avisa o sidebar (selo de em aberto). Sem polling: só ao abrir e depois de cada ação.
    const load = useCallback(async () => {
        const [list, remote] = await Promise.all([call("/posts?limit=500"), call("/remote")]);
        const all = list.posts || [];
        setPosts(all);
        setExternal(remote.external || []);
        setLastSync(remote.last_sync || "");
        setSyncError(remote.last_sync_error || "");
        window.dispatchEvent(new CustomEvent(OPEN_POSTS_EVENT, { detail: countOpenPosts(all) }));
    }, []);

    const firstLoad = useCallback(async () => {
        try {
            await load();
            setError("");
        } catch (e) {
            setError(`${TEXT.loadError}: ${e.message}`);
        } finally {
            setLoading(false);
        }
    }, [load]);

    useEffect(() => { firstLoad(); }, [firstLoad]);

    // Depois de uma ação: mensagem de sucesso ou erro, lista recarregada e linha do tempo atualizada.
    const act = useCallback(async (fn, okMessage) => {
        setBusy(true);
        setMessage("");
        let ok = false;
        let result = null;
        try {
            result = await fn();
            ok = true;
        } catch (e) {
            setError(`${TEXT.actionError}: ${e.message}`);
        }
        try {
            await load();
            if (ok) { setError(""); setMessage(typeof okMessage === "function" ? okMessage(result) : okMessage); }
        } catch (e) {
            setError(`${TEXT.loadError}: ${e.message}`);
        }
        setVersion((v) => v + 1);
        setBusy(false);
        return ok;
    }, [load]);

    const sync = async () => {
        setSyncing(true);
        setMessage("");
        let result = null;
        try {
            result = await call("/sync", { method: "POST" });
            setError("");
        } catch (e) {
            setError(`${TEXT.actionError}: ${explainSyncError(e.message)}`);
        }
        try {
            await load();
        } catch (e) {
            setError(`${TEXT.loadError}: ${e.message}`);
        }
        if (result) setMessage(`${syncSummary(result)}.`);
        setVersion((v) => v + 1);
        setSyncing(false);
    };

    const withdraw = (id) => act(() => call(`/posts/${id}/withdraw`, { method: "POST" }), TEXT.withdrawn);
    const removeOnInstagram = (id) =>
        act(() => call(`/posts/${id}?confirm=true`, { method: "DELETE" }), (r) => (r?.dry_run ? TEXT.removedDryRun : TEXT.removedOnInstagram));
    const remove = async (id) => {
        const ok = await act(() => call(`/posts/${id}`, { method: "DELETE" }), TEXT.removed);
        if (ok) writeParams({ post: "" });
    };

    const rows = buildRows(posts, external);
    const totals = summarize(rows);
    const filtered = filterRows(rows, { status, source, asset });
    const view = pageSlice(filtered, page);
    const noMetrics = totals.withMetrics === 0;
    const metricKpi = (n) => (noMetrics ? "—" : formatCount(n));

    // Mudar o filtro escreve a URL inteira de uma vez e volta à página 1, sem deixar a publicação aberta.
    const setFilters = (patch) => writeParams({ status: status === "all" ? "" : status, source: source === "all" ? "" : source, asset: asset === "all" ? "" : asset, ...patch, page: "", post: "" });
    const goStatus = (s) => setFilters({ status: s === "all" ? "" : s });
    const goPage = (n) => writeParams({ page: n <= 1 ? "" : n, post: "" });
    const toggleDetails = (row) => writeParams({ post: postParam === row.id ? "" : row.id });
    const colSpan = 5 + METRIC_COLUMNS.length + 1;

    return (
        <div style={{ minHeight: "100vh", background: "var(--mw-bg)", color: "var(--mw-text-1)", padding: "20px 16px" }}>
            <div style={{ maxWidth: 1180, margin: "0 auto", display: "grid", gap: 14 }}>
                <header style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                    <h1 style={{ fontSize: 22, margin: 0 }}>{TEXT.title}</h1>
                    <span style={{ color: "var(--mw-text-2)", fontSize: 13, flex: 1, minWidth: 200 }}>{TEXT.subtitle}</span>
                    <button type="button" className="mw-btn mw-btn-secondary" data-testid="publications-sync" onClick={sync} disabled={syncing || busy}>
                        {syncing ? TEXT.syncing : TEXT.sync}
                    </button>
                    <a className="mw-btn mw-btn-primary" href={hrefForRoute("adminMarketingCreate")} data-testid="publications-create" style={linkBtn}>{TEXT.create}</a>
                </header>

                <div style={{ fontSize: 12, color: "var(--mw-text-3)", marginTop: -6 }} data-testid="publications-last-sync">
                    {TEXT.lastSync}: {lastSync ? formatDateTime(lastSync) : TEXT.never}
                </div>

                {syncError && (
                    <div data-testid="publications-sync-warning" style={{ ...card, color: "var(--mw-flip)", fontSize: 13 }}>
                        {TEXT.syncWarn(explainSyncError(syncError))}
                    </div>
                )}
                {message && <div role="status" data-testid="publications-message" style={{ ...card, padding: 12, fontSize: 14 }}>{message}</div>}
                {error && <div role="alert" data-testid="publications-error" style={{ ...card, color: "var(--mw-neg)" }}>{error}</div>}

                <section data-testid="publications-kpis" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 10 }}>
                    <Kpi testId="kpi-published" label="Publicadas" value={loading ? "—" : totals.published} hint={totals.removed ? `${totals.removed} removidas no Instagram` : undefined} tone="pos" onClick={() => goStatus("published")} />
                    <Kpi testId="kpi-views" label="Visualizações" value={metricKpi(totals.views)} hint={noMetrics && !loading ? "sem métricas ainda" : undefined} />
                    <Kpi testId="kpi-reach" label="Alcance" value={metricKpi(totals.reach)} />
                    <Kpi testId="kpi-interactions" label="Interações" value={metricKpi(totals.interactions)} hint="curtidas, comentários, salvos e compart." />
                    <Kpi testId="kpi-open" label="Em aberto" value={loading ? "—" : totals.open} tone="var(--mw-flip)" onClick={() => goStatus("open")} />
                </section>

                <section style={{ ...card, display: "grid", gap: 10 }}>
                    <div style={toolbar}>
                        <label style={fieldLabel}>
                            Situação
                            <select data-testid="publications-status-select" value={status} onChange={(e) => goStatus(e.target.value)} style={{ ...input, minWidth: 190 }}>
                                {STATUS_FILTERS.map((f) => <option key={f} value={f}>{FILTER_LABEL.status[f]}</option>)}
                            </select>
                        </label>
                        <label style={fieldLabel}>
                            Origem
                            <select data-testid="publications-source-select" value={source} onChange={(e) => setFilters({ source: e.target.value === "all" ? "" : e.target.value })} style={{ ...input, minWidth: 170 }}>
                                {SOURCE_FILTERS.map((f) => <option key={f} value={f}>{FILTER_LABEL.source[f]}</option>)}
                            </select>
                        </label>
                        <label style={fieldLabel}>
                            Ativo
                            <select data-testid="publications-asset-select" value={asset} onChange={(e) => setFilters({ asset: e.target.value === "all" ? "" : e.target.value })} style={{ ...input, minWidth: 150 }}>
                                {ASSET_FILTERS.map((f) => <option key={f} value={f}>{FILTER_LABEL.asset[f]}</option>)}
                            </select>
                        </label>
                    </div>

                    <div style={{ overflowX: "auto" }}>
                        <table style={{ width: "100%", borderCollapse: "collapse" }} data-testid="publications-table">
                            <thead>
                                <tr>
                                    <th style={th}>Data</th>
                                    <th style={th}>Ativo</th>
                                    <th style={th}>Origem</th>
                                    <th style={th}>Situação</th>
                                    <th style={th}>Legenda</th>
                                    {METRIC_COLUMNS.map(([name, label]) => <th key={name} style={{ ...th, textAlign: "right" }}>{label}</th>)}
                                    <th style={th} />
                                </tr>
                            </thead>
                            <tbody>
                                {view.items.map((row) => {
                                    const open = postParam === row.id;
                                    return (
                                        <Fragment key={row.key}>
                                            <tr data-testid={`publication-row-${row.key}`}>
                                                <td style={{ ...td, whiteSpace: "nowrap" }}>
                                                    {rowActions(row).openInstagram
                                                        ? <a href={row.permalink} target="_blank" rel="noopener noreferrer" data-testid={`publication-date-link-${row.key}`} style={{ color: "inherit", textDecoration: "underline" }}>{formatDate(row.date)}</a>
                                                        : formatDate(row.date)}
                                                </td>
                                                <td style={td}>{row.asset || "—"}</td>
                                                <td style={{ ...td, whiteSpace: "nowrap" }}>{row.source === "system" ? TEXT.sourceSystem : TEXT.sourceExternal}</td>
                                                <td style={td}><StatusBadge row={row} /></td>
                                                <td style={{ ...td, maxWidth: 260, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={row.caption}>
                                                    {rowActions(row).openInstagram
                                                        ? <a href={row.permalink} target="_blank" rel="noopener noreferrer" data-testid={`publication-caption-link-${row.key}`} style={{ color: "inherit", textDecoration: "underline" }}>{captionPreview(row.caption) || TEXT.openPost}</a>
                                                        : (captionPreview(row.caption) || "—")}
                                                </td>
                                                {METRIC_COLUMNS.map(([name]) => (
                                                    <td key={name} style={{ ...td, textAlign: "right", fontVariantNumeric: "tabular-nums" }}>{formatCount(metricValue(row, name))}</td>
                                                ))}
                                                <td style={{ ...td, textAlign: "right", whiteSpace: "nowrap" }}>
                                                    {rowActions(row).openInstagram && (
                                                        <a className="mw-btn mw-btn-secondary" href={row.permalink} target="_blank" rel="noopener noreferrer" data-testid={`publication-row-link-${row.key}`} style={{ ...linkBtn, marginRight: 8 }}>{TEXT.openPost}</a>
                                                    )}
                                                    <button type="button" className="mw-btn mw-btn-secondary" data-testid={`publication-toggle-${row.key}`} aria-expanded={open} onClick={() => toggleDetails(row)}>
                                                        {open ? TEXT.hideDetails : TEXT.details}
                                                    </button>
                                                </td>
                                            </tr>
                                            {open && (
                                                <tr>
                                                    <td colSpan={colSpan} style={{ ...td, background: "var(--mw-bg)" }}>
                                                        <Details key={row.key} row={row} version={version} busy={busy} onWithdraw={withdraw} onRemove={remove} onRemoveOnInstagram={removeOnInstagram} />
                                                    </td>
                                                </tr>
                                            )}
                                        </Fragment>
                                    );
                                })}
                            </tbody>
                        </table>
                        {loading && <div style={{ padding: 14, color: "var(--mw-text-2)" }}>{TEXT.loading}</div>}
                        {!loading && filtered.length === 0 && <div data-testid="publications-empty" style={{ padding: 14, color: "var(--mw-text-2)" }}>{TEXT.empty}</div>}
                    </div>

                    {filtered.length > PAGE_SIZE && (
                        <div style={{ display: "flex", gap: 10, alignItems: "center", justifyContent: "flex-end", fontSize: 13 }}>
                            <span style={{ color: "var(--mw-text-2)" }}>{filtered.length} publicações · página {view.page} de {view.pages}</span>
                            <button type="button" className="mw-btn mw-btn-secondary" data-testid="page-prev" disabled={view.page <= 1} onClick={() => goPage(view.page - 1)}>{TEXT.prev}</button>
                            <button type="button" className="mw-btn mw-btn-secondary" data-testid="page-next" disabled={view.page >= view.pages} onClick={() => goPage(view.page + 1)}>{TEXT.next}</button>
                        </div>
                    )}
                </section>
            </div>
        </div>
    );
}
