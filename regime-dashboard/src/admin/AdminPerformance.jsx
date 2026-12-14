import { useCallback, useEffect, useState } from "react";
import { adminCall } from "./adminApi";
import { WINDOWS, fmtAge, fmtKb, fmtMs, overallVerdict, toneFor, verdictView } from "./perfLogic";

// Administração > Velocidade (somente plano admin). Caminho /admin/performance.
// Mostra, por pessoa e aparelho, quanto demora cada atualização do gráfico e onde está a demora (rede/API, navegador
// ou dado que já nasce atrasado). Os números vêm do navegador de quem usa o painel em produção (resumo a cada minuto).

const TONE = { ok: "var(--mw-pos)", warn: "var(--mw-flip)", neg: "var(--mw-neg)", muted: "var(--mw-text-3)" };
const card = { background: "var(--mw-card)", border: "1px solid var(--mw-hairline)", borderRadius: 10, padding: 14 };
const th = { textAlign: "left", fontSize: 12, color: "var(--mw-text-3)", fontWeight: 600, padding: "6px 8px", whiteSpace: "nowrap" };
const td = { padding: "7px 8px", fontSize: 13, borderTop: "1px solid var(--mw-hairline)", verticalAlign: "middle", fontVariantNumeric: "tabular-nums" };

function Badge({ tone, children, title }) {
    const color = TONE[tone] || TONE.muted;
    return <span title={title} style={{ color, border: `1px solid ${color}`, borderRadius: 999, padding: "1px 8px", fontSize: 12, whiteSpace: "nowrap" }}>{children}</span>;
}

function Ms({ ms, warn, bad }) {
    return <span style={{ color: TONE[toneFor(ms, warn, bad)] }}>{fmtMs(ms)}</span>;
}

export default function AdminPerformance() {
    const [minutes, setMinutes] = useState(30);
    const [data, setData] = useState(null);
    const [error, setError] = useState("");

    const load = useCallback(
        () => adminCall(`/perf?minutes=${minutes}`).then((r) => { setData(r); setError(""); }).catch((e) => setError(String(e.message || e))),
        [minutes],
    );

    useEffect(() => {
        load();
        const t = setInterval(load, 15000);
        return () => clearInterval(t);
    }, [load]);

    const th_ = data?.thresholds || {};
    const groups = data?.groups || [];
    const overall = verdictView(overallVerdict(groups));

    return (
        <div style={{ minHeight: "100vh", background: "var(--mw-bg)", color: "var(--mw-text-1)", padding: "20px 16px" }}>
        <div data-testid="admin-performance" style={{ maxWidth: 1180, margin: "0 auto", display: "grid", gap: 14 }}>
            <header style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
                <div>
                    <h1 style={{ margin: 0, fontSize: 20 }}>Velocidade do painel</h1>
                    <p style={{ margin: "4px 0 0", fontSize: 13, color: "var(--mw-text-3)" }}>
                        Medido no navegador de quem usa, em produção. Atualiza sozinho a cada 15 s; cada pessoa envia um resumo por minuto
                        enquanto o gráfico está aberto e visível.
                    </p>
                </div>
                <div role="group" aria-label="Janela de tempo" style={{ display: "inline-flex", gap: 4 }}>
                    {WINDOWS.map((w) => (
                        <button key={w.minutes} type="button" className="mw-btn" data-active={minutes === w.minutes ? "true" : "false"} onClick={() => setMinutes(w.minutes)}>
                            {w.label}
                        </button>
                    ))}
                </div>
            </header>

            {error && <div role="alert" style={{ ...card, color: "var(--mw-neg)" }}>{error}</div>}

            <section style={{ ...card, display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                <Badge tone={overall.tone}>{overall.label}</Badge>
                <span style={{ fontSize: 13 }}>{overall.hint}</span>
                <span style={{ fontSize: 12, color: "var(--mw-text-3)", marginLeft: "auto" }}>
                    {data ? `${data.sample_count} ${data.sample_count === 1 ? "amostra" : "amostras"} · limite de atenção: atualização acima de ${fmtMs(th_.update_p95_warn_ms)} (p95)` : "carregando…"}
                </span>
            </section>

            <section style={card}>
                <h2 style={{ margin: "0 0 8px", fontSize: 15 }}>Por pessoa e aparelho</h2>
                <div style={{ overflowX: "auto" }}>
                    <table style={{ width: "100%", borderCollapse: "collapse" }}>
                        <thead>
                            <tr>
                                {["Pessoa", "Aparelho", "Conexão", "Leitura", "Atualização (mediana)", "Atualização (p95)", "Travadas do JS", "Amostras", "Último envio"].map((h) => <th key={h} style={th}>{h}</th>)}
                            </tr>
                        </thead>
                        <tbody>
                            {groups.map((g) => {
                                const v = verdictView(g.verdict);
                                return (
                                    <tr key={`${g.email}|${g.device}`} data-testid="perf-row">
                                        <td style={td}>{g.email || "—"}</td>
                                        <td style={td}>{g.device || "—"}</td>
                                        <td style={td}>{g.conn || "—"}</td>
                                        <td style={td}><Badge tone={v.tone} title={v.hint}>{v.label}</Badge></td>
                                        <td style={td}><Ms ms={g.update.p50} warn={th_.update_p95_warn_ms} bad={th_.update_p95_bad_ms} /></td>
                                        <td style={td}><Ms ms={g.update.p95} warn={th_.update_p95_warn_ms} bad={th_.update_p95_bad_ms} /></td>
                                        <td style={td}>{g.longtasks.n ? <><Ms ms={g.longtasks.max} warn={th_.longtask_slow_ms} /> <span style={{ color: "var(--mw-text-3)" }}>({g.longtasks.n}×)</span></> : "0"}</td>
                                        <td style={td}>{g.samples}</td>
                                        <td style={td}>{fmtAge(g.last_age_sec)}</td>
                                    </tr>
                                );
                            })}
                            {!groups.length && <tr><td style={{ ...td, color: "var(--mw-text-3)" }} colSpan={9}>Ninguém enviou medição nesta janela. Abra o gráfico em produção e espere cerca de 1 minuto.</td></tr>}
                        </tbody>
                    </table>
                </div>
            </section>

            <section style={card}>
                <h2 style={{ margin: "0 0 8px", fontSize: 15 }}>Chamadas à API (todas as pessoas, da mais lenta para a mais rápida)</h2>
                <div style={{ overflowX: "auto" }}>
                    <table style={{ width: "100%", borderCollapse: "collapse" }}>
                        <thead><tr>{["Endpoint", "Chamadas", "Mediana", "p95", "Máx.", "Tamanho", "Erros"].map((h) => <th key={h} style={th}>{h}</th>)}</tr></thead>
                        <tbody>
                            {(data?.endpoints || []).map((e) => (
                                <tr key={e.name} data-testid="perf-endpoint">
                                    <td style={{ ...td, fontFamily: "var(--mw-font-mono, monospace)" }}>{e.name}</td>
                                    <td style={td}>{e.n}</td>
                                    <td style={td}>{fmtMs(e.p50)}</td>
                                    <td style={td}><Ms ms={e.p95} warn={th_.endpoint_p95_slow_ms} /></td>
                                    <td style={td}>{fmtMs(e.max)}</td>
                                    <td style={td}>{fmtKb(e.kb)}</td>
                                    <td style={{ ...td, color: e.err ? "var(--mw-neg)" : undefined }}>{e.err || 0}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
                <p style={{ margin: "10px 0 0", fontSize: 12, color: "var(--mw-text-3)" }}>
                    Atualização = intervalo entre duas atualizações do gráfico com a aba visível. O p95 junta as janelas de 1 min pelo pior caso
                    (conservador). Endpoints com 404 aparecem aqui como erro: são chamadas que o painel faz e a nuvem ainda não tem.
                </p>
            </section>
        </div>
        </div>
    );
}
