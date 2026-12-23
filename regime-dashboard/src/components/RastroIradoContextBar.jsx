export function fmtSigned(val, decimals = 2) {
    if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
    const n = Number(val);
    const sign = n > 0 ? "+" : "";
    return `${sign}${n.toFixed(decimals).replace(".", ",")}`;
}

export function classifyRiskAppetite(score) {
    const s = Number(score ?? 0);
    if (s >= 0.5) {
        return {
            label: "PRÓ-RISCO",
            shortBadge: "PRÓ-RISCO",
            badge: "▲ PRÓ-RISCO (Risk-On)",
            color: "#4cc38a",
            hint: "Mercado busca risco · tende a favorecer COMPRA no Índice e VENDA no Dólar",
        };
    }
    if (s >= 0.15) {
        return {
            label: "LEVE PRÓ-RISCO",
            shortBadge: "LEVE PRÓ",
            badge: "↗ LEVE PRÓ-RISCO",
            color: "#86efac",
            hint: "Leve apetite a risco · inclinação positiva para o Índice",
        };
    }
    if (s <= -0.5) {
        return {
            label: "CONTRA O RISCO",
            shortBadge: "CONTRA RISCO",
            badge: "▼ CONTRA O RISCO (Risk-Off)",
            color: "#e5484d",
            hint: "Mercado defensivo · tende a favorecer VENDA no Índice e COMPRA no Dólar",
        };
    }
    if (s <= -0.15) {
        return {
            label: "LEVE CONTRA O RISCO",
            shortBadge: "LEVE CONTRA",
            badge: "↘ LEVE CONTRA O RISCO",
            color: "#fca5a5",
            hint: "Leve aversão a risco · inclinação defensiva (favorável ao Dólar)",
        };
    }
    return {
        label: "NEUTRO / MISTO",
        shortBadge: "NEUTRO",
        badge: "— NEUTRO / MISTO",
        color: "#94a3b8",
        hint: "Mercado equilibrado · sem direção global dominante",
    };
}

export function flowBadge(score) {
    if (score === null || score === undefined || Number.isNaN(Number(score))) {
        return { label: "— NEUTRO", shortLabel: "NEUTRO", color: "#94a3b8" };
    }
    const s = Number(score);
    if (s >= 0.5) return { label: "▲ COMPRA", shortLabel: "▲ COMPRA", color: "#4cc38a" };
    if (s >= 0.2) return { label: "↗ VIÉS COMPRA", shortLabel: "↗ COMPRA", color: "#86efac" };
    if (s <= -0.5) return { label: "▼ VENDA", shortLabel: "▼ VENDA", color: "#e5484d" };
    if (s <= -0.2) return { label: "↘ VIÉS VENDA", shortLabel: "↘ VENDA", color: "#fca5a5" };
    return { label: "— NEUTRO", shortLabel: "NEUTRO", color: "#94a3b8" };
}

function fmtShortBr(iso) {
    if (!iso || typeof iso !== "string" || !iso.includes("-")) return "";
    const parts = iso.slice(0, 10).split("-");
    return parts.length === 3 ? `${parts[2]}/${parts[1]}` : "";
}

export function RastroSentimentPointer({ rastroContext, selectedDate = "" }) {
    const flow = rastroContext?.flow || null;
    if (!flow) {
        return (
            <div
                className="mw-mono"
                title={rastroContext?.error || "Aguardando leitura do Rastro Irado (localhost:8888)"}
                style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: 6,
                    height: 28,
                    padding: "0 10px",
                    borderRadius: 6,
                    background: "var(--mw-card)",
                    border: "1px solid var(--mw-hairline)",
                    fontSize: 11.5,
                    color: "var(--mw-text-3)",
                    whiteSpace: "nowrap",
                }}
            >
                <span>Clima Global</span>
                <span style={{ color: "var(--mw-text-2)" }}>—</span>
            </div>
        );
    }

    const riskDir = flow.direction?.global?.risk;
    const dollarDir = flow.direction?.global?.dollar;
    const riskGroup = flow.risk;
    const rawRisk = riskDir?.score ?? riskGroup?.score ?? 0;
    const riskScore = Number.isFinite(Number(rawRisk)) ? Number(rawRisk) : 0;
    const dollarScore = Number(dollarDir?.score ?? flow.dollar?.score ?? 0);
    const info = classifyRiskAppetite(riskScore);

    const maxTherm = 2.0;
    const clamped = Math.max(-maxTherm, Math.min(maxTherm, riskScore));
    const pinPct = 50 + (clamped / maxTherm) * 50;
    const fillLeftPct = riskScore >= 0 ? 50 : pinPct;
    const fillWidthPct = Math.abs(pinPct - 50);

    const dollarColor = dollarScore >= 0.35 ? "#d4a259" : dollarScore <= -0.35 ? "#38bdf8" : "var(--mw-text-2)";
    const intensityPct = Math.round(Math.min(Math.abs(riskScore) / 1.5, 1) * 100);
    const nUp = riskGroup?.n_up ?? 0;
    const nDown = riskGroup?.n_down ?? 0;
    const nTotal = riskGroup?.n ?? (nUp + nDown);
    const dateBadge = selectedDate ? fmtShortBr(selectedDate) : "";

    const tooltipLines = [
        `Clima Global (${rastroContext.mode === "historical" ? `Histórico ${fmtShortBr(rastroContext.session_date)}` : "Ao vivo"}): ${info.badge}`,
        `Score: ${fmtSigned(riskScore, 2)} (Força ${intensityPct}%)`,
        info.hint,
        `Dólar Global: ${fmtSigned(dollarScore, 2)}`,
        nTotal > 0 ? `Cesta global: ${nUp} em alta / ${nDown} em queda (de ${nTotal})` : null,
        flow.clock_label ? `${flow.clock_label}${flow.as_of_brt ? ` · ${String(flow.as_of_brt).slice(0, 16).replace("T", " ")} BRT` : ""}` : null,
    ].filter(Boolean).join("\n");

    return (
        <div
            className="mw-mono"
            title={tooltipLines}
            aria-label={`Clima Global ${info.shortBadge} ${fmtSigned(riskScore, 2)}`}
            style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 8,
                height: 28,
                padding: "0 10px",
                borderRadius: 6,
                background: "var(--mw-card)",
                border: `1px solid ${info.color}44`,
                fontSize: 11.5,
                whiteSpace: "nowrap",
            }}
        >
            <span style={{ color: "var(--mw-text-3)", fontSize: 11 }}>
                {dateBadge ? `Clima ${dateBadge}` : "Clima"}
            </span>

            {/* Mini termômetro centralizado no zero com ponteiro */}
            <div
                style={{
                    position: "relative",
                    width: 56,
                    height: 6,
                    borderRadius: 999,
                    background: "#090d14",
                    border: "1px solid var(--mw-hairline)",
                    overflow: "visible",
                    flexShrink: 0,
                }}
            >
                <div
                    style={{
                        position: "absolute",
                        left: "50%",
                        top: -1,
                        bottom: -1,
                        width: 1,
                        background: "#475569",
                    }}
                />
                <div
                    style={{
                        position: "absolute",
                        left: `${fillLeftPct}%`,
                        width: `${fillWidthPct}%`,
                        top: 0,
                        bottom: 0,
                        background: riskScore >= 0 ? "rgba(76, 195, 138, 0.72)" : "rgba(229, 72, 77, 0.72)",
                        borderRadius: 999,
                        transition: "all 0.3s ease",
                    }}
                />
                <div
                    style={{
                        position: "absolute",
                        left: `calc(${pinPct}% - 4px)`,
                        top: -2,
                        width: 8,
                        height: 8,
                        borderRadius: "50%",
                        background: "#f8fafc",
                        border: `2px solid ${info.color}`,
                        boxShadow: `0 0 6px ${info.color}`,
                        transition: "left 0.3s ease",
                    }}
                />
            </div>

            <span style={{ color: info.color, fontWeight: 600 }}>
                {info.shortBadge} ({fmtSigned(riskScore, 2)})
            </span>

            <span style={{ display: "inline-block", width: 1, height: 12, background: "var(--mw-hairline-strong)" }} />

            <span style={{ color: dollarColor, fontWeight: 500, fontSize: 11 }}>
                USD {fmtSigned(dollarScore, 2)}
            </span>
        </div>
    );
}
