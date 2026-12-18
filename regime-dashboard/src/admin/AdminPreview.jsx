import { useEffect, useMemo, useRef, useState } from "react";
import { COMPASS_BASE } from "../apiBase";
import { authFetch } from "../utils/saasAuth";
import { useUrlParam, writeParams } from "../utils/urlState";
import { buildInstagramCaption, formatSessionDateBr } from "../utils/instagramSignalMetrics";
import { describeOpsRule, exitKeyFromParam, ledgerToSignals, opsExitsFor } from "../utils/opsLedger";
import { finalCaption } from "../utils/marketingCaption";
import { useCaptionNotices } from "../marketing/useCaptionNotices";
import { CARD_DIMENSIONS, DEFAULT_CARD_PREFS, InstagramCardSvg, loadPrefs, svgElementToPngBlob } from "../components/instagramCard";
import MorningWallsVideoModal from "../components/MorningWallsVideoModal";
import { loadCardInputs } from "../marketing/studio/cardInputs";
import { useReversalBoxes } from "../marketing/studio/useReversalBoxes";
import {
    PREVIEW_FORMATS, PREVIEW_TABS, previewAsset, previewFileName, readPreviewDate, readPreviewFormat, readPreviewTab,
} from "./previewLogic";

// Visualização (somente plano admin). Caminho /admin/marketing/preview.
// Mostra o que o sistema produz para o Instagram, sem criar rascunho: o card do dia do índice e do dólar, em cada
// formato, e o vídeo das 08:30. Aba, formato e data ficam na URL. Para criar e enviar um post, use Criar.

const T = {
    title: "Visualização",
    subtitle: "O card do dia e o vídeo pré-pregão, como saem para o Instagram. Aqui só se vê e se baixa; para criar o post, use Criar.",
    date: "Data do pregão",
    format: "Formato",
    download: "Baixar PNG",
    caption: "Legenda",
    copyCaption: "Copiar legenda",
    copied: "Legenda copiada",
    copyError: "Não foi possível copiar a legenda.",
    downloading: "Gerando o PNG…",
    loading: "Carregando o dia…",
    loadError: "Não foi possível carregar os dados deste dia.",
    noBars: "Sem dados de mercado para este dia.",
    engineError: "O motor de operações não respondeu. O card sairia sem operações.",
    noSignals: "Nenhuma operação neste dia.",
    signals: (n) => (n === 1 ? "1 operação" : `${n} operações`),
    exit: "Saída",
    rebuilt: "Reconstruído barra a barra (o dia não foi gravado ao vivo).",
    zones: (n) => (n === 1 ? "1 zona de reversão" : `${n} zonas de reversão`),
    noAudit: "Auditoria do fim do dia indisponível: zonas com a largura padrão.",
};

const label = { display: "block", fontSize: 12, color: "var(--mw-text-3)", marginBottom: 4 };
const control = { height: 36, borderRadius: 8, border: "1px solid var(--mw-hairline-strong)", background: "var(--mw-surface-2, transparent)", color: "var(--mw-text)", padding: "0 10px", fontSize: 13 };
const pill = (on) => ({ height: 32, padding: "0 12px", borderRadius: 999, fontSize: 12, cursor: "pointer", fontWeight: on ? 700 : 500, color: on ? "var(--mw-accent-ink)" : "var(--mw-text-3)", background: on ? "var(--mw-accent-soft)" : "transparent", border: `1px solid ${on ? "var(--mw-accent-border)" : "var(--mw-hairline-strong)"}` });

const getJson = async (url, options) => {
    const res = await authFetch(url, options);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return res.json();
};
const fetchOps = (body) => getJson(`${COMPASS_BASE}/api/compass/operacoes`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

function useEtapa1(date) {
    const [state, setState] = useState({ status: "loading", data: null, requested: date });
    useEffect(() => {
        let cancelled = false;
        const q = date ? `?date_str=${encodeURIComponent(date)}` : "";
        getJson(`${COMPASS_BASE}/api/compass/etapa1${q}`)
            .then((data) => { if (!cancelled) setState({ status: "ok", data, requested: date }); })
            .catch(() => { if (!cancelled) setState({ status: "erro", data: null, requested: date }); });
        return () => { cancelled = true; };
    }, [date]);
    return state.requested === date ? state : { status: "loading", data: null, requested: date };
}

function CardView({ asset, etapa1, format, exitKey }) {
    const prefs = useMemo(() => ({ ...DEFAULT_CARD_PREFS, ...loadPrefs() }), []);
    const [inputs, setInputs] = useState({ key: "", status: "loading" });
    const [busy, setBusy] = useState(false);
    const [msg, setMsg] = useState("");
    const [copied, setCopied] = useState(false);
    const svgRef = useRef(null);
    const wanted = `${asset}|${etapa1.selected_date}|${etapa1.timestamp || etapa1.updated_at || ""}`;

    useEffect(() => {
        let cancelled = false;
        loadCardInputs({ etapa1, asset, fetchOps }).then((r) => { if (!cancelled) setInputs({ ...r, key: wanted }); });
        return () => { cancelled = true; };
        // wanted resume etapa1 + ativo
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [wanted]);

    const ready = inputs.key === wanted;
    const dateInfo = useMemo(() => formatSessionDateBr(ready ? inputs.sessionDate || etapa1.selected_date : etapa1.selected_date), [ready, inputs.sessionDate, etapa1.selected_date]);
    const built = useMemo(() => (ready ? ledgerToSignals(inputs.ledger, exitKey, inputs.bars, asset) : { activeSignals: [], summary: {} }), [ready, inputs, asset, exitKey]);
    const rev = useReversalBoxes({ asset, bars: ready ? inputs.bars : null, walls: ready ? inputs.walls : null, sessionDate: ready ? inputs.sessionDate : "", enabled: prefs.showReversal !== false });
    // Mesma legenda que o estúdio Criar monta (texto do dia + avisos fixos), para ver e copiar daqui.
    const noticesVersion = useCaptionNotices();
    const caption = useMemo(() => {
        if (!ready || built.activeSignals.length === 0) return "";
        const raw = buildInstagramCaption({ symKey: asset, dateInfo, activeSignals: built.activeSignals, summary: built.summary, handle: prefs.handle, ruleText: describeOpsRule(asset, exitKey) });
        return finalCaption(raw, "end_of_day", asset);
    }, [ready, asset, dateInfo, built, prefs.handle, noticesVersion, exitKey]); // eslint-disable-line react-hooks/exhaustive-deps
    const failed = ready && (inputs.status === "sem_barras" || inputs.status === "erro_motor");
    const rebuilt = ready && built.rebuilt;
    const problem = failed ? (inputs.status === "sem_barras" ? T.noBars : T.engineError) : ready && built.activeSignals.length === 0 ? T.noSignals : "";

    const copyCaption = async () => {
        try { await navigator.clipboard.writeText(caption); setMsg(""); setCopied(true); setTimeout(() => setCopied(false), 1800); } catch { setMsg(T.copyError); }
    };
    const download = async () => {
        setBusy(true); setMsg("");
        try {
            const dim = CARD_DIMENSIONS[format] || CARD_DIMENSIONS.FEED;
            const blob = await svgElementToPngBlob(svgRef.current, dim.width, dim.height, { embedFonts: true });
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url; a.download = previewFileName(asset, dateInfo.iso, format); a.click();
            setTimeout(() => URL.revokeObjectURL(url), 2000);
        } catch (e) { setMsg(String(e.message || e)); } finally { setBusy(false); }
    };

    return (
        <div style={{ display: "grid", gap: 12, justifyItems: "center" }} data-testid={`preview-card-${asset}`}>
            {!ready && <div style={{ color: "var(--mw-text-2)" }}>{T.loading}</div>}
            {problem && <div role="alert" data-testid="preview-problem" style={{ color: failed ? "var(--mw-neg)" : "var(--mw-text-2)", fontSize: 13 }}>{problem}</div>}
            <div style={{ width: `min(100%, ${format === "STORIES" ? "calc((100vh - 260px) * 0.5625)" : "calc((100vh - 260px) * 0.8)"}, 760px)`, minWidth: 280, opacity: ready ? 1 : 0.4 }} data-testid="preview-card-box">
                <InstagramCardSvg
                    svgRef={svgRef}
                    variant={format}
                    bars={ready ? inputs.bars : []}
                    walls={ready ? inputs.walls : []}
                    activeSignals={built.activeSignals}
                    summary={built.summary}
                    symKey={asset}
                    dateInfo={dateInfo}
                    brandTitle={prefs.brandTitle}
                    handle={prefs.handle}
                    showFlow={prefs.showFlow}
                    showGauss={prefs.showGauss}
                    showWalls={prefs.showWalls}
                    showMidWalls={prefs.showMidWalls}
                    showDivLines={prefs.showDivLines}
                    rulerMode={prefs.rulerMode}
                    showReversal={prefs.showReversal !== false}
                    reversalBoxes={rev.boxes}
                />
            </div>
            <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                <button type="button" className="mw-btn mw-btn-primary" data-testid="preview-download" onClick={download} disabled={!ready || busy || failed}>{busy ? T.downloading : T.download}</button>
                {ready && !failed && <span style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{T.signals(built.activeSignals.length)} · {T.zones(rev.boxes.length)}</span>}
                {rebuilt && <span role="status" data-testid="preview-rebuilt" style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{T.rebuilt}</span>}
                {ready && !rev.loading && !rev.auditOk && <span role="status" data-testid="preview-audit-warn" style={{ fontSize: 12, color: "var(--mw-text-3)" }}>{T.noAudit}</span>}
                <button type="button" className="mw-btn mw-btn-secondary" data-testid="preview-copy-caption" onClick={copyCaption} disabled={!caption}>{copied ? T.copied : T.copyCaption}</button>
                {msg && <span role="alert" style={{ fontSize: 12, color: "var(--mw-neg)" }}>{msg}</span>}
            </div>
            {caption && (
                <div style={{ width: "100%", maxWidth: 760 }}>
                    <label style={label} htmlFor="preview-caption">{T.caption}</label>
                    <textarea id="preview-caption" data-testid="preview-caption" readOnly value={caption} rows={10} style={{ ...control, height: "auto", width: "100%", padding: 10, lineHeight: 1.45, resize: "vertical", boxSizing: "border-box" }} />
                </div>
            )}
        </div>
    );
}

export default function AdminPreview() {
    const [tabParam] = useUrlParam("tab");
    const [formatParam] = useUrlParam("format");
    const [dateParam] = useUrlParam("date");
    const [saidaParam] = useUrlParam("saida");
    const tab = readPreviewTab(tabParam);
    const format = readPreviewFormat(formatParam);
    const date = readPreviewDate(dateParam);
    const asset = previewAsset(tab);
    const exitKey = exitKeyFromParam(saidaParam, asset);
    const etapa = useEtapa1(asset ? date : "__none__");
    const [seen, setSeen] = useState({ src: null, list: [] });
    const fetched = etapa.data?.available_dates;
    if (Array.isArray(fetched) && fetched.length && seen.src !== fetched) setSeen({ src: fetched, list: fetched });
    const shownDate = etapa.data?.selected_date || date;

    return (
        <div style={{ minHeight: "100vh", background: "var(--mw-bg)", color: "var(--mw-text-1)", padding: "20px 16px" }}>
        <section style={{ maxWidth: 1180, margin: "0 auto", display: "grid", gap: 14 }} data-testid="admin-preview">
            <header>
                <h1 style={{ margin: 0, fontSize: 20 }}>{T.title}</h1>
                <p style={{ margin: "4px 0 0", fontSize: 13, color: "var(--mw-text-2)" }}>{T.subtitle}</p>
            </header>
            <div role="tablist" aria-label={T.title} style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                {PREVIEW_TABS.map((t) => (
                    <button key={t.key} type="button" role="tab" aria-selected={tab === t.key} data-testid={`preview-tab-${t.key}`} style={pill(tab === t.key)} onClick={() => writeParams({ tab: t.key === "win" ? "" : t.key })}>{t.label}</button>
                ))}
            </div>

            {asset ? (
                <>
                    <div style={{ display: "flex", gap: 14, flexWrap: "wrap", alignItems: "end" }}>
                        <div>
                            <label style={label} htmlFor="preview-date">{T.date}</label>
                            <select id="preview-date" style={control} value={shownDate} data-testid="preview-date" onChange={(e) => writeParams({ date: e.target.value }, { replace: true })}>
                                {!seen.list.includes(shownDate) && <option value={shownDate}>{shownDate || "…"}</option>}
                                {seen.list.slice(0, 60).map((d) => <option key={d} value={d}>{d}</option>)}
                            </select>
                        </div>
                        <div>
                            <div style={label}>{T.exit}</div>
                            <div role="group" aria-label={T.exit} style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                                {opsExitsFor(asset).map((e) => (
                                    <button key={e.id} type="button" aria-pressed={exitKey === e.id} data-testid={`preview-exit-${e.id}`} style={pill(exitKey === e.id)} onClick={() => writeParams({ saida: e.url })}>{e.label}</button>
                                ))}
                            </div>
                        </div>
                        <div>
                            <div style={label}>{T.format}</div>
                            <div role="group" aria-label={T.format} style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                                {PREVIEW_FORMATS.map((f) => (
                                    <button key={f.key} type="button" aria-pressed={format === f.key} data-testid={`preview-format-${f.key}`} style={pill(format === f.key)} onClick={() => writeParams({ format: f.key === "FEED" ? "" : f.key })}>{f.label}</button>
                                ))}
                            </div>
                        </div>
                    </div>
                    {etapa.status === "loading" && <div style={{ color: "var(--mw-text-2)" }}>{T.loading}</div>}
                    {etapa.status === "erro" && <div role="alert" style={{ color: "var(--mw-neg)" }} data-testid="preview-load-error">{T.loadError}</div>}
                    {etapa.status === "ok" && <CardView key={asset} asset={asset} etapa1={etapa.data} format={format} exitKey={exitKey} />}
                </>
            ) : (
                <div data-testid="preview-video" style={{ borderRadius: 12, overflow: "hidden", border: "1px solid var(--mw-hairline)" }}>
                    <MorningWallsVideoModal isOpen standalone />
                </div>
            )}
        </section>
        </div>
    );
}
