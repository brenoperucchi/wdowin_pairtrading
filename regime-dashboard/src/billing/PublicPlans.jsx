import { useEffect, useState } from "react";
import { API_BASE } from "../apiBase";
import { appBasePath } from "../routes";
import PortalShell from "../portal/PortalShell";
import { DISCLAIMER, buildPlanCards, founderBenefit, founderState, subscribeHref } from "./publicPlansLogic";

// Página pública de planos (/plans). Abre sem login. Preço e contador vêm de /api/v1/public/plans:
// o preço mostrado é o mesmo que a Asaas cobra, e a Lista de Fundadores conta sozinha.

const card = { background: "var(--mw-card)", border: "1px solid var(--mw-hairline-strong)", borderRadius: 12, padding: 20 };

async function loadPlans() {
    const res = await fetch(`${API_BASE}/api/v1/public/plans`);
    if (!res.ok) throw new Error(String(res.status));
    return res.json();
}

function Founders({ data }) {
    const f = founderState(data);
    if (!f.show) return null;
    return (
        <section data-testid="founders" style={{ ...card, display: "grid", gap: 10 }} aria-label="Lista de Fundadores">
            <div style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap", alignItems: "baseline" }}>
                <strong style={{ fontSize: 16 }}>Lista de Fundadores</strong>
                <span data-testid="founders-headline" style={{ fontSize: 14 }}>{f.headline}</span>
            </div>
            <div role="progressbar" aria-valuemin={0} aria-valuemax={f.limit} aria-valuenow={f.taken} style={{ height: 10, borderRadius: 999, background: "var(--mw-hairline)", overflow: "hidden" }}>
                <div style={{ width: `${f.percent}%`, height: "100%", background: "var(--mw-accent)" }} />
            </div>
            <span data-testid="founders-detail" style={{ fontSize: 13, color: "var(--mw-text-2)" }}>
                {founderBenefit(f.limit)} {f.detail}
            </span>
        </section>
    );
}

function PlanCard({ plan }) {
    return (
        <article data-testid={`plan-${plan.key}`} style={{ ...card, display: "grid", gap: 12, alignContent: "start", borderColor: plan.highlight ? "var(--mw-accent)" : "var(--mw-hairline-strong)" }}>
            <div>
                <h2 style={{ margin: 0, fontSize: 20, display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                    {plan.name}
                    {plan.promoLabel && <span data-testid={`plan-${plan.key}-promo`} style={{ fontSize: 11, fontWeight: 600, color: "var(--mw-accent-on)", background: "var(--mw-accent)", borderRadius: 999, padding: "2px 8px" }}>{plan.promoLabel}</span>}
                </h2>
                <p style={{ margin: "4px 0 0", fontSize: 13, color: "var(--mw-text-2)" }}>{plan.tagline}</p>
            </div>
            <div style={{ fontSize: 28, fontWeight: 600 }} data-testid={`plan-${plan.key}-price`}>
                {plan.available ? (<>{plan.price}<span style={{ fontSize: 14, fontWeight: 400, color: "var(--mw-text-3)" }}>{plan.cycle}</span></>) : <span style={{ fontSize: 18, color: "var(--mw-text-3)" }}>Em breve</span>}
            </div>
            {plan.features.length > 0 && (
                <ul style={{ margin: 0, paddingLeft: 18, display: "grid", gap: 6, fontSize: 14 }}>
                    {plan.features.map((f) => <li key={f}>{f}</li>)}
                </ul>
            )}
            {plan.available ? (
                <a className="mw-btn mw-btn-primary" data-testid={`plan-${plan.key}-cta`} href={subscribeHref(plan.key, appBasePath(), typeof window !== "undefined" ? window.location.search : "")} style={{ textAlign: "center", textDecoration: "none" }}>Assinar {plan.name}</a>
            ) : (
                <span className="mw-btn mw-btn-secondary" aria-disabled="true" style={{ textAlign: "center", opacity: 0.6 }}>Disponível em breve</span>
            )}
        </article>
    );
}

export default function PublicPlans() {
    const [data, setData] = useState(null);
    const [error, setError] = useState(false);

    useEffect(() => {
        let alive = true;
        const refresh = () => loadPlans().then((d) => { if (alive) { setData(d); setError(false); } }).catch(() => { if (alive) setError(true); });
        refresh();
        const t = setInterval(refresh, 30000); // a contagem anda sozinha
        return () => { alive = false; clearInterval(t); };
    }, []);

    const cards = data ? buildPlanCards(data.plans) : [];
    return (
        <PortalShell active="plans">
            <div style={{ display: "grid", gap: 20 }}>
                <header style={{ display: "grid", gap: 6 }}>
                    <h1 style={{ margin: 0, fontSize: 30 }}>Planos Magic Walls</h1>
                    <p style={{ margin: 0, color: "var(--mw-text-2)", fontSize: 15 }}>
                        Indicador de apoio para operar WIN e WDO: níveis de Walls, fluxo e radar de opções.
                        A renovação é automática e você cancela quando quiser.
                    </p>
                </header>

                {error && !data && <div role="alert" style={{ ...card, color: "var(--mw-neg)" }}>Não foi possível carregar os planos agora. Tente de novo em instantes.</div>}
                {!data && !error && <div style={{ color: "var(--mw-text-3)" }}>Carregando planos...</div>}

                {data && <Founders data={data.founders} />}
                {data && (
                    <div style={{ display: "grid", gap: 14, gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))" }} data-testid="plans-grid">
                        {cards.map((p) => <PlanCard key={p.key} plan={p} />)}
                    </div>
                )}

                <footer style={{ display: "grid", gap: 8, fontSize: 12, color: "var(--mw-text-3)" }}>
                    <span>{DISCLAIMER}</span>
                    <span>Já tem conta? <a href={`${appBasePath()}/?login=1`} style={{ color: "var(--mw-accent)" }}>Entrar</a></span>
                </footer>
            </div>
        </PortalShell>
    );
}
