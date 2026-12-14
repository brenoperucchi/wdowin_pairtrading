import { useEffect, useState } from "react";
import { API_BASE } from "../apiBase";
import { appBasePath } from "../routes";
import { buildPlanCards, founderState } from "../billing/publicPlansLogic";
import { subscribeHref } from "../billing/subscribeLogic";

// Cartão de planos do portal (página de frente), no lugar onde ficava o cartão de login.
// Preço e contador vêm de /api/v1/public/plans (o mesmo catálogo que a Asaas cobra).

const FONT_MONO = "'IBM Plex Mono', ui-monospace, monospace";

export default function PortalPlansCard({ trialLabel, acceptingTrials, onTrial, onLogin }) {
    const [data, setData] = useState(null);
    const base = appBasePath();

    useEffect(() => {
        let alive = true;
        const load = () =>
            fetch(`${API_BASE}/api/v1/public/plans`)
                .then((r) => (r.ok ? r.json() : null))
                .then((d) => { if (alive && d) setData(d); })
                .catch(() => {});
        load();
        const t = setInterval(load, 60000);
        return () => { alive = false; clearInterval(t); };
    }, []);

    const cards = data ? buildPlanCards(data.plans) : [];
    const founders = data ? founderState(data.founders) : { show: false };

    return (
        <aside id="plans-card" data-testid="portal-plans-card" style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {/* O título fica acima do card, alinhado com o título da coluna do gráfico */}
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8 }}>
                <strong style={{ fontSize: "clamp(24px, 2.6vw, 30px)", lineHeight: 1.2, color: "#eef0f5", fontWeight: 500, letterSpacing: "-0.025em" }}>Planos</strong>
                <span style={{ fontSize: 12, color: "#848da2" }}>cancele quando quiser</span>
            </div>
            <div style={{ background: "#131720", border: "1px solid rgba(238, 240, 245, 0.1)", borderRadius: 12, padding: 24, display: "flex", flexDirection: "column", gap: 16 }}>
                {founders.show && (
                    <div data-testid="portal-founders" style={{ display: "grid", gap: 6 }}>
                        <span style={{ fontSize: 12.5, color: "#a3a9b8" }}>{founders.headline}. {founders.detail} Fundadores mantêm o preço de hoje.</span>
                        <div role="progressbar" aria-valuemin={0} aria-valuemax={founders.limit} aria-valuenow={founders.taken} style={{ height: 6, borderRadius: 999, background: "rgba(238, 240, 245, 0.1)", overflow: "hidden" }}>
                            <div style={{ width: `${founders.percent}%`, height: "100%", background: "#7dd3fc" }} />
                        </div>
                    </div>
                )}

                <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 8 }}>
                    {cards.map((p) => (
                        <li key={p.key}>
                            <a
                                href={p.available ? subscribeHref(p.key, base) : `${base}/plans`}
                                data-testid={`portal-plan-${p.key}`}
                                style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, padding: "10px 12px", borderRadius: 8, textDecoration: "none", color: "#eef0f5", background: "#0a0c12", border: `1px solid ${p.highlight ? "#7dd3fc" : "rgba(238, 240, 245, 0.08)"}` }}
                            >
                                <span style={{ display: "grid" }}>
                                    <span style={{ fontSize: 14, fontWeight: 500 }}>{p.name}{p.promoLabel && <span style={{ marginLeft: 8, fontSize: 10.5, fontWeight: 600, color: "#070a10", background: "#38bdf8", borderRadius: 999, padding: "1px 7px" }}>{p.promoLabel}</span>}</span>
                                    <span style={{ fontSize: 12, color: "#848da2" }}>{p.tagline}</span>
                                </span>
                                <span style={{ fontFamily: FONT_MONO, fontSize: 13, whiteSpace: "nowrap", color: p.available ? "#eef0f5" : "#848da2" }}>
                                    {p.available ? `${p.price}${p.cycle}` : "Em breve"}
                                </span>
                            </a>
                        </li>
                    ))}
                    {data && cards.length === 0 && <li style={{ color: "#848da2", fontSize: 13 }}>Planos em breve.</li>}
                </ul>

                <div style={{ display: "grid", gap: 8 }}>
                    <a href={`${base}/plans`} className="mw-p-btn-primary" data-testid="portal-all-plans" style={{ height: 40, textDecoration: "none", justifyContent: "center", display: "inline-flex", alignItems: "center" }}>
                        Ver todos os planos
                    </a>
                    <button type="button" onClick={onTrial} className="mw-p-btn-secondary" data-testid="portal-trial" style={{ height: 40, justifyContent: "center" }}>
                        {trialLabel}
                    </button>
                    {!acceptingTrials && <span style={{ fontSize: 12, color: "#848da2" }}>Os testes estão lotados no momento.</span>}
                    <button type="button" onClick={onLogin} data-testid="portal-login-link" style={{ background: "none", border: 0, color: "#7dd3fc", cursor: "pointer", fontSize: 13, padding: 4 }}>
                        Já tenho conta · Entrar
                    </button>
                </div>
            </div>
        </aside>
    );
}
