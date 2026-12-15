import { useCallback, useEffect, useState } from "react";
import { adminCall } from "./adminApi";
import { formatDateTime } from "./paymentsLogic";
import { mergeFeatures } from "../billing/publicPlansLogic";
import { CYCLES, PLAN_LABEL } from "./asaasLogic";
import { featuresFromText, LIMITS, PLAN_ORDER, toggleAccess, TRIAL_LIMITS, auditText, buildPlanPatch, isPlanDirty, parseTrialDays, planStatus, planToDraft, trialDaysError } from "./plansAdminLogic";

// Pagamentos > Planos (somente plano admin). Caminho /admin/plans.
// Preço, ciclo, textos da vitrine, destaque e selo de promoção de cada plano. Tudo fica no banco e vale na hora
// para a página pública de planos e para o checkout (sem reiniciar o serviço).

const HIGHLIGHT_HINT = "Só um plano fica em destaque por vez. Ao marcar este, o destaque sai do outro. Clique de novo no marcado para ficar sem destaque.";
const TONE = { ok: "var(--mw-pos)", warn: "var(--mw-flip)", muted: "var(--mw-text-3)" };
const card = { background: "var(--mw-card)", border: "1px solid var(--mw-hairline)", borderRadius: 10, padding: 14 };
const fieldLabel = { display: "grid", gap: 4, fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600 };
const input = { height: 34, boxSizing: "border-box", padding: "0 10px", borderRadius: 6, border: "1px solid var(--mw-hairline-strong)", background: "var(--mw-bg)", color: "var(--mw-text-1)", fontSize: 13, width: "100%" };

function Badge({ tone, children }) {
    const color = TONE[tone] || TONE.muted;
    return <span style={{ color, border: `1px solid ${color}`, borderRadius: 999, padding: "1px 8px", fontSize: 12, whiteSpace: "nowrap" }}>{children}</span>;
}

// Balão de aviso que aparece na hora (o title nativo do navegador demora cerca de um segundo).
function HintBubble({ text, testId }) {
    const [open, setOpen] = useState(false);
    return (
        <span style={{ position: "relative", display: "inline-flex" }} onMouseEnter={() => setOpen(true)} onMouseLeave={() => setOpen(false)}>
            <span tabIndex={0} role="img" aria-label={text} data-testid={testId} onFocus={() => setOpen(true)} onBlur={() => setOpen(false)}
                style={{ cursor: "help", color: "var(--mw-text-3)", border: "1px solid var(--mw-hairline-strong)", borderRadius: 999, width: 15, height: 15, fontSize: 10, display: "inline-flex", alignItems: "center", justifyContent: "center" }}>!</span>
            {open && (
                <span role="tooltip" data-testid={`${testId}-bubble`} style={{ position: "absolute", top: "calc(100% + 6px)", right: 0, zIndex: 20, width: 240, padding: "8px 10px", borderRadius: 8, background: "var(--mw-card)", border: "1px solid var(--mw-hairline-strong)", color: "var(--mw-text-1)", fontSize: 12, fontWeight: 400, lineHeight: 1.4, boxShadow: "0 6px 20px rgba(0,0,0,.35)" }}>{text}</span>
            )}
        </span>
    );
}

function PlanEditor({ plan, accessOptions, highlightKey, onPick, onSaved, onError }) {
    const [draft, setDraft] = useState(() => planToDraft(plan));
    const [busy, setBusy] = useState("");
    const [localError, setLocalError] = useState("");
    useEffect(() => { setDraft(planToDraft(plan)); setLocalError(""); }, [plan]);

    const set = (k, v) => setDraft((d) => ({ ...d, [k]: v }));
    // Destaque funciona como radio: quem manda é a escolha da tela (um plano só), não o rascunho de cada plano.
    const isHighlight = highlightKey === plan.key;
    const effective = { ...draft, highlight: isHighlight };
    const accessLabels = accessOptions.filter((o) => draft.access.includes(o.key)).map((o) => o.label);
    const showcase = mergeFeatures(accessLabels, featuresFromText(draft.featuresText));
    const dirty = isPlanDirty(effective, plan);
    const status = planStatus(plan);
    const key = plan.key;

    const save = async () => {
        const built = buildPlanPatch(effective, plan);
        if (built.error) { setLocalError(built.error); return; }
        if (!Object.keys(built.patch).length) return;
        setLocalError("");
        setBusy("save");
        try {
            onSaved(await adminCall(`/billing/plans/${key}`, { method: "PUT", body: JSON.stringify(built.patch) }), `Plano ${PLAN_LABEL[key]} salvo.`);
        } catch (e) { onError(String(e.message || e)); } finally { setBusy(""); }
    };
    const remove = async () => {
        if (!window.confirm(`Remover o plano ${PLAN_LABEL[key]}? Ele sai da venda e perde preço e textos. Quem já assina continua com o acesso.`)) return;
        setBusy("rm");
        try {
            onSaved(await adminCall(`/billing/plans/${key}`, { method: "DELETE" }), `Plano ${PLAN_LABEL[key]} removido.`);
        } catch (e) { onError(String(e.message || e)); } finally { setBusy(""); }
    };

    return (
        <section style={{ ...card, display: "grid", gap: 10 }} data-testid={`plan-${key}`}>
            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <strong style={{ fontSize: 15 }}>{PLAN_LABEL[key]}</strong>
                <Badge tone={status.tone}>{status.label}</Badge>
                {plan.highlight && <Badge tone="ok">Destaque na vitrine</Badge>}
                <span style={{ flex: 1 }} />
                <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13 }}>
                    <input type="radio" name="plan-highlight" data-testid={`plan-${key}-highlight`} checked={isHighlight} onChange={() => onPick(key)} onClick={() => { if (isHighlight) onPick(""); }} />
                    Plano em destaque
                    <HintBubble testId={`plan-${key}-highlight-hint`} text={HIGHLIGHT_HINT} />
                </label>
                <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13 }}>
                    <input type="checkbox" data-testid={`plan-${key}-enabled`} checked={draft.enabled} onChange={(e) => set("enabled", e.target.checked)} />
                    Ativo
                </label>
            </div>
            <div style={{ display: "grid", gap: 10, gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))" }}>
                <label style={fieldLabel}>Nome<input style={input} data-testid={`plan-${key}-name`} value={draft.name} maxLength={40} onChange={(e) => set("name", e.target.value)} /></label>
                <label style={fieldLabel}>Valor (R$)<input style={input} inputMode="decimal" placeholder="99,99" data-testid={`plan-${key}-price`} value={draft.price} onChange={(e) => set("price", e.target.value)} /></label>
                <label style={fieldLabel}>Ciclo
                    <select className="mw-select" data-testid={`plan-${key}-cycle`} value={draft.cycle} onChange={(e) => set("cycle", e.target.value)}>
                        {CYCLES.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
                    </select>
                </label>
                <label style={fieldLabel}>Selo de promoção<input style={input} placeholder="Black Friday" maxLength={LIMITS.promo} data-testid={`plan-${key}-promo`} value={draft.promo_label} onChange={(e) => set("promo_label", e.target.value)} /></label>
            </div>
            <label style={fieldLabel}>Frase da vitrine
                <input style={input} maxLength={LIMITS.tagline} data-testid={`plan-${key}-tagline`} value={draft.tagline} onChange={(e) => set("tagline", e.target.value)} />
            </label>
            <label style={fieldLabel}>Itens da vitrine (um por linha, até {LIMITS.features})
                <textarea style={{ ...input, height: 96, padding: 10, fontFamily: "inherit" }} data-testid={`plan-${key}-features`} value={draft.featuresText} onChange={(e) => set("featuresText", e.target.value)} />
            </label>
            <fieldset data-testid={`plan-${key}-access`} style={{ border: "1px solid var(--mw-hairline)", borderRadius: 8, padding: "8px 12px", margin: 0, display: "grid", gap: 6 }}>
                <legend style={{ fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600, padding: "0 4px" }}>O que este plano vê no painel (o gráfico de Walls é de todos; o admin vê tudo)</legend>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "6px 18px" }}>
                    {accessOptions.map((o) => (
                        <label key={o.key} style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13 }}>
                            <input type="checkbox" data-testid={`plan-${key}-access-${o.key}`} checked={draft.access.includes(o.key)} onChange={(e) => set("access", toggleAccess(draft.access, o.key, e.target.checked))} />
                            {o.label}
                        </label>
                    ))}
                </div>
            </fieldset>
            <div data-testid={`plan-${key}-preview`} style={{ fontSize: 12, color: "var(--mw-text-3)" }}>
                Na vitrine aparece: {showcase.length ? showcase.join(" · ") : "nada ainda"}
            </div>
            {localError && <div role="alert" data-testid={`plan-${key}-error`} style={{ color: "var(--mw-neg)", fontSize: 13 }}>{localError}</div>}
            <div style={{ display: "flex", gap: 10 }}>
                <button type="button" className="mw-btn mw-btn-primary" data-testid={`plan-${key}-save`} onClick={save} disabled={!!busy || !dirty}>{busy === "save" ? "Salvando…" : "Salvar plano"}</button>
                <button type="button" className="mw-btn mw-btn-secondary" data-testid={`plan-${key}-remove`} onClick={remove} disabled={!!busy}>Remover plano</button>
            </div>
        </section>
    );
}

function TrialDays({ saved, onSaved, onError }) {
    const [text, setText] = useState(String(saved ?? ""));
    const [busy, setBusy] = useState(false);
    useEffect(() => { setText(String(saved ?? "")); }, [saved]);
    const err = trialDaysError(text);
    const dirty = !err && parseTrialDays(text) !== Number(saved);
    const save = async () => {
        setBusy(true);
        try {
            onSaved(await adminCall("/billing/trial-days", { method: "PUT", body: JSON.stringify({ days: parseTrialDays(text) }) }), "Teste grátis salvo.");
        } catch (e) { onError(String(e.message || e)); } finally { setBusy(false); }
    };
    return (
        <section style={{ ...card, display: "grid", gap: 8 }} data-testid="trial-days">
            <strong style={{ fontSize: 14 }}>Teste grátis</strong>
            <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>Dias de acesso sem pagar para quem clica em "Testar" na página de frente. Vale na hora para novos cadastros; quem já está em teste mantém o prazo que recebeu.</span>
            <div style={{ display: "flex", alignItems: "end", gap: 10, flexWrap: "wrap" }}>
                <label style={{ ...fieldLabel, width: 140 }}>Dias ({TRIAL_LIMITS.min} a {TRIAL_LIMITS.max})
                    <input style={input} inputMode="numeric" data-testid="trial-days-input" value={text} onChange={(e) => setText(e.target.value)} />
                </label>
                <button type="button" className="mw-btn mw-btn-primary" data-testid="trial-days-save" onClick={save} disabled={busy || !dirty}>{busy ? "Salvando…" : "Salvar"}</button>
            </div>
            {text !== "" && err && <div role="alert" data-testid="trial-days-error" style={{ color: "var(--mw-neg)", fontSize: 13 }}>{err}</div>}
        </section>
    );
}

export default function AdminPlans() {
    const [data, setData] = useState(null);
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");

    const load = useCallback(() => adminCall("/billing/plans").then((r) => { setData(r); setError(""); }).catch((e) => setError(String(e.message || e))), []);
    useEffect(() => { load(); }, [load]);

    const [pick, setPick] = useState(null);   // null = segue o que está salvo; "" = sem destaque
    const onSaved = (res, msg) => { setData(res); setPick(null); setError(""); setNotice(msg); };
    const plans = PLAN_ORDER.map((k) => (data?.plans || []).find((p) => p.key === k)).filter(Boolean);
    const savedHighlight = plans.find((p) => p.highlight)?.key || "";
    const highlightKey = pick === null ? savedHighlight : pick;
    const f = data?.founders;

    return (
        <div style={{ minHeight: "100vh", background: "var(--mw-bg)", color: "var(--mw-text-1)", padding: "20px 16px" }}>
            <div style={{ maxWidth: 1180, margin: "0 auto", display: "grid", gap: 14 }}>
                <header style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                    <h1 style={{ margin: 0, fontSize: 20 }}>Pagamentos · Planos</h1>
                    <span style={{ color: "var(--mw-text-2)", fontSize: 13, flex: 1, minWidth: 200 }}>Preço, textos da vitrine, destaque e promoção. O que você salvar aqui vale na hora na página de planos e no pagamento.</span>
                </header>
                {error && <div role="alert" data-testid="plans-error" style={{ ...card, color: "var(--mw-neg)", fontSize: 13 }}>{error}</div>}
                {notice && <div data-testid="plans-notice" style={{ ...card, color: "var(--mw-pos)", fontSize: 13 }}>{notice}</div>}
                {f && <div style={{ ...card, fontSize: 13 }} data-testid="plans-founders">Lista de Fundadores: {f.taken} de {f.limit} vagas preenchidas.</div>}
                {!data && !error && <div style={{ color: "var(--mw-text-2)" }}>Carregando…</div>}
                {data && <TrialDays saved={data.trial_days} onSaved={onSaved} onError={(m) => { setNotice(""); setError(m); }} />}
                {plans.map((p) => <PlanEditor key={p.key} plan={p} accessOptions={data?.access_options || []} highlightKey={highlightKey} onPick={setPick} onSaved={onSaved} onError={(m) => { setNotice(""); setError(m); }} />)}
                <section style={card} data-testid="plans-history">
                    <strong style={{ fontSize: 13 }}>Histórico</strong>
                    {(data?.audit || []).length === 0 && <p style={{ margin: "8px 0 0", fontSize: 13, color: "var(--mw-text-3)" }}>Nenhuma alteração ainda.</p>}
                    <ul style={{ margin: "8px 0 0", padding: 0, listStyle: "none", display: "grid", gap: 4 }}>
                        {(data?.audit || []).map((row) => (
                            <li key={row.id} style={{ fontSize: 13, display: "flex", gap: 10 }}>
                                <span style={{ color: "var(--mw-text-3)", whiteSpace: "nowrap" }}>{formatDateTime(row.created_at)}</span>
                                <span>{auditText(row)}</span>
                            </li>
                        ))}
                    </ul>
                </section>
            </div>
        </div>
    );
}
