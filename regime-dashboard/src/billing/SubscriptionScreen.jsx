import { useEffect, useMemo, useRef, useState } from "react";
import BillingShell, { Notice } from "./BillingShell";
import { cardStyle } from "./billingStyles";
import { TEXT } from "./billingText";
import { cancelRenewal, fetchBillingStatus, fetchPlans, fetchSubscription, startCheckout } from "./billingApi";
import {
    buildCheckoutBody, canSubmitCheckout, cycleSuffix, errorMessage, formatBrl, formatDatePtBr, isChoosable,
    isConfirmed, maskDocument, methodNeedsDocument, PAID_PLAN_KEYS, planCardState, restrictedMessage,
} from "./billingLogic";
import { hrefForRoute } from "../routes";
import { getStoredAuth } from "../utils/saasAuth";
import { parseEnum, useUrlParam } from "../utils/urlState";

const POLL_MS = 3000;
const POLL_MAX = 40; // ~2 min: depois disso a tela avisa que pode fechar, o acesso libera sozinho
const METHODS = ["card", "pix", "boleto"];

function Stat({ label, value, testId }) {
    return (
        <div style={{ display: "flex", flexDirection: "column", gap: 2, minWidth: 110 }}>
            <span style={{ color: "var(--mw-text-3)", fontSize: 12 }}>{label}</span>
            <span data-testid={testId} style={{ fontSize: 16, fontWeight: 500, fontVariantNumeric: "tabular-nums" }}>{value}</span>
        </div>
    );
}

/** Minha assinatura e planos numa tela só: status no topo, planos logo abaixo, pagamento embutido no plano escolhido. */
export function SubscriptionScreen() {
    const t = TEXT.subscription;
    const [planParam, setPlanParam] = useUrlParam("plan");
    const [methodParam, setMethodParam] = useUrlParam("method");
    const [sub, setSub] = useState(null);
    const [plans, setPlans] = useState(null);
    const [loadError, setLoadError] = useState(false);
    const [reloadKey, setReloadKey] = useState(0);
    const [confirming, setConfirming] = useState(false);
    const [busy, setBusy] = useState(false);
    const [message, setMessage] = useState({ tone: "", text: "" });
    const [documentValue, setDocumentValue] = useState("");
    const [submitting, setSubmitting] = useState(false);
    const [error, setError] = useState("");
    const restrictedByLogin = getStoredAuth()?.restricted || "";

    useEffect(() => {
        let cancelled = false;
        (async () => {
            const [s, p] = await Promise.all([fetchSubscription(), fetchPlans()]);
            if (cancelled) return;
            if (!s.ok || !p.ok) {
                setLoadError(true);
                return;
            }
            setSub(s.subscription);
            setPlans(p.plans);
        })();
        return () => {
            cancelled = true;
        };
    }, [reloadKey]);

    const cards = useMemo(() => (plans || []).map((p) => ({ ...p, state: planCardState(p, sub) })), [plans, sub]);
    const method = parseEnum(methodParam, METHODS, "card");
    const chosen = cards.find((p) => p.key === planParam && isChoosable(p.state)) || null;
    const isPaid = Boolean(sub && PAID_PLAN_KEYS.includes(sub.plan));
    const reason = sub?.restricted_reason || restrictedByLogin;

    const doCancel = async () => {
        setBusy(true);
        const r = await cancelRenewal();
        setBusy(false);
        setConfirming(false);
        if (!r.ok) {
            setMessage({ tone: "error", text: errorMessage(r.code, r.detail) });
            return;
        }
        setMessage({ tone: "ok", text: t.cancelDone });
        setReloadKey((k) => k + 1);
    };

    const submit = async (e) => {
        e.preventDefault();
        if (!canSubmitCheckout({ plan: chosen, method, document: documentValue, submitting })) return;
        setSubmitting(true);
        setError("");
        const res = await startCheckout(buildCheckoutBody({ plan: chosen, method, document: documentValue }));
        if (res.ok && typeof res.url === "string" && res.url.startsWith("https://")) {
            window.location.assign(res.url);
            return;
        }
        setError(res.ok ? TEXT.errorFallback : errorMessage(res.code, res.detail));
        setSubmitting(false);
    };

    return (
        <BillingShell testId="billing-subscription" title={t.title} wide>
            {loadError && <Notice tone="error">{TEXT.loadError}</Notice>}
            {!sub && !loadError && <p style={{ color: "var(--mw-text-3)" }}>{TEXT.loading}</p>}

            {sub && (
                <section data-testid="billing-status" style={{ ...cardStyle, display: "flex", flexDirection: "column", gap: 14 }}>
                    <div style={{ display: "flex", gap: 28, flexWrap: "wrap", alignItems: "flex-end", justifyContent: "space-between" }}>
                        <div style={{ display: "flex", gap: 28, flexWrap: "wrap" }}>
                            <Stat label={t.plan} value={isPaid ? String(sub.plan).toUpperCase() : t.none} testId="billing-sub-plan" />
                            <Stat label={t.status} value={sub.active ? t.active : t.inactive} testId="billing-sub-status" />
                            {sub.expires_at && (
                                <Stat
                                    label={t.until}
                                    value={`${formatDatePtBr(sub.expires_at)}${sub.days_left != null && sub.active ? ` (${t.daysLeft(sub.days_left)})` : ""}`}
                                    testId="billing-sub-until"
                                />
                            )}
                        </div>
                        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                            {sub.cancelable && !confirming && (
                                <button type="button" className="mw-btn mw-btn-secondary" onClick={() => setConfirming(true)} data-testid="billing-cancel" style={{ height: 32, padding: "0 12px" }}>
                                    {t.cancel}
                                </button>
                            )}
                            {sub.active && (
                                <a className="mw-btn mw-btn-secondary" href={hrefForRoute("charts")} style={{ height: 32, padding: "0 12px", textDecoration: "none" }}>
                                    {TEXT.backToCharts}
                                </a>
                            )}
                        </div>
                    </div>
                    {!sub.active && reason && <Notice tone="info" testId="billing-restricted">{restrictedMessage(reason)}</Notice>}
                    {sub.cancel_requested_at && (
                        <Notice tone="info" testId="billing-cancel-requested">{t.cancelRequested(formatDatePtBr(sub.cancel_requested_at))}</Notice>
                    )}
                    {confirming && (
                        <div style={{ display: "flex", flexDirection: "column", gap: 10 }} data-testid="billing-cancel-confirm">
                            <p style={{ margin: 0, fontSize: 14 }}>{t.cancelConfirm}</p>
                            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                                <button type="button" className="mw-btn mw-btn-primary" disabled={busy} onClick={doCancel} data-testid="billing-cancel-yes" style={{ height: 34, padding: "0 14px" }}>
                                    {busy ? t.cancelling : t.cancelConfirmYes}
                                </button>
                                <button type="button" className="mw-btn mw-btn-secondary" disabled={busy} onClick={() => setConfirming(false)} style={{ height: 34, padding: "0 14px" }}>
                                    {t.cancelConfirmNo}
                                </button>
                            </div>
                        </div>
                    )}
                </section>
            )}
            {message.text && <Notice tone={message.tone} testId="billing-message">{message.text}</Notice>}

            {plans && sub && (
                <form onSubmit={submit} style={{ display: "flex", flexDirection: "column", gap: 16 }}>
                    <div style={{ display: "flex", alignItems: "baseline", gap: 12, flexWrap: "wrap" }}>
                        <h2 style={{ margin: 0, fontSize: 16, fontWeight: 500 }}>{TEXT.plansTitle}</h2>
                        <span style={{ color: "var(--mw-text-3)", fontSize: 13 }}>{TEXT.plansLead}</span>
                    </div>
                    <div role="radiogroup" aria-label={TEXT.plansTitle} style={{ display: "grid", gap: 12, gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))" }}>
                        {cards.map((p) => {
                            const choosable = isChoosable(p.state);
                            const selected = chosen?.key === p.key;
                            const badge = { current: t.currentBadge, included: t.includedBadge, unavailable: TEXT.planUnavailable }[p.state];
                            return (
                                <button
                                    key={p.key}
                                    type="button"
                                    role="radio"
                                    aria-checked={selected}
                                    disabled={!choosable}
                                    data-testid={`billing-plan-${p.key}`}
                                    data-state={p.state}
                                    onClick={() => setPlanParam(p.key, { replace: true })}
                                    style={{
                                        ...cardStyle,
                                        textAlign: "left",
                                        cursor: choosable ? "pointer" : "default",
                                        opacity: p.state === "included" || p.state === "unavailable" ? 0.6 : 1,
                                        color: "inherit",
                                        borderColor: selected ? "var(--mw-accent)" : p.state === "current" ? "var(--mw-pos)" : "var(--mw-hairline-strong)",
                                        boxShadow: selected ? "0 0 0 1px var(--mw-accent)" : "none",
                                        display: "flex",
                                        flexDirection: "column",
                                        gap: 6,
                                    }}
                                >
                                    <span style={{ display: "flex", justifyContent: "space-between", fontSize: 13, letterSpacing: "0.08em", color: "var(--mw-text-3)" }}>
                                        {p.name}
                                        {badge && <span style={{ color: p.state === "current" ? "var(--mw-pos)" : "var(--mw-text-3)", letterSpacing: 0 }}>{badge}</span>}
                                    </span>
                                    <span style={{ fontSize: 26, fontWeight: 500, fontVariantNumeric: "tabular-nums" }}>
                                        {p.available ? (
                                            <>
                                                {formatBrl(p.price_cents)}
                                                <small style={{ fontSize: 13, color: "var(--mw-text-3)" }}>{cycleSuffix(p.cycle)}</small>
                                            </>
                                        ) : (
                                            TEXT.planUnavailable
                                        )}
                                    </span>
                                    {choosable && (
                                        <span style={{ fontSize: 13, color: selected ? "var(--mw-accent-ink)" : "var(--mw-text-2)" }}>
                                            {selected ? t.chosen : p.state === "upgrade" ? t.upgrade : t.choose}
                                        </span>
                                    )}
                                </button>
                            );
                        })}
                    </div>

                    {chosen && (
                        <fieldset data-testid="billing-checkout" style={{ ...cardStyle, display: "flex", flexDirection: "column", gap: 12, margin: 0 }}>
                            <legend style={{ padding: "0 6px", color: "var(--mw-text-3)", fontSize: 13 }}>{TEXT.methodTitle}</legend>
                            {METHODS.map((m) => (
                                <label key={m} style={{ display: "flex", gap: 10, alignItems: "flex-start", cursor: "pointer" }}>
                                    <input
                                        type="radio"
                                        name="method"
                                        value={m}
                                        checked={method === m}
                                        onChange={() => setMethodParam(m, { replace: true })}
                                        data-testid={`billing-method-${m}`}
                                        style={{ marginTop: 4 }}
                                    />
                                    <span style={{ display: "flex", flexDirection: "column" }}>
                                        <span style={{ fontSize: 15 }}>{TEXT.methods[m].label}</span>
                                        <span style={{ fontSize: 13, color: "var(--mw-text-3)" }}>{TEXT.methods[m].hint}</span>
                                    </span>
                                </label>
                            ))}
                            {methodNeedsDocument(method) && (
                                <label style={{ display: "flex", flexDirection: "column", gap: 4, marginTop: 4 }}>
                                    <span style={{ fontSize: 13, color: "var(--mw-text-2)" }}>{TEXT.documentLabel}</span>
                                    <input
                                        inputMode="numeric"
                                        autoComplete="off"
                                        data-testid="billing-document"
                                        value={documentValue}
                                        onChange={(e) => setDocumentValue(maskDocument(e.target.value))}
                                        placeholder="000.000.000-00"
                                        style={{ height: 38, padding: "0 12px", borderRadius: 8, border: "1px solid var(--mw-hairline-strong)", background: "var(--mw-raised)", color: "var(--mw-text-1)", fontSize: 15 }}
                                    />
                                    <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{TEXT.documentHelp}</span>
                                </label>
                            )}
                            {error && <Notice tone="error" testId="billing-error">{error}</Notice>}
                            <div>
                                <button
                                    type="submit"
                                    className="mw-btn mw-btn-primary"
                                    disabled={!canSubmitCheckout({ plan: chosen, method, document: documentValue, submitting })}
                                    data-testid="billing-submit"
                                    style={{ height: 40, padding: "0 20px", fontSize: 14 }}
                                >
                                    {submitting ? TEXT.submitting : t.summary(chosen.name, `${formatBrl(chosen.price_cents)}${cycleSuffix(chosen.cycle)}`)}
                                </button>
                            </div>
                        </fieldset>
                    )}
                </form>
            )}
        </BillingShell>
    );
}

/** Retorno do checkout: sucesso espera a confirmação do webhook; cancelado e expirado oferecem tentar de novo. */
export function CheckoutResultScreen({ kind }) {
    const [confirmed, setConfirmed] = useState(false);
    const [slow, setSlow] = useState(false);
    const tries = useRef(0);

    useEffect(() => {
        if (kind !== "success") return undefined;
        let stop = false;
        let timer;
        const tick = async () => {
            const s = await fetchBillingStatus();
            if (stop) return;
            if (s.ok && isConfirmed(s)) {
                setConfirmed(true);
                return;
            }
            tries.current += 1;
            if (tries.current >= POLL_MAX) {
                setSlow(true);
                return;
            }
            timer = setTimeout(tick, POLL_MS);
        };
        tick();
        return () => {
            stop = true;
            clearTimeout(timer);
        };
    }, [kind]);

    if (kind === "success") {
        const t = TEXT.success;
        return (
            <BillingShell testId="billing-result-success" title={t.title}>
                <p style={{ margin: 0, color: "var(--mw-text-2)" }}>{t.body}</p>
                {confirmed ? (
                    <Notice tone="ok" testId="billing-confirmed">{t.done}</Notice>
                ) : slow ? (
                    <Notice tone="info" testId="billing-slow">{t.slow}</Notice>
                ) : (
                    <Notice tone="info" testId="billing-waiting">{t.waiting}</Notice>
                )}
                <div style={{ display: "flex", gap: 12 }}>
                    {confirmed && (
                        <a className="mw-btn mw-btn-primary" href={hrefForRoute("charts")} style={{ height: 40, padding: "0 20px", textDecoration: "none" }}>
                            {TEXT.backToCharts}
                        </a>
                    )}
                    <a className="mw-btn mw-btn-secondary" href={hrefForRoute("subscription")} style={{ height: 40, padding: "0 16px", textDecoration: "none" }}>
                        {TEXT.mySubscription}
                    </a>
                </div>
            </BillingShell>
        );
    }

    const t = kind === "expired" ? TEXT.expired : TEXT.cancelled;
    return (
        <BillingShell testId={`billing-result-${kind}`} title={t.title}>
            <p style={{ margin: 0, color: "var(--mw-text-2)" }}>{t.body}</p>
            <div>
                <a className="mw-btn mw-btn-primary" href={hrefForRoute("subscription")} style={{ height: 40, padding: "0 20px", textDecoration: "none" }}>
                    {TEXT.tryAgain}
                </a>
            </div>
        </BillingShell>
    );
}
