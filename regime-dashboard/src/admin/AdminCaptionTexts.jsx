import { useCallback, useEffect, useState } from "react";
import { adminCall } from "./adminApi";
import { formatDateTime } from "./paymentsLogic";
import { captionBody, configureNotices, finalCaption, placeClosing } from "../utils/marketingCaption";

// Marketing > Textos da legenda (somente plano admin). Caminho /admin/marketing/texts.
// Aqui se edita o que é texto: os avisos que entram no fim de toda legenda e o estilo de cada tom da IA.
// As travas (números, termos proibidos, hashtags e a frase de "sem recomendação de investimento") ficam no servidor.
// O que for salvo vale nas próximas legendas, sem deploy; o botão "Restaurar padrão" volta ao texto original do sistema.

const TEXT = {
    title: "Marketing · Textos da legenda",
    subtitle: "Os avisos do fim da legenda e o estilo de cada tom da IA. O que você salvar vale nas próximas legendas.",
    notices: "Avisos fixos",
    noticesHint: "Entram no fim de toda legenda do estúdio, nesta ordem: aviso sobre o resumo, aviso educacional e aviso de resultado passado.",
    tones: "Estilo dos tons da IA",
    tonesHint: "Instrução que a IA recebe para escrever a primeira e a última linha. O resumo do meio nunca é reescrito, e a conferência de números e termos proibidos continua valendo.",
    style: "Instrução de estilo",
    temp: "Criatividade (0 a 1,2)",
    tempHint: "Perto de 0 a IA repete mais o mesmo texto; perto de 1 ela varia mais.",
    save: "Salvar",
    saving: "Salvando…",
    saved: "Salvo. Vale nas próximas legendas.",
    restore: "Restaurar padrão",
    restoreAll: "Restaurar tudo ao padrão",
    isDefault: "padrão",
    edited: "editado",
    loading: "Carregando…",
    test: "Testar com os textos salvos",
    testHint: "Cole a legenda original do dia, escolha o tom e veja a legenda completa como ela sai na publicação: gancho, resumo, fechamento, avisos e hashtags. Salve antes para testar o que mudou.",
    testFull: "Legenda completa",
    testParts: "Escrito pela IA",
    testBody: "Legenda original",
    testGo: "Gerar",
    testing: "Gerando…",
    hook: "Gancho",
    closing: "Fechamento",
    lastSave: "Última alteração",
    mustKeep: "Este aviso precisa conter a frase: ",
};

const SAMPLE = [
    "Magic Walls — Resumo do pregão · Mini-Índice (WIN) (Seg, 14/12/2026)",
    "",
    "• C1 · 11:15 · XW Compra (164.185) → maior movimento a favor (hipotético) +585 pts",
    "• V2 · 11:50 · W Venda (164.455) → Stop -330 pts (164.785 às 12:00)",
    "• C3 · 15:00 · X Compra (163.580) → maior movimento a favor (hipotético) +670 pts [maior do dia]",
    "",
    "Maior movimento a favor (hipotético): +670 pts (C3 às 15:00)",
    "Total: 3 sinais (2 andaram ≥150 pts a favor · 1 stop (-330 pts)) · Soma a favor, hipotética (soma dos maiores movimentos, não é resultado de conta): +925 pts",
    "Critério: stop atrás do extremo do pivô (+15 pts, mínimo 100 pts da entrada) · proteção após +150 pts a favor.",
    "",
    "Terminal GEX + Fluxo Smart Money: www.magicwalls.com.br",
    "@magicwallsb3",
    "",
    "Estudo quantitativo de caráter estritamente educacional. Não constitui recomendação de investimento.",
].join("\n");

const card = { background: "var(--mw-card)", border: "1px solid var(--mw-hairline)", borderRadius: 10, padding: 14, display: "grid", gap: 10 };
const area = { width: "100%", boxSizing: "border-box", padding: "8px 10px", borderRadius: 6, border: "1px solid var(--mw-hairline-strong)", background: "var(--mw-bg)", color: "var(--mw-text-1)", fontSize: 13, fontFamily: "inherit", resize: "vertical" };
const small = { fontSize: 12, color: "var(--mw-text-3)" };

function Tag({ edited }) {
    return <span style={{ ...small, border: "1px solid var(--mw-hairline-strong)", borderRadius: 999, padding: "1px 8px" }}>{edited ? TEXT.edited : TEXT.isDefault}</span>;
}

export default function AdminCaptionTexts() {
    const [data, setData] = useState(null);
    const [notices, setNotices] = useState({});
    const [tones, setTones] = useState({});
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    const [busy, setBusy] = useState(false);
    const [testTone, setTestTone] = useState("equilibrado");
    const [testBody, setTestBody] = useState(SAMPLE);
    const [testOut, setTestOut] = useState(null);
    const [testBusy, setTestBusy] = useState(false);

    const adopt = useCallback((r) => { setData(r); setNotices(r.notices); setTones(r.tones); }, []);
    const load = useCallback(() => adminCall("/marketing/caption-texts").then((r) => { adopt(r); setError(""); }).catch((e) => setError(String(e.message || e))), [adopt]);
    useEffect(() => { load(); }, [load]);

    const save = async () => {
        setBusy(true); setNotice(""); setError("");
        try {
            adopt(await adminCall("/marketing/caption-texts", { method: "PUT", body: JSON.stringify({ notices, tones }) }));
            setNotice(TEXT.saved);
        } catch (e) { setError(String(e.message || e)); } finally { setBusy(false); }
    };
    const restoreAll = async () => {
        setBusy(true); setNotice(""); setError("");
        try { adopt(await adminCall("/marketing/caption-texts", { method: "DELETE" })); setNotice(TEXT.saved); } catch (e) { setError(String(e.message || e)); } finally { setBusy(false); }
    };
    const runTest = async () => {
        setTestBusy(true); setTestOut(null); setError("");
        try {
            // mesmo caminho do Estúdio: o corpo vai sem os avisos fixos e a legenda final é montada aqui, com os avisos salvos
            const res = await adminCall("/marketing/caption", { method: "POST", body: JSON.stringify({ body: captionBody(testBody), asset: "WIN", tone: testTone }) });
            configureNotices(data.notices);
            setTestOut({ ...res, full: finalCaption(placeClosing(res.variant_b, res.closing), "end_of_day", "WIN") });
        } catch (e) { setError(String(e.message || e)); } finally { setTestBusy(false); }
    };

    const dirty = data && (JSON.stringify(notices) !== JSON.stringify(data.notices) || JSON.stringify(tones) !== JSON.stringify(data.tones));

    return (
        <div style={{ minHeight: "100vh", background: "var(--mw-bg)", color: "var(--mw-text-1)", padding: "20px 16px" }}>
            <div style={{ maxWidth: 1180, margin: "0 auto", display: "grid", gap: 14 }}>
                <header style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                    <h1 style={{ margin: 0, fontSize: 20 }}>{TEXT.title}</h1>
                    <span style={{ color: "var(--mw-text-2)", fontSize: 13, flex: 1, minWidth: 200 }}>{TEXT.subtitle}</span>
                    <button type="button" className="mw-btn mw-btn-secondary" disabled={busy || !data} onClick={restoreAll} data-testid="texts-restore-all">{TEXT.restoreAll}</button>
                    <button type="button" className="mw-btn mw-btn-primary" disabled={busy || !dirty} onClick={save} data-testid="texts-save">{busy ? TEXT.saving : TEXT.save}</button>
                </header>
                {error && <div role="alert" data-testid="texts-error" style={{ ...card, color: "var(--mw-neg)", fontSize: 13 }}>{error}</div>}
                {notice && <div data-testid="texts-notice" style={{ ...card, color: "var(--mw-pos)", fontSize: 13 }}>{notice}</div>}
                {!data && !error && <div style={{ color: "var(--mw-text-2)" }}>{TEXT.loading}</div>}
                {data && (
                    <>
                        <section style={card} data-testid="texts-notices">
                            <div><strong style={{ fontSize: 14 }}>{TEXT.notices}</strong><div style={small}>{TEXT.noticesHint}</div></div>
                            {Object.keys(data.notice_defaults).map((k) => (
                                <label key={k} style={{ display: "grid", gap: 4 }}>
                                    <span style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 13, fontWeight: 600 }}>
                                        {data.notice_labels[k]} <Tag edited={notices[k] !== data.notice_defaults[k]} />
                                        <button type="button" className="mw-btn mw-btn-secondary" style={{ marginLeft: "auto" }} disabled={notices[k] === data.notice_defaults[k]} onClick={() => setNotices((n) => ({ ...n, [k]: data.notice_defaults[k] }))}>{TEXT.restore}</button>
                                    </span>
                                    <textarea style={area} rows={k === "result_notice" ? 4 : 2} value={notices[k] || ""} onChange={(e) => setNotices((n) => ({ ...n, [k]: e.target.value }))} data-testid={`texts-notice-${k}`} />
                                    {k === "disclaimer" && <span style={small}>{TEXT.mustKeep}“{data.notice_defaults.disclaimer}”</span>}
                                </label>
                            ))}
                        </section>
                        <section style={card} data-testid="texts-tones">
                            <div><strong style={{ fontSize: 14 }}>{TEXT.tones}</strong><div style={small}>{TEXT.tonesHint}</div></div>
                            {Object.keys(data.tone_defaults).map((t) => {
                                const cur = tones[t] || data.tone_defaults[t];
                                const def = data.tone_defaults[t];
                                const same = cur.style === def.style && Number(cur.temperature) === Number(def.temperature);
                                return (
                                    <div key={t} style={{ display: "grid", gap: 6, borderTop: "1px solid var(--mw-hairline)", paddingTop: 10 }}>
                                        <span style={{ display: "flex", gap: 8, alignItems: "center", fontSize: 13, fontWeight: 600 }}>
                                            {data.tone_labels[t]} <Tag edited={!same} />
                                            <button type="button" className="mw-btn mw-btn-secondary" style={{ marginLeft: "auto" }} disabled={same} onClick={() => setTones((x) => ({ ...x, [t]: { ...def } }))}>{TEXT.restore}</button>
                                        </span>
                                        <label style={{ display: "grid", gap: 4 }}>
                                            <span style={small}>{TEXT.style}</span>
                                            <textarea style={area} rows={6} value={cur.style} onChange={(e) => setTones((x) => ({ ...x, [t]: { ...cur, style: e.target.value } }))} data-testid={`texts-tone-${t}-style`} />
                                        </label>
                                        <label style={{ display: "flex", gap: 8, alignItems: "center" }}>
                                            <span style={small}>{TEXT.temp}</span>
                                            <input type="number" min="0" max="1.2" step="0.05" style={{ ...area, width: 90, resize: "none" }} value={cur.temperature} onChange={(e) => setTones((x) => ({ ...x, [t]: { ...cur, temperature: e.target.value === "" ? "" : Number(e.target.value) } }))} data-testid={`texts-tone-${t}-temp`} />
                                            <span style={small}>{TEXT.tempHint}</span>
                                        </label>
                                    </div>
                                );
                            })}
                        </section>
                        <section style={card} data-testid="texts-test">
                            <div><strong style={{ fontSize: 14 }}>{TEXT.test}</strong><div style={small}>{TEXT.testHint}</div></div>
                            <label style={{ display: "grid", gap: 4 }}>
                                <span style={small}>{TEXT.testBody}</span>
                                <textarea style={area} rows={7} value={testBody} onChange={(e) => setTestBody(e.target.value)} data-testid="texts-test-body" />
                            </label>
                            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                                <select value={testTone} onChange={(e) => setTestTone(e.target.value)} style={{ ...area, width: 180, resize: "none" }} data-testid="texts-test-tone">
                                    {Object.keys(data.tone_labels).map((t) => <option key={t} value={t}>{data.tone_labels[t]}</option>)}
                                </select>
                                <button type="button" className="mw-btn mw-btn-primary" disabled={testBusy || !testBody.trim()} onClick={runTest} data-testid="texts-test-go">{testBusy ? TEXT.testing : TEXT.testGo}</button>
                            </div>
                            {testOut && (
                                <div data-testid="texts-test-out" style={{ display: "grid", gap: 8, fontSize: 13 }}>
                                    <div style={small}>{TEXT.testParts}:</div>
                                    <div><strong>{TEXT.hook}:</strong> {testOut.hook}</div>
                                    <div><strong>{TEXT.closing}:</strong> {testOut.closing}</div>
                                    <label style={{ display: "grid", gap: 4 }}>
                                        <span style={{ fontSize: 13, fontWeight: 600 }}>{TEXT.testFull}</span>
                                        <textarea style={area} rows={22} readOnly value={testOut.full} data-testid="texts-test-full" />
                                    </label>
                                </div>
                            )}
                        </section>
                        {data.updated_at && <div style={small}>{TEXT.lastSave}: {formatDateTime(data.updated_at)} · {data.updated_by}</div>}
                    </>
                )}
            </div>
        </div>
    );
}
