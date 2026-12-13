import { useCallback, useEffect, useState } from "react";
import { adminCall } from "./adminApi";
import { formatDateTime } from "./paymentsLogic";
import { useUrlParam } from "../utils/urlState";
import {
    CYCLES, PLAN_LABEL, PLAN_ORDER, SECRET_LABEL, SOURCE_LABEL,
    REQUEST_FILTERS, auditLine, buildSaveBody, directionLabel, environmentLabel, errorMessage, isDirty, isProductionKey,
    outcomeInfo, plansToDraft, requestTitle, requestsUrl,
} from "./asaasLogic";

// Pagamentos > Asaas (somente plano admin). Caminho /admin/payments/asaas.
// Toda a configuração da Asaas é feita aqui: chave da API, token do webhook, endereço do site e preços dos
// planos. Valores salvos valem na hora (sem reiniciar o serviço) e mandam sobre o .env do servidor.
// Os segredos nunca voltam para o navegador: a tela só mostra se está configurado, de onde vem e o final.

const TONE = { ok: "var(--mw-pos)", warn: "var(--mw-flip)", neg: "var(--mw-neg)", info: "var(--mw-accent)", muted: "var(--mw-text-3)" };
const card = { background: "var(--mw-card)", border: "1px solid var(--mw-hairline)", borderRadius: 10, padding: 14 };
const fieldLabel = { display: "grid", gap: 4, fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600 };
const input = { height: 34, boxSizing: "border-box", padding: "0 10px", borderRadius: 6, border: "1px solid var(--mw-hairline-strong)", background: "var(--mw-bg)", color: "var(--mw-text-1)", fontSize: 13, width: "100%" };
const th = { textAlign: "left", fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600, padding: "6px 8px", whiteSpace: "nowrap" };
const td = { padding: "8px", fontSize: 13, borderTop: "1px solid var(--mw-hairline)", verticalAlign: "middle" };

const TEXT = {
    title: "Pagamentos · Asaas",
    subtitle: "Chave, token do webhook, endereço do site e preços dos planos. O que você salvar aqui vale na hora.",
    loading: "Carregando…",
    test: "Testar conexão",
    testing: "Testando…",
    testOk: "Conexão com a Asaas funcionando.",
    save: "Salvar alterações",
    saving: "Salvando…",
    saved: "Alterações salvas.",
    nothing: "Nenhuma alteração para salvar.",
    secretHelp: "Cole o valor completo. O valor salvo nunca é mostrado de novo, só o final dele.",
    keepHint: "Deixe em branco para manter o atual.",
    generate: "Gerar token novo",
    generated: "Token gerado. Copie agora e cole no painel da Asaas: ele não aparece de novo.",
    copy: "Copiar",
    copied: "Copiado",
    remove: "Voltar ao servidor",
    removeHint: "Apaga o valor salvo no painel; passa a valer o do .env do servidor (se houver).",
    prodConfirm: "Esta é uma chave de PRODUÇÃO: as cobranças serão reais. Marque para confirmar.",
    unreadable: "Há valor salvo que não pôde ser lido (a chave de cifra mudou). Está valendo o do servidor. Salve de novo.",
    crypto: "Cifra dos segredos",
    webhookTitle: "Webhook",
    webhookHelp: "No painel da Asaas, em Integrações > Webhooks, cadastre esta URL, use o token acima e envie os eventos de cobrança (PAYMENT_*) e de assinatura (SUBSCRIPTION_*).",
    plansTitle: "Planos e preços",
    plansHelp: "Plano sem preço não é vendido. Valores entre R$ 5,00 e R$ 10.000,00.",
    history: "Histórico de mudanças",
    noHistory: "Nenhuma mudança registrada ainda.",
};

function Badge({ tone, children, testId }) {
    const color = TONE[tone] || TONE.muted;
    return <span data-testid={testId} style={{ color, border: `1px solid ${color}`, borderRadius: 999, padding: "1px 8px", fontSize: 12, whiteSpace: "nowrap" }}>{children}</span>;
}

function CopyButton({ value, testId }) {
    const [done, setDone] = useState(false);
    const onCopy = async () => {
        try {
            await navigator.clipboard.writeText(value);
            setDone(true);
            setTimeout(() => setDone(false), 1800);
        } catch { /* sem permissão de área de transferência: o texto continua selecionável */ }
    };
    return <button type="button" className="mw-btn mw-btn-secondary" data-testid={testId} onClick={onCopy}>{done ? TEXT.copied : TEXT.copy}</button>;
}

function SecretField({ field, info, value, onChange, onRemove, testId }) {
    const label = SECRET_LABEL[field];
    return (
        <div style={{ display: "grid", gap: 6 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                <strong style={{ fontSize: 13 }}>{label}</strong>
                <Badge tone={info?.configured ? "ok" : "muted"} testId={`${testId}-status`}>
                    {info?.configured ? `configurada · final ${info.last4 || "—"}` : "não configurada"}
                </Badge>
                <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{SOURCE_LABEL[info?.source || ""]}</span>
                {info?.source === "painel" && (
                    <button type="button" className="mw-btn mw-btn-secondary" title={TEXT.removeHint} data-testid={`${testId}-remove`} onClick={onRemove}>{TEXT.remove}</button>
                )}
            </div>
            <input
                type="password"
                autoComplete="new-password"
                spellCheck={false}
                style={input}
                data-testid={`${testId}-input`}
                placeholder={info?.configured ? TEXT.keepHint : TEXT.secretHelp}
                value={value}
                onChange={(e) => onChange(e.target.value)}
            />
        </div>
    );
}

function AsaasConfig() {
    const [data, setData] = useState(null);
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    const [loading, setLoading] = useState(true);
    const [busy, setBusy] = useState("");
    const [form, setForm] = useState({ asaas_api_key: "", asaas_webhook_token: "", app_base_url: "" });
    const [plansDraft, setPlansDraft] = useState({});
    const [needProd, setNeedProd] = useState(false);
    const [prodOk, setProdOk] = useState(false);
    const [generated, setGenerated] = useState("");

    const apply = useCallback((res) => {
        setData(res);
        setPlansDraft(plansToDraft(res.plans));
        setForm({ asaas_api_key: "", asaas_webhook_token: "", app_base_url: res.fields?.app_base_url?.value || "" });
        setNeedProd(false);
        setProdOk(false);
    }, []);

    useEffect(() => {
        let alive = true;
        setLoading(true);
        adminCall("/billing/asaas")
            .then((res) => { if (alive) { apply(res); setError(""); } })
            .catch((e) => { if (alive) setError(errorMessage(e)); })
            .finally(() => { if (alive) setLoading(false); });
        return () => { alive = false; };
    }, [apply]);

    const savedPlans = data?.plans || {};
    // O endereço do site conta como "preenchido" só quando mudou em relação ao salvo.
    const formForSave = { ...form, app_base_url: form.app_base_url === (data?.fields?.app_base_url?.value || "") ? "" : form.app_base_url };
    const dirty = data ? isDirty({ form: formForSave, plansDraft, savedPlans }) : false;
    const env = environmentLabel(data?.environment);
    const pastingProd = isProductionKey(form.asaas_api_key);

    const run = async (name, fn) => {
        setBusy(name);
        setError("");
        setNotice("");
        try {
            await fn();
        } catch (e) {
            const m = errorMessage(e);
            if (m === "confirm_production") { setNeedProd(true); setError(TEXT.prodConfirm); } else setError(m);
        } finally {
            setBusy("");
        }
    };

    const onSave = () => run("save", async () => {
        const built = buildSaveBody({ form: formForSave, plansDraft, savedPlans, confirmProduction: prodOk });
        if (built.error) { setNotice(built.error === "Nada para salvar." ? TEXT.nothing : ""); if (built.error !== "Nada para salvar.") setError(built.error); return; }
        const res = await adminCall("/billing/asaas", { method: "PUT", body: JSON.stringify(built.body) });
        apply(res);
        setNotice([TEXT.saved, ...(res.warnings || [])].join(" "));
    });

    const onGenerate = () => run("gen", async () => {
        const res = await adminCall("/billing/asaas/webhook-token", { method: "POST" });
        setGenerated(res.generated_token || "");
        const { generated_token, ...rest } = res; // eslint-disable-line no-unused-vars
        apply(rest);
        setNotice(TEXT.generated);
    });

    const onRemove = (field) => run(`rm-${field}`, async () => {
        apply(await adminCall(`/billing/asaas/${field}`, { method: "DELETE" }));
        setNotice("Valor do painel removido.");
    });

    const onTest = () => run("test", async () => {
        const res = await adminCall("/billing/asaas/test", { method: "POST" });
        setNotice(`${TEXT.testOk} (${res.environment === "production" ? "produção" : "sandbox"})`);
    });

    if (loading) return <div style={{ padding: 20, color: "var(--mw-text-2)" }}>{TEXT.loading}</div>;

    return (
        <div style={{ minHeight: "100vh", background: "var(--mw-bg)", color: "var(--mw-text-1)", padding: "20px 16px" }}>
            <div style={{ maxWidth: 900, margin: "0 auto", display: "grid", gap: 14 }}>
                <header style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                    <h1 style={{ fontSize: 22, margin: 0 }}>{TEXT.title}</h1>
                    <Badge tone={env.tone} testId="asaas-env">{env.label}</Badge>
                    <span style={{ color: "var(--mw-text-2)", fontSize: 13, flex: 1, minWidth: 200 }}>{TEXT.subtitle}</span>
                    <button type="button" className="mw-btn mw-btn-secondary" data-testid="asaas-test" onClick={onTest} disabled={!!busy || !data?.fields?.asaas_api_key?.configured}>
                        {busy === "test" ? TEXT.testing : TEXT.test}
                    </button>
                </header>

                {error && <div role="alert" data-testid="asaas-error" style={{ ...card, color: "var(--mw-neg)", fontSize: 13 }}>{error}</div>}
                {notice && <div role="status" data-testid="asaas-notice" style={{ ...card, color: "var(--mw-pos)", fontSize: 13 }}>{notice}</div>}
                {data?.unreadable?.length > 0 && <div data-testid="asaas-unreadable" style={{ ...card, color: "var(--mw-flip)", fontSize: 13 }}>{TEXT.unreadable}</div>}
                <div style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{env.hint}</div>

                <section style={{ ...card, display: "grid", gap: 16 }} data-testid="asaas-connection">
                    <SecretField
                        testId="asaas-key"
                        field="asaas_api_key"
                        info={data?.fields?.asaas_api_key}
                        value={form.asaas_api_key}
                        onChange={(v) => setForm((f) => ({ ...f, asaas_api_key: v }))}
                        onRemove={() => onRemove("asaas_api_key")}
                    />
                    {(needProd || pastingProd) && (
                        <label data-testid="asaas-prod-confirm" style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 13, color: "var(--mw-neg)" }}>
                            <input type="checkbox" checked={prodOk} onChange={(e) => setProdOk(e.target.checked)} />
                            {TEXT.prodConfirm}
                        </label>
                    )}

                    <SecretField
                        testId="asaas-token"
                        field="asaas_webhook_token"
                        info={data?.fields?.asaas_webhook_token}
                        value={form.asaas_webhook_token}
                        onChange={(v) => setForm((f) => ({ ...f, asaas_webhook_token: v }))}
                        onRemove={() => onRemove("asaas_webhook_token")}
                    />
                    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                        <button type="button" className="mw-btn mw-btn-secondary" data-testid="asaas-generate" onClick={onGenerate} disabled={!!busy}>{TEXT.generate}</button>
                        {generated && (
                            <>
                                <code data-testid="asaas-generated" style={{ fontSize: 12, wordBreak: "break-all", color: "var(--mw-flip)" }}>{generated}</code>
                                <CopyButton value={generated} testId="asaas-generated-copy" />
                            </>
                        )}
                    </div>

                    <label style={fieldLabel}>
                        Endereço do site
                        <input style={input} data-testid="asaas-base-url" value={form.app_base_url} onChange={(e) => setForm((f) => ({ ...f, app_base_url: e.target.value }))} placeholder="https://www.magicwalls.com.br" />
                    </label>
                </section>

                <section style={{ ...card, display: "grid", gap: 8 }} data-testid="asaas-webhook">
                    <strong style={{ fontSize: 13 }}>{TEXT.webhookTitle}</strong>
                    <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                        <code data-testid="asaas-webhook-url" style={{ fontSize: 13, wordBreak: "break-all" }}>{data?.webhook_url}</code>
                        <CopyButton value={data?.webhook_url || ""} testId="asaas-webhook-copy" />
                    </div>
                    <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{TEXT.webhookHelp}</span>
                </section>

                <section style={card} data-testid="asaas-plans">
                    <strong style={{ fontSize: 13 }}>{TEXT.plansTitle}</strong>
                    <p style={{ margin: "4px 0 8px", fontSize: 12, color: "var(--mw-text-3)" }}>{TEXT.plansHelp}</p>
                    <table style={{ width: "100%", borderCollapse: "collapse" }}>
                        <thead><tr><th style={th}>Plano</th><th style={th}>Valor (R$)</th><th style={th}>Ciclo</th><th style={th}>Situação</th></tr></thead>
                        <tbody>
                            {PLAN_ORDER.map((key) => {
                                const d = plansDraft[key] || { price: "", cycle: "MONTHLY" };
                                const sellable = !!savedPlans[key]?.sellable;
                                return (
                                    <tr key={key} data-testid={`asaas-plan-${key}`}>
                                        <td style={td}><strong>{PLAN_LABEL[key]}</strong></td>
                                        <td style={{ ...td, width: 160 }}>
                                            <input style={input} inputMode="decimal" placeholder="97,00" aria-label={`Valor do plano ${PLAN_LABEL[key]}`} data-testid={`asaas-plan-${key}-price`} value={d.price} onChange={(e) => setPlansDraft((p) => ({ ...p, [key]: { ...d, price: e.target.value } }))} />
                                        </td>
                                        <td style={{ ...td, width: 140 }}>
                                            <select className="mw-select" aria-label={`Ciclo do plano ${PLAN_LABEL[key]}`} data-testid={`asaas-plan-${key}-cycle`} value={d.cycle} onChange={(e) => setPlansDraft((p) => ({ ...p, [key]: { ...d, cycle: e.target.value } }))}>
                                                {CYCLES.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
                                            </select>
                                        </td>
                                        <td style={td}><Badge tone={sellable ? "ok" : "muted"}>{sellable ? "À venda" : "Fora de venda"}</Badge></td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                </section>

                <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
                    <button type="button" className="mw-btn mw-btn-primary" data-testid="asaas-save" onClick={onSave} disabled={!!busy || !dirty || ((needProd || pastingProd) && !prodOk)}>
                        {busy === "save" ? TEXT.saving : TEXT.save}
                    </button>
                    <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{TEXT.crypto}: {data?.crypto}</span>
                </div>

                <section style={card} data-testid="asaas-history">
                    <strong style={{ fontSize: 13 }}>{TEXT.history}</strong>
                    {(data?.audit || []).length === 0 && <p style={{ margin: "8px 0 0", fontSize: 13, color: "var(--mw-text-3)" }}>{TEXT.noHistory}</p>}
                    <ul style={{ margin: "8px 0 0", padding: 0, listStyle: "none", display: "grid", gap: 4 }}>
                        {(data?.audit || []).map((row) => (
                            <li key={row.id} style={{ fontSize: 13, display: "flex", gap: 10 }}>
                                <span style={{ color: "var(--mw-text-3)", whiteSpace: "nowrap" }}>{formatDateTime(row.created_at)}</span>
                                <span>{auditLine(row)}</span>
                            </li>
                        ))}
                    </ul>
                </section>
            </div>
        </div>
    );
}

const STEP_ICON = { true: "✓", false: "✕" };
const pre = { margin: 0, padding: 10, borderRadius: 6, background: "var(--mw-bg)", border: "1px solid var(--mw-hairline)", fontSize: 12, lineHeight: 1.45, overflowX: "auto", whiteSpace: "pre-wrap", wordBreak: "break-word", maxHeight: 320 };

function RequestDetail({ id }) {
    const [row, setRow] = useState(null);
    const [error, setError] = useState("");
    useEffect(() => {
        let alive = true;
        setRow(null);
        adminCall(`/billing/asaas/requests/${id}`)
            .then((res) => { if (alive) setRow(res.request); })
            .catch((e) => { if (alive) setError(errorMessage(e)); });
        return () => { alive = false; };
    }, [id]);

    if (error) return <div role="alert" style={{ color: "var(--mw-neg)", fontSize: 13 }}>{error}</div>;
    if (!row) return <div style={{ color: "var(--mw-text-3)", fontSize: 13 }}>{TEXT.loading}</div>;
    const headers = Object.entries(row.request_headers || {});
    return (
        <div style={{ display: "grid", gap: 12 }} data-testid={`asaas-request-detail-${id}`}>
            <div style={{ fontSize: 13, color: "var(--mw-text-2)" }}>
                {directionLabel(row.direction)} · {row.method} {row.path} · HTTP {row.status_code || "sem resposta"} · {row.duration_ms} ms{row.ip ? ` · IP ${row.ip}` : ""}
            </div>
            {row.detail && <div style={{ fontSize: 13 }}>{row.detail}</div>}
            {(row.steps || []).length > 0 && (
                <div>
                    <strong style={{ fontSize: 12 }}>Passos</strong>
                    <ol style={{ margin: "4px 0 0", paddingLeft: 0, listStyle: "none", display: "grid", gap: 3 }}>
                        {row.steps.map((st, i) => (
                            <li key={i} style={{ fontSize: 13, display: "flex", gap: 8, color: st.ok ? "var(--mw-text-1)" : "var(--mw-neg)" }}>
                                <span aria-hidden>{STEP_ICON[!!st.ok]}</span>
                                <span><strong>{st.step}</strong>{st.note ? `: ${st.note}` : ""}</span>
                            </li>
                        ))}
                    </ol>
                </div>
            )}
            {headers.length > 0 && (
                <div>
                    <strong style={{ fontSize: 12 }}>Cabeçalhos (o token nunca é gravado: só mostramos se estava correto)</strong>
                    <pre style={pre}>{headers.map(([k, v]) => `${k}: ${v}`).join("\n")}</pre>
                </div>
            )}
            <div>
                <strong style={{ fontSize: 12 }}>{row.direction === "in" ? "Corpo recebido" : "Corpo enviado"}</strong>
                <pre style={pre} data-testid="asaas-request-body">{row.request_body || "(vazio)"}</pre>
            </div>
            <div>
                <strong style={{ fontSize: 12 }}>{row.direction === "in" ? "Resposta que demos" : "Resposta da Asaas"}</strong>
                <pre style={pre}>{row.response_body || "(vazio)"}</pre>
            </div>
            <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>CPF/CNPJ, e-mail, telefone, nome e chaves aparecem como ***.</span>
        </div>
    );
}

function AsaasRequests() {
    const [filter, setFilter] = useState("");
    const [rows, setRows] = useState(null);
    const [error, setError] = useState("");
    const [openId, setOpenId] = useState(0);
    const [tick, setTick] = useState(0);

    useEffect(() => {
        let alive = true;
        adminCall(requestsUrl(filter))
            .then((res) => { if (alive) { setRows(res.requests || []); setError(""); } })
            .catch((e) => { if (alive) setError(errorMessage(e)); });
        return () => { alive = false; };
    }, [filter, tick]);

    // Atualiza sozinha a cada 5 s enquanto a aba está aberta: é para acompanhar o teste ao vivo.
    useEffect(() => {
        const t = setInterval(() => setTick((n) => n + 1), 5000);
        return () => clearInterval(t);
    }, []);

    return (
        <section style={{ ...card, display: "grid", gap: 10 }} data-testid="asaas-requests">
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <select className="mw-select" aria-label="Filtro das requisições" data-testid="asaas-requests-filter" value={filter} onChange={(e) => { setFilter(e.target.value); setOpenId(0); }}>
                    {REQUEST_FILTERS.map((f) => <option key={f.id} value={f.id}>{f.label}</option>)}
                </select>
                <button type="button" className="mw-btn mw-btn-secondary" data-testid="asaas-requests-refresh" onClick={() => setTick((n) => n + 1)}>Atualizar</button>
                <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>Atualiza sozinha a cada 5 segundos. Clique numa linha para ver o log da requisição.</span>
            </div>
            {error && <div role="alert" style={{ color: "var(--mw-neg)", fontSize: 13 }}>{error}</div>}
            {rows && rows.length === 0 && <p style={{ margin: 0, fontSize: 13, color: "var(--mw-text-3)" }}>Nenhuma requisição registrada ainda. Os pedidos da Asaas ao webhook e as nossas chamadas à Asaas aparecem aqui.</p>}
            {rows && rows.length > 0 && (
                <table style={{ width: "100%", borderCollapse: "collapse" }}>
                    <thead><tr><th style={th}>Quando</th><th style={th}>Sentido</th><th style={th}>O que</th><th style={th}>HTTP</th><th style={th}>Resultado</th><th style={th}>Tempo</th></tr></thead>
                    <tbody>
                        {rows.map((r) => {
                            const o = outcomeInfo(r);
                            const open = openId === r.id;
                            return (
                                <FragmentRow key={r.id} open={open} colSpan={6} detail={open ? <RequestDetail id={r.id} /> : null}>
                                    <tr data-testid={`asaas-request-${r.id}`} onClick={() => setOpenId(open ? 0 : r.id)} style={{ cursor: "pointer", background: open ? "var(--mw-hover, transparent)" : "transparent" }} tabIndex={0} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpenId(open ? 0 : r.id); } }} aria-expanded={open}>
                                        <td style={{ ...td, whiteSpace: "nowrap" }}>{formatDateTime(r.created_at)}</td>
                                        <td style={td}>{directionLabel(r.direction)}</td>
                                        <td style={td}>{requestTitle(r)}</td>
                                        <td style={td}>{r.status_code || "—"}</td>
                                        <td style={td}><Badge tone={o.tone}>{o.label}</Badge></td>
                                        <td style={{ ...td, whiteSpace: "nowrap" }}>{r.duration_ms} ms</td>
                                    </tr>
                                </FragmentRow>
                            );
                        })}
                    </tbody>
                </table>
            )}
        </section>
    );
}

// Linha da tabela + linha de detalhe logo abaixo quando aberta.
function FragmentRow({ children, open, detail, colSpan }) {
    return (
        <>
            {children}
            {open && <tr><td colSpan={colSpan} style={{ ...td, background: "var(--mw-bg)" }}>{detail}</td></tr>}
        </>
    );
}

const TABS = [{ id: "config", label: "Configuração" }, { id: "requests", label: "Requisições" }];

export default function AdminAsaas() {
    const [aba, setAba] = useUrlParam("aba");
    const active = aba === "requisicoes" ? "requests" : "config";
    return (
        <div style={{ background: "var(--mw-bg)" }}>
            <div role="tablist" aria-label="Seções da Asaas" style={{ display: "flex", gap: 6, maxWidth: 900, margin: "0 auto", padding: "14px 16px 0" }}>
                {TABS.map((t) => (
                    <button key={t.id} type="button" role="tab" aria-selected={active === t.id} data-testid={`asaas-tab-${t.id}`}
                        className={active === t.id ? "mw-btn mw-btn-primary" : "mw-btn mw-btn-secondary"}
                        onClick={() => setAba(t.id === "requests" ? "requisicoes" : "")}>
                        {t.label}
                    </button>
                ))}
            </div>
            {active === "config" ? <AsaasConfig /> : (
                <div style={{ minHeight: "100vh", padding: "14px 16px" }}>
                    <div style={{ maxWidth: 900, margin: "0 auto", display: "grid", gap: 14 }}>
                        <h1 style={{ fontSize: 22, margin: 0 }}>Pagamentos · Asaas · Requisições</h1>
                        <AsaasRequests />
                    </div>
                </div>
            )}
        </div>
    );
}
