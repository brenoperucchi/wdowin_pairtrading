import { Fragment, useCallback, useEffect, useState } from "react";
import { adminCall } from "./adminApi";
import { useUrlParam, writeParams } from "../utils/urlState";
import {
    CATEGORY_LABEL, CATEGORY_TONE, EVENT_FILTERS, FILTER_LABEL, PAGE_SIZE, STATUS_FILTERS,
    billingTypeLabel, chargeStatus, customersQuery, eventStatus, formatDate, formatDateTime, formatMoney,
    eventsQuery, isResendable, matchLabel, pageCount, readEventFilter, readPage, readStatusFilter, readTab, readUserId,
} from "./paymentsLogic";

// Administração de pagamentos (somente plano admin). Caminho /admin/payments.
// Mostra quantos clientes pagam e quantos não, as cobranças de cada um (vindas da Asaas) e o registro dos
// avisos de pagamento (webhook). Filtro, busca, página, aba e cliente aberto ficam na URL.
// Reenviar uma cobrança: a Asaas já avisa o cliente sozinha; aqui se copia ou abre o link da cobrança para
// mandar por outro canal. Não existe reenvio de aviso pela API da Asaas.

const TEXT = {
    title: "Pagamentos",
    subtitle: "Quem está pagando, quem não está e as cobranças de cada cliente. Dados da Asaas.",
    sandbox: "Asaas em modo de teste (sandbox): os valores abaixo não são dinheiro de verdade.",
    reload: "Atualizar",
    tabs: { customers: "Clientes", events: "Avisos de pagamento" },
    search: "Buscar por nome ou e-mail",
    loading: "Carregando…",
    loadError: "Não foi possível carregar",
    empty: "Nenhum cliente neste filtro.",
    emptyEvents: "Nenhum aviso neste filtro.",
    charges: "Cobranças",
    hideCharges: "Fechar",
    noSubscription: "Este cliente não tem assinatura na Asaas.",
    chargesError: "Não foi possível consultar a Asaas",
    copyLink: "Copiar link",
    copied: "Link copiado",
    openLink: "Abrir cobrança",
    resendHint: "Para reenviar: copie o link e mande ao cliente. A Asaas já avisa o cliente por conta própria.",
    failedHint: "Eventos que falharam ficam parados. Corrija a causa e reenvie pelo painel da Asaas.",
    noOwner: "Sem cliente identificado",
    clientEvents: "Avisos",
    filterUser: "Cliente",
    clearUser: "Ver todos os avisos",
    prev: "Anterior",
    next: "Próxima",
};

const card = { background: "var(--mw-card)", border: "1px solid var(--mw-hairline)", borderRadius: 10, padding: 14 };
const toolbar = { display: "flex", gap: 12, flexWrap: "wrap", alignItems: "flex-end" };
const fieldLabel = { display: "grid", gap: 4, fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600 };
const th = { textAlign: "left", fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600, padding: "6px 8px", whiteSpace: "nowrap" };
const td = { padding: "8px", fontSize: 13, borderTop: "1px solid var(--mw-hairline)", verticalAlign: "middle" };
const input = { height: 34, boxSizing: "border-box", padding: "0 10px", borderRadius: 6, border: "1px solid var(--mw-hairline-strong)", background: "var(--mw-bg)", color: "var(--mw-text-1)", fontSize: 13 };
const TONE = { ok: "var(--mw-pos)", warn: "var(--mw-flip)", neg: "var(--mw-neg)", info: "var(--mw-accent)", muted: "var(--mw-text-3)" };

// Contagem ao lado do nome da opção (só para as situações que o servidor conta).
function countSuffix(filter, counts, summary) {
    if (filter === "all") return ` (${summary.total ?? 0})`;
    if (filter === "not_paying") return ` (${summary.not_paying ?? 0})`;
    return ` (${counts[filter] ?? 0})`;
}

function Badge({ tone, children, testId }) {
    const color = TONE[tone] || TONE.muted;
    return <span data-testid={testId} style={{ color, border: `1px solid ${color}`, borderRadius: 999, padding: "1px 8px", fontSize: 12, whiteSpace: "nowrap" }}>{children}</span>;
}

function Chip({ active, onClick, children, testId }) {
    return (
        <button
            type="button"
            data-testid={testId}
            aria-pressed={active}
            onClick={onClick}
            style={{ height: 28, padding: "0 12px", borderRadius: 999, fontSize: 12, fontWeight: 600, cursor: "pointer", border: "1px solid var(--mw-hairline-strong)", background: active ? "var(--mw-accent)" : "transparent", color: active ? "var(--mw-accent-on)" : "var(--mw-text-2)" }}
        >
            {children}
        </button>
    );
}

function Kpi({ label, value, hint, onClick, testId, tone }) {
    const body = (
        <>
            <div style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{label}</div>
            <div style={{ fontSize: 24, fontWeight: 700, color: tone ? TONE[tone] : "var(--mw-text-1)" }}>{value}</div>
            {hint && <div style={{ fontSize: 11, color: "var(--mw-text-3)" }}>{hint}</div>}
        </>
    );
    return onClick ? (
        <button type="button" data-testid={testId} onClick={onClick} style={{ ...card, textAlign: "left", cursor: "pointer", color: "inherit" }}>{body}</button>
    ) : (
        <div data-testid={testId} style={card}>{body}</div>
    );
}

function Charges({ userId }) {
    const [state, setState] = useState({ loading: true, charges: [], reason: "", error: "" });
    const [copied, setCopied] = useState("");

    useEffect(() => {
        let alive = true;
        adminCall(`/payments/customers/${userId}/charges`)
            .then((r) => alive && setState({ loading: false, charges: r.charges || [], reason: r.reason || "", error: "" }))
            .catch((e) => alive && setState({ loading: false, charges: [], reason: "", error: e.message }));
        return () => { alive = false; };
    }, [userId]);

    const copy = async (url, id) => {
        try {
            await navigator.clipboard.writeText(url);
            setCopied(id);
            setTimeout(() => setCopied(""), 2000);
        } catch {
            window.prompt(TEXT.copyLink, url);
        }
    };

    if (state.loading) return <div style={{ padding: 8, color: "var(--mw-text-2)" }}>{TEXT.loading}</div>;
    if (state.error) return <div role="alert" data-testid="charges-error" style={{ padding: 8, color: "var(--mw-neg)" }}>{TEXT.chargesError}: {state.error}</div>;
    if (state.reason === "no_subscription") return <div data-testid="charges-none" style={{ padding: 8, color: "var(--mw-text-2)" }}>{TEXT.noSubscription}</div>;
    return (
        <div data-testid="charges" style={{ padding: "4px 8px 8px" }}>
            <table style={{ width: "100%", borderCollapse: "collapse" }}>
                <thead>
                    <tr><th style={th}>Vencimento</th><th style={th}>Valor</th><th style={th}>Forma</th><th style={th}>Situação</th><th style={th}>Pago em</th><th style={th} /></tr>
                </thead>
                <tbody>
                    {state.charges.map((c) => {
                        const st = chargeStatus(c.status);
                        return (
                            <tr key={c.id} data-testid={`charge-${c.id}`}>
                                <td style={td}>{formatDate(c.due_date)}</td>
                                <td style={td}>{formatMoney(c.value)}</td>
                                <td style={td}>{billingTypeLabel(c.billing_type)}</td>
                                <td style={td}><Badge tone={st.tone}>{st.label}</Badge></td>
                                <td style={td}>{formatDate(c.payment_date)}</td>
                                <td style={{ ...td, whiteSpace: "nowrap", textAlign: "right" }}>
                                    {c.invoice_url && (
                                        <>
                                            {isResendable(c) && (
                                                <button type="button" className="mw-btn mw-btn-secondary" data-testid={`charge-copy-${c.id}`} onClick={() => copy(c.invoice_url, c.id)} style={{ marginRight: 6 }}>
                                                    {copied === c.id ? TEXT.copied : TEXT.copyLink}
                                                </button>
                                            )}
                                            <a className="mw-btn mw-btn-secondary" href={c.invoice_url} target="_blank" rel="noopener noreferrer" data-testid={`charge-open-${c.id}`} style={{ textDecoration: "none" }}>{TEXT.openLink}</a>
                                        </>
                                    )}
                                </td>
                            </tr>
                        );
                    })}
                </tbody>
            </table>
            {state.charges.some(isResendable) && <p style={{ margin: "8px 0 0", fontSize: 12, color: "var(--mw-text-3)" }}>{TEXT.resendHint}</p>}
        </div>
    );
}

export default function AdminPayments() {
    const [tabParam] = useUrlParam("tab");
    const [statusParam] = useUrlParam("status");
    const [qParam, setQ] = useUrlParam("q");
    const [pageParam, setPage] = useUrlParam("page");
    const [eventParam] = useUrlParam("event_status");
    const [customerParam, setCustomer] = useUrlParam("customer");
    const [userParam] = useUrlParam("user");
    const tab = readTab(tabParam);
    const status = readStatusFilter(statusParam);
    const page = readPage(pageParam);
    const eventFilter = readEventFilter(eventParam);
    const openId = Number.parseInt(customerParam, 10) || 0;
    const eventUser = readUserId(userParam);

    const [search, setSearch] = useState(qParam);
    const [summary, setSummary] = useState(null);
    const [list, setList] = useState({ total: 0, customers: [] });
    const [events, setEvents] = useState([]);
    const [error, setError] = useState("");
    const [loading, setLoading] = useState(true);
    const [tick, setTick] = useState(0);

    // A caixa de busca escreve na URL com um pequeno atraso (e volta à página 1).
    useEffect(() => {
        if (search === qParam) return undefined;
        const t = setTimeout(() => { setQ(search, { replace: true }); setPage(""); }, 350);
        return () => clearTimeout(t);
    }, [search, qParam, setQ, setPage]);

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const [s, c] = await Promise.all([
                adminCall("/payments/summary"),
                tab === "customers" ? adminCall(`/payments/customers?${customersQuery({ status, q: qParam, page })}`) : Promise.resolve(null),
            ]);
            setSummary(s);
            if (c) setList({ total: c.total, customers: c.customers || [] });
            if (tab === "events") {
                const e = await adminCall(`/payments/events?${eventsQuery({ status: eventFilter, user: eventUser })}`);
                setEvents(e.events || []);
            }
            setError("");
        } catch (e) {
            setError(`${TEXT.loadError}: ${e.message}`);
        } finally {
            setLoading(false);
        }
    }, [tab, status, qParam, page, eventFilter, eventUser]);

    useEffect(() => { load(); }, [load, tick]);

    const counts = summary?.counts || {};
    const failed = summary?.events?.failed || 0;
    const pages = pageCount(list.total);
    // Cada mudança de tela escreve a URL inteira de uma vez, sem deixar para trás o cliente aberto nem a página.
    const goStatus = (s) => writeParams({ tab: "", status: s === "all" ? "" : s, page: "", customer: "" });
    const goTab = (k) => writeParams({ tab: k === "customers" ? "" : k, page: "", customer: "" });
    const goEvents = (f) => writeParams({ tab: "events", event_status: f === "all" ? "" : f, customer: "", user: eventUser ? String(eventUser) : "" });
    const goUserEvents = (id) => writeParams({ tab: "events", event_status: "", customer: "", user: String(id) });
    const clearUser = () => writeParams({ user: "" });

    return (
        <div style={{ minHeight: "100vh", background: "var(--mw-bg)", color: "var(--mw-text-1)", padding: "20px 16px" }}>
            <div style={{ maxWidth: 1180, margin: "0 auto", display: "grid", gap: 14 }}>
                <header style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                    <h1 style={{ fontSize: 22, margin: 0 }}>{TEXT.title}</h1>
                    <span style={{ color: "var(--mw-text-2)", fontSize: 13, flex: 1, minWidth: 200 }}>{TEXT.subtitle}</span>
                    <button type="button" className="mw-btn mw-btn-secondary" data-testid="payments-reload" onClick={() => setTick((n) => n + 1)} disabled={loading}>{TEXT.reload}</button>
                </header>

                {summary?.sandbox === true && <div data-testid="payments-sandbox" style={{ ...card, color: "var(--mw-flip)", fontSize: 13 }}>{TEXT.sandbox}</div>}
                {error && <div role="alert" data-testid="payments-error" style={{ ...card, color: "var(--mw-neg)" }}>{error}</div>}

                <section data-testid="payments-kpis" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))", gap: 10 }}>
                    <Kpi testId="kpi-paying" label="Pagando" value={summary ? counts.paying ?? 0 : "—"} tone="ok" onClick={() => goStatus("paying")} />
                    <Kpi testId="kpi-not-paying" label="Não pagantes" value={summary ? summary.not_paying ?? 0 : "—"} hint="atraso, suspensos, cancelados e teste vencido" tone="warn" onClick={() => goStatus("not_paying")} />
                    <Kpi testId="kpi-overdue" label="Em atraso" value={summary ? counts.overdue ?? 0 : "—"} onClick={() => goStatus("overdue")} />
                    <Kpi testId="kpi-trial" label="Em teste" value={summary ? counts.trial ?? 0 : "—"} onClick={() => goStatus("trial")} />
                    <Kpi testId="kpi-mrr" label="Receita mensal" value={summary ? formatMoney(summary.mrr) : "—"} hint="soma dos planos de quem está pagando" />
                    <Kpi testId="kpi-failed" label="Avisos com falha" value={summary ? failed : "—"} tone={failed ? "neg" : undefined} onClick={() => goEvents("failed")} />
                </section>

                <div role="tablist" style={{ display: "flex", gap: 6 }}>
                    {Object.entries(TEXT.tabs).map(([k, label]) => (
                        <Chip key={k} testId={`payments-tab-${k}`} active={tab === k} onClick={() => goTab(k)}>{label}</Chip>
                    ))}
                </div>

                {tab === "customers" && (
                    <section style={{ ...card, display: "grid", gap: 10 }}>
                        <div style={toolbar}>
                            <label style={fieldLabel}>
                                Situação
                                <select data-testid="payments-status-select" value={status} onChange={(e) => goStatus(e.target.value)} style={{ ...input, minWidth: 190 }}>
                                    {STATUS_FILTERS.map((f) => (
                                        <option key={f} value={f}>{FILTER_LABEL[f]}{summary ? countSuffix(f, counts, summary) : ""}</option>
                                    ))}
                                </select>
                            </label>
                            <label style={{ ...fieldLabel, flex: 1, minWidth: 220 }}>
                                Busca
                                <input
                                    type="search"
                                    data-testid="payments-search"
                                    aria-label={TEXT.search}
                                    placeholder={TEXT.search}
                                    value={search}
                                    onChange={(e) => setSearch(e.target.value)}
                                    style={{ ...input, width: "100%" }}
                                />
                            </label>
                        </div>

                        <div style={{ overflowX: "auto" }}>
                            <table style={{ width: "100%", borderCollapse: "collapse" }} data-testid="customers-table">
                                <thead>
                                    <tr><th style={th}>Cliente</th><th style={th}>Plano</th><th style={th}>Situação</th><th style={th}>Acesso até</th><th style={th}>Último login</th><th style={th} /></tr>
                                </thead>
                                <tbody>
                                    {list.customers.map((c) => {
                                        const open = openId === c.user_id;
                                        return (
                                            <Fragment key={c.user_id}>
                                                <tr data-testid={`customer-${c.user_id}`}>
                                                    <td style={td}>
                                                        <div style={{ fontWeight: 600 }}>{c.full_name || c.email}</div>
                                                        {c.full_name && <div style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{c.email}</div>}
                                                    </td>
                                                    <td style={td}>{String(c.plan || "").toUpperCase() || "—"}</td>
                                                    <td style={td}><Badge tone={CATEGORY_TONE[c.category]}>{CATEGORY_LABEL[c.category] || c.category}</Badge></td>
                                                    <td style={td}>{formatDate(c.expires_at)}</td>
                                                    <td style={td}>{formatDate(c.last_login_at)}</td>
                                                    <td style={{ ...td, textAlign: "right", whiteSpace: "nowrap" }}>
                                                        <button type="button" className="mw-btn mw-btn-secondary" data-testid={`customer-events-${c.user_id}`} onClick={() => goUserEvents(c.user_id)} style={{ marginRight: 6 }}>
                                                            {TEXT.clientEvents}
                                                        </button>
                                                        <button type="button" className="mw-btn mw-btn-secondary" data-testid={`customer-charges-${c.user_id}`} aria-expanded={open} onClick={() => setCustomer(open ? "" : c.user_id)}>
                                                            {open ? TEXT.hideCharges : TEXT.charges}
                                                        </button>
                                                    </td>
                                                </tr>
                                                {open && (
                                                    <tr><td colSpan={6} style={{ ...td, background: "var(--mw-bg)" }}><Charges userId={c.user_id} /></td></tr>
                                                )}
                                            </Fragment>
                                        );
                                    })}
                                </tbody>
                            </table>
                            {!loading && list.customers.length === 0 && <div data-testid="customers-empty" style={{ padding: 14, color: "var(--mw-text-2)" }}>{TEXT.empty}</div>}
                        </div>

                        {list.total > PAGE_SIZE && (
                            <div style={{ display: "flex", gap: 10, alignItems: "center", justifyContent: "flex-end", fontSize: 13 }}>
                                <span style={{ color: "var(--mw-text-2)" }}>{list.total} clientes · página {Math.min(page, pages)} de {pages}</span>
                                <button type="button" className="mw-btn mw-btn-secondary" data-testid="page-prev" disabled={page <= 1} onClick={() => setPage(page - 1 <= 1 ? "" : page - 1)}>{TEXT.prev}</button>
                                <button type="button" className="mw-btn mw-btn-secondary" data-testid="page-next" disabled={page >= pages} onClick={() => setPage(page + 1)}>{TEXT.next}</button>
                            </div>
                        )}
                    </section>
                )}

                {tab === "events" && (
                    <section style={{ ...card, display: "grid", gap: 10 }}>
                        <div style={toolbar}>
                            <label style={fieldLabel}>
                                Situação do aviso
                                <select data-testid="event-status-select" value={eventFilter} onChange={(e) => goEvents(e.target.value)} style={{ ...input, minWidth: 190 }}>
                                    {EVENT_FILTERS.map((f) => <option key={f} value={f}>{f === "all" ? "Todos" : eventStatus(f).label}</option>)}
                                </select>
                            </label>
                        </div>
                        {eventUser > 0 && (
                            <div data-testid="events-user-filter" style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 13 }}>
                                <span style={{ color: "var(--mw-text-2)" }}>{TEXT.filterUser}:</span>
                                <strong>{events.find((e) => e.user?.id === eventUser)?.user?.email || `#${eventUser}`}</strong>
                                <button type="button" className="mw-btn mw-btn-secondary" data-testid="events-user-clear" onClick={clearUser}>{TEXT.clearUser}</button>
                            </div>
                        )}
                        {failed > 0 && <div data-testid="events-failed-hint" style={{ fontSize: 12, color: "var(--mw-neg)" }}>{TEXT.failedHint}</div>}
                        <div style={{ overflowX: "auto" }}>
                            <table style={{ width: "100%", borderCollapse: "collapse" }} data-testid="events-table">
                                <thead><tr><th style={th}>Recebido em</th><th style={th}>Cliente</th><th style={th}>Evento</th><th style={th}>Cobrança</th><th style={th}>Situação</th><th style={th}>Detalhe</th></tr></thead>
                                <tbody>
                                    {events.map((e) => {
                                        const st = eventStatus(e.status);
                                        return (
                                            <tr key={e.id} data-testid={`event-${e.id}`}>
                                                <td style={td}>{formatDateTime(e.created_at)}</td>
                                                <td style={td} data-testid={`event-user-${e.id}`}>
                                                    {e.user ? (
                                                        <a href={`?customer=${e.user.id}&q=${encodeURIComponent(e.user.email)}`} title={matchLabel(e.user.matched_by)} style={{ color: "var(--mw-accent)", textDecoration: "none", fontWeight: 600 }}>
                                                            {e.user.full_name || e.user.email}
                                                        </a>
                                                    ) : (
                                                        <span style={{ color: "var(--mw-text-3)" }}>{TEXT.noOwner}</span>
                                                    )}
                                                    {e.user?.full_name && <div style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{e.user.email}</div>}
                                                </td>
                                                <td style={{ ...td, fontFamily: "var(--mono, monospace)", fontSize: 12 }}>{e.event_type}</td>
                                                <td style={td}>
                                                    {e.payment?.value != null ? `${formatMoney(e.payment.value)} · ${billingTypeLabel(e.payment.billing_type)}` : "—"}
                                                    {e.payment?.due_date && <div style={{ fontSize: 12, color: "var(--mw-text-3)" }}>venc. {formatDate(e.payment.due_date)}</div>}
                                                </td>
                                                <td style={td}><Badge tone={st.tone}>{st.label}</Badge></td>
                                                <td style={{ ...td, color: "var(--mw-text-2)" }}>{e.detail || "—"}</td>
                                            </tr>
                                        );
                                    })}
                                </tbody>
                            </table>
                            {!loading && events.length === 0 && <div data-testid="events-empty" style={{ padding: 14, color: "var(--mw-text-2)" }}>{TEXT.emptyEvents}</div>}
                        </div>
                    </section>
                )}
            </div>
        </div>
    );
}
