import { useCallback, useEffect, useState } from "react";
import { API_BASE } from "../apiBase";
import { appBasePath } from "../routes";
import { clearStoredAuth, getDeviceFingerprint, getStoredAuth, setStoredAuth } from "../utils/saasAuth";
import PortalShell from "../portal/PortalShell";
import { cardStyle } from "./billingStyles";
import { TEXT } from "./billingText";
import {
    buildCheckoutBody, canSubmitCheckout, cycleSuffix, errorMessage, formatBrl, maskDocument, methodNeedsDocument,
} from "./billingLogic";
import { fetchBillingStatus, startCheckout } from "./billingApi";
import { TOTAL_STEPS, STEPS, chosenPlanKey, readUtm, signupBody, signupError, validateSignup, wizardStep } from "./subscribeLogic";

// Wizard de assinatura (/subscribe?plan=pro): 1 conta, 2 pagamento. O plano fica na URL, então cadastro, erro de
// senha, recarregar a página ou entrar numa conta antiga nunca perdem a compra. Abre sem login.

const METHODS = ["card", "pix", "boleto"];
const inputStyle = { height: 40, padding: "0 12px", borderRadius: 8, border: "1px solid var(--mw-hairline-strong)", background: "var(--mw-raised, var(--mw-bg))", color: "var(--mw-text-1)", fontSize: 14, width: "100%", boxSizing: "border-box" };

async function getJson(path) {
    const res = await fetch(`${API_BASE}${path}`);
    return res.ok ? res.json() : null;
}

function Field({ label, error, children }) {
    return (
        <label style={{ display: "grid", gap: 4 }}>
            <span style={{ fontSize: 13, color: "var(--mw-text-2)" }}>{label}</span>
            {children}
            {error && <span role="alert" style={{ fontSize: 12, color: "var(--mw-neg)" }}>{error}</span>}
        </label>
    );
}

function Stepper({ step }) {
    const items = [["account", "Conta"], ["payment", "Pagamento"]];
    return (
        <ol data-testid="wizard-steps" style={{ display: "flex", gap: 8, listStyle: "none", margin: 0, padding: 0, flexWrap: "wrap" }}>
            {items.map(([k, label]) => (
                <li key={k} aria-current={step === k ? "step" : undefined} style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13, color: step === k ? "var(--mw-text-1)" : "var(--mw-text-3)", fontWeight: step === k ? 600 : 400 }}>
                    <span style={{ width: 22, height: 22, borderRadius: 999, display: "grid", placeItems: "center", fontSize: 12, background: step === k ? "var(--mw-accent)" : "var(--mw-hairline)", color: step === k ? "#fff" : "var(--mw-text-2)" }}>{STEPS[k]}</span>
                    {label}
                </li>
            ))}
            <li style={{ marginLeft: "auto", fontSize: 12, color: "var(--mw-text-3)" }}>Passo {STEPS[step]} de {TOTAL_STEPS}</li>
        </ol>
    );
}

function AccountStep({ plan, termsVersion, utm, onDone }) {
    const [mode, setMode] = useState("signup");
    const [form, setForm] = useState({ full_name: "", email: "", phone: "", password: "", accept_terms: false });
    const [errors, setErrors] = useState({});
    const [banner, setBanner] = useState("");
    const [busy, setBusy] = useState(false);
    const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value }));

    const finish = (json) => {
        setStoredAuth({ access_token: json.access_token, session_id: json.session_id, user: json.user, ...(json.restricted ? { restricted: json.restricted } : {}) });
        onDone();
    };

    const submitSignup = async (e) => {
        e.preventDefault();
        const errs = validateSignup(form);
        setErrors(errs);
        if (Object.keys(errs).length) return;
        setBusy(true);
        setBanner("");
        try {
            const res = await fetch(`${API_BASE}/auth/signup`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(signupBody(form, { plan: plan.key, termsVersion, deviceFp: getDeviceFingerprint(), utm })),
            });
            const json = await res.json().catch(() => ({}));
            if (!res.ok || !json.access_token) {
                const err = signupError(json?.code, json?.detail);
                setBanner(err.message);
                if (err.switchToLogin) setMode("login");
                return;
            }
            finish(json);
        } catch {
            setBanner("Erro de conexão com o servidor. Tente novamente.");
        } finally {
            setBusy(false);
        }
    };

    const submitLogin = async (e) => {
        e.preventDefault();
        setBusy(true);
        setBanner("");
        try {
            const res = await fetch(`${API_BASE}/auth/login`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ email: form.email.trim(), password: form.password, device_fp: getDeviceFingerprint() }),
            });
            const json = await res.json().catch(() => ({}));
            if (!res.ok || !json.access_token) {
                setBanner(json?.detail || "Não foi possível entrar. Verifique e-mail e senha.");
                return;
            }
            finish(json);
        } catch {
            setBanner("Erro de conexão com o servidor. Tente novamente.");
        } finally {
            setBusy(false);
        }
    };

    return (
        <section data-testid="wizard-account" style={{ ...cardStyle, display: "grid", gap: 14 }}>
            <div role="tablist" style={{ display: "flex", gap: 6 }}>
                {[["signup", "Criar conta"], ["login", "Já tenho conta"]].map(([k, label]) => (
                    <button key={k} type="button" role="tab" aria-selected={mode === k} data-testid={`wizard-tab-${k}`} className={mode === k ? "mw-btn mw-btn-primary" : "mw-btn mw-btn-secondary"} onClick={() => { setMode(k); setBanner(""); setErrors({}); }}>{label}</button>
                ))}
            </div>
            {banner && <div role="alert" data-testid="wizard-banner" style={{ color: "var(--mw-neg)", fontSize: 13 }}>{banner}</div>}

            {mode === "signup" ? (
                <form onSubmit={submitSignup} noValidate style={{ display: "grid", gap: 12 }}>
                    <Field label="Nome completo" error={errors.full_name}><input style={inputStyle} autoComplete="name" data-testid="wizard-name" value={form.full_name} onChange={set("full_name")} /></Field>
                    <Field label="E-mail" error={errors.email}><input style={inputStyle} type="email" autoComplete="email" data-testid="wizard-email" value={form.email} onChange={set("email")} /></Field>
                    <Field label="WhatsApp com DDD" error={errors.phone}><input style={inputStyle} inputMode="tel" autoComplete="tel" placeholder="(11) 98765-4321" data-testid="wizard-phone" value={form.phone} onChange={set("phone")} /></Field>
                    <Field label="Senha (mínimo 8 caracteres)" error={errors.password}><input style={inputStyle} type="password" autoComplete="new-password" data-testid="wizard-password" value={form.password} onChange={set("password")} /></Field>
                    <label style={{ display: "flex", gap: 8, alignItems: "flex-start", fontSize: 13 }}>
                        <input type="checkbox" data-testid="wizard-terms" checked={form.accept_terms} onChange={set("accept_terms")} style={{ marginTop: 3 }} />
                        <span>Li e aceito os Termos de Uso{termsVersion ? ` (versão ${termsVersion})` : ""}.{errors.accept_terms && <span role="alert" style={{ display: "block", color: "var(--mw-neg)", fontSize: 12 }}>{errors.accept_terms}</span>}</span>
                    </label>
                    <button type="submit" className="mw-btn mw-btn-primary" data-testid="wizard-signup-submit" disabled={busy} style={{ height: 42, fontSize: 14 }}>{busy ? "Criando a conta..." : "Criar conta e continuar"}</button>
                </form>
            ) : (
                <form onSubmit={submitLogin} style={{ display: "grid", gap: 12 }}>
                    <Field label="E-mail"><input style={inputStyle} type="email" autoComplete="email" data-testid="wizard-login-email" value={form.email} onChange={set("email")} /></Field>
                    <Field label="Senha"><input style={inputStyle} type="password" autoComplete="current-password" data-testid="wizard-login-password" value={form.password} onChange={set("password")} /></Field>
                    <button type="submit" className="mw-btn mw-btn-primary" data-testid="wizard-login-submit" disabled={busy || !form.email || !form.password} style={{ height: 42, fontSize: 14 }}>{busy ? "Entrando..." : "Entrar e continuar"}</button>
                </form>
            )}
        </section>
    );
}

function PaymentStep({ plan, onLogout }) {
    const [method, setMethod] = useState("card");
    const [doc, setDoc] = useState("");
    const [error, setError] = useState("");
    const [submitting, setSubmitting] = useState(false);

    const submit = async (e) => {
        e.preventDefault();
        if (!canSubmitCheckout({ plan, method, document: doc, submitting })) return;
        setSubmitting(true);
        setError("");
        const res = await startCheckout(buildCheckoutBody({ plan, method, document: doc }));
        if (res.ok && typeof res.url === "string" && res.url.startsWith("https://")) {
            window.location.assign(res.url);
            return;
        }
        setError(res.ok ? TEXT.errorFallback : errorMessage(res.code, res.detail));
        setSubmitting(false);
    };

    return (
        <form onSubmit={submit} data-testid="wizard-payment" style={{ ...cardStyle, display: "grid", gap: 12 }}>
            <strong style={{ fontSize: 15 }}>{TEXT.methodTitle}</strong>
            {METHODS.map((m) => (
                <label key={m} style={{ display: "flex", gap: 10, alignItems: "flex-start", cursor: "pointer" }}>
                    <input type="radio" name="method" value={m} checked={method === m} onChange={() => setMethod(m)} data-testid={`wizard-method-${m}`} style={{ marginTop: 4 }} />
                    <span style={{ display: "flex", flexDirection: "column" }}>
                        <span style={{ fontSize: 15 }}>{TEXT.methods[m].label}</span>
                        <span style={{ fontSize: 13, color: "var(--mw-text-3)" }}>{TEXT.methods[m].hint}</span>
                    </span>
                </label>
            ))}
            {method && (
                <Field label={methodNeedsDocument(method) ? TEXT.documentLabel : `${TEXT.documentLabel} (opcional)`}>
                    <input style={inputStyle} inputMode="numeric" autoComplete="off" placeholder="000.000.000-00" data-testid="wizard-document" value={doc} onChange={(e) => setDoc(maskDocument(e.target.value))} />
                    <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{methodNeedsDocument(method) ? TEXT.documentHelp : TEXT.documentHelpCard}</span>
                </Field>
            )}
            {error && <div role="alert" data-testid="wizard-pay-error" style={{ color: "var(--mw-neg)", fontSize: 13 }}>{error}</div>}
            <button type="submit" className="mw-btn mw-btn-primary" data-testid="wizard-pay-submit" disabled={!canSubmitCheckout({ plan, method, document: doc, submitting })} style={{ height: 42, fontSize: 14 }}>
                {submitting ? TEXT.submitting : `Pagar ${formatBrl(plan.price_cents)}${cycleSuffix(plan.cycle)}`}
            </button>
            <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>Você vai para a página segura da Asaas para concluir. <button type="button" onClick={onLogout} style={{ background: "none", border: 0, padding: 0, color: "var(--mw-accent)", cursor: "pointer", fontSize: 12 }}>Não é você? Sair</button></span>
        </form>
    );
}

export default function Subscribe() {
    const base = appBasePath();
    const [plans, setPlans] = useState(null);
    const [termsVersion, setTermsVersion] = useState("");
    const [auth, setAuth] = useState(() => getStoredAuth());
    const [checked, setChecked] = useState(() => !getStoredAuth()); // sessão guardada precisa ser confirmada no servidor
    const params = new URLSearchParams(typeof window !== "undefined" ? window.location.search : "");
    const planKey = chosenPlanKey(params.get("plan"), plans);
    const plan = (plans || []).find((p) => p.key === planKey) || null;
    const utm = readUtm(typeof window !== "undefined" ? window.location.search : "");

    useEffect(() => {
        getJson("/api/v1/public/plans").then((d) => setPlans(d?.plans || [])).catch(() => setPlans([]));
        getJson("/api/v1/public/trial-config").then((d) => setTermsVersion(d?.terms_version || "")).catch(() => {});
    }, []);

    // Sessão antiga no navegador: confirma no servidor; se não vale mais, volta ao passo 1 sem erro.
    useEffect(() => {
        if (!auth?.access_token || checked) return;
        fetchBillingStatus().then((r) => {
            if (!r.ok && (r.status === 401 || r.status === 403)) { clearStoredAuth(); setAuth(null); }
            setChecked(true);
        });
    }, [auth, checked]);

    const step = wizardStep({ loggedIn: Boolean(auth?.access_token) });
    const afterAuth = useCallback(() => { setAuth(getStoredAuth()); setChecked(true); }, []);
    const logout = () => { clearStoredAuth(); setAuth(null); };

    // O passo vai para a URL: recarregar a página volta ao mesmo lugar.
    useEffect(() => {
        if (!plan || typeof window === "undefined") return;
        const u = new URL(window.location.href);
        if (u.searchParams.get("step") !== step) { u.searchParams.set("step", step); window.history.replaceState(null, "", u); }
    }, [plan, step]);

    return (
        <PortalShell active="plans" maxWidth={560}>
            <h1 data-testid="wizard" style={{ margin: "0 0 16px", fontSize: 24, fontWeight: 500 }}>Assinar o Magic Walls</h1>
            {!plans && <p style={{ color: "var(--mw-text-3)" }}>{TEXT.loading}</p>}
            {plans && !plan && (
                <div data-testid="wizard-no-plan" style={{ ...cardStyle, display: "grid", gap: 10 }}>
                    <span>Escolha um plano para continuar.</span>
                    <a className="mw-btn mw-btn-primary" href={`${base}/plans`} style={{ textDecoration: "none", textAlign: "center" }}>Ver os planos</a>
                </div>
            )}
            {plan && (
                <div style={{ display: "grid", gap: 14 }}>
                    <Stepper step={step} />
                    <div data-testid="wizard-plan" style={{ ...cardStyle, display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 12, flexWrap: "wrap" }}>
                        <span>Plano <strong>{plan.name}</strong></span>
                        <span style={{ fontWeight: 600 }}>{formatBrl(plan.price_cents)}<span style={{ fontWeight: 400, color: "var(--mw-text-3)" }}>{cycleSuffix(plan.cycle)}</span></span>
                        <a href={`${base}/plans`} style={{ fontSize: 12, color: "var(--mw-accent)" }}>Trocar plano</a>
                    </div>
                    {step === "account" ? (
                        <AccountStep plan={plan} termsVersion={termsVersion} utm={utm} onDone={afterAuth} />
                    ) : !checked ? (
                        <p style={{ color: "var(--mw-text-3)" }}>{TEXT.loading}</p>
                    ) : (
                        <PaymentStep plan={plan} onLogout={logout} />
                    )}
                </div>
            )}
        </PortalShell>
    );
}
