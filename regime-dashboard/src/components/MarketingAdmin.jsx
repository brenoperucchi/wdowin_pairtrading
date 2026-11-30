import { useCallback, useEffect, useState } from "react";
import { parseEnum, parseIsoDate, useUrlParam } from "../utils/urlState";
import { call, countOpenPosts, STATUS_LABEL } from "../marketing/marketingApi";
import { OPEN_POSTS_EVENT } from "../marketing/useOpenPostCount";
import CardStudio from "../marketing/studio/CardStudio";

// Tela Criar do Marketing (somente plano admin). Caminho /admin/marketing/create; a aba vem da URL (?tab=win|wdo).
// A lista de publicações (histórico, métricas, apagar) fica em /admin/marketing. O botão "Abrir no estúdio" de lá chega aqui
// com ?date=AAAA-MM-DD&post=<id> e o estúdio abre nesse dia e nesse post.
// Uma aba por ativo (WIN, WDO); em cada uma o post anda por Criar, Aprovar e Enviar dentro do próprio card.
// O servidor impõe as regras (aprovação, simulação, aviso fixo); aqui é só a interface.

const TAB_FROM_URL = { win: "WIN", wdo: "WDO" };
const TAB_TO_URL = { WIN: "win", WDO: "wdo" };

const TEXT = {
    title: "Criar publicação",
    subtitle: "Criar, aprovar e enviar. Nada sai sem aprovação e confirmação.",
    loading: "Carregando…",
    loadError: "Não foi possível carregar. Tente de novo.",
    modeDryRun: "Simulação",
    modeDryRunHint: "Nada é publicado de verdade",
    modeLive: "Real",
    modeLiveHint: "Publica no Instagram",
    switchOn: "Publicações ligadas",
    switchOff: "Publicações desligadas",
    turnOff: "Desligar tudo",
    turnOn: "Ligar",
    channelOk: "Instagram conectado",
    channelMissing: "Instagram não configurado no servidor",
    soon: "em breve",
    videoSoon: "O estúdio de vídeo chega depois.",
    saved: "Salvo.",
    studioSaved: "Rascunho criado com o card. Agora confira a legenda e aprove.",
    approvalReset: (assets) => `A aprovação do ${assets.join(" e ")} foi desfeita porque o card mudou: aprove de novo.`,
    studioBusy: "Já existe um post deste caso que não pode mais ser alterado",
    actionError: "A ação não foi concluída",
};

const card = { background: "var(--mw-card)", border: "1px solid var(--mw-hairline)", borderRadius: 8, padding: 16 };
function Pill({ children, tone, testId, title }) {
    const colors = {
        ok: ["var(--mw-pos)", "var(--mw-pos-bg)"],
        warn: ["var(--mw-flip)", "transparent"],
        neg: ["var(--mw-neg)", "var(--mw-neg-bg)"],
    }[tone] || ["var(--mw-text-2)", "var(--mw-raised)"];
    return (
        <span
            data-testid={testId}
            title={title}
            style={{ display: "inline-flex", alignItems: "center", gap: 6, padding: "3px 10px", borderRadius: 999, fontSize: 12, color: colors[0], background: colors[1], border: "1px solid var(--mw-hairline-strong)" }}
        >
            <span style={{ width: 7, height: 7, borderRadius: "50%", background: "currentColor" }} />
            {children}
        </span>
    );
}

function MainTab({ id, selected, onClick, children, disabled, open }) {
    return (
        <button
            type="button"
            role="tab"
            aria-selected={selected}
            aria-disabled={disabled || undefined}
            data-testid={`main-tab-${id}`}
            onClick={disabled ? undefined : onClick}
            title={disabled ? TEXT.videoSoon : undefined}
            style={{
                background: "transparent",
                border: "none",
                borderBottom: selected ? "2px solid var(--mw-accent)" : "2px solid transparent",
                padding: "11px 14px",
                fontSize: 14,
                fontWeight: selected ? 700 : 500,
                color: selected ? "var(--mw-text-1)" : "var(--mw-text-2)",
                cursor: disabled ? "default" : "pointer",
                opacity: disabled ? 0.55 : 1,
                display: "flex",
                gap: 8,
                alignItems: "center",
            }}
        >
            {children}
            {open > 0 && (
                <span
                    data-testid={`main-tab-${id}-open`}
                    title="Há uma publicação em aberto neste ativo (não publicada nem cancelada)"
                    aria-label="publicação em aberto"
                    style={{ width: 8, height: 8, borderRadius: "50%", background: "var(--mw-flip)", display: "inline-block" }}
                />
            )}
        </button>
    );
}

export default function MarketingAdmin() {
    const [state, setState] = useState(null);
    const [posts, setPosts] = useState([]);
    const [version, setVersion] = useState(0); // sobe a cada ação: quem mostra detalhe de um post recarrega
    // A aba é a URL: ?tab=win | wdo (sem o parâmetro = win). Colar o endereço reabre a mesma aba.
    const [tabParam, setTabParam] = useUrlParam("tab");
    const [dateParam] = useUrlParam("date");
    const [postParam] = useUrlParam("post");
    const tab = TAB_FROM_URL[parseEnum(tabParam, Object.keys(TAB_FROM_URL), "win")];
    const setTab = (id) => setTabParam(TAB_TO_URL[id] === "win" ? "" : TAB_TO_URL[id]);
    // Vindo da lista de Publicações (?date=...&post=<id>), o estúdio abre nesse dia e nesse post. Só vale na carga da tela.
    const [focus] = useState(() => {
        const date = parseIsoDate(dateParam);
        return date && postParam ? { date, postId: postParam, key: `${postParam}:${Date.now()}` } : null;
    });
    const [message, setMessage] = useState("");
    const [busy, setBusy] = useState(false);
    const [loadError, setLoadError] = useState("");
    const refreshList = useCallback(async () => {
        const [st, list] = await Promise.all([call("/status"), call("/posts")]);
        setState(st);
        setPosts(list.posts || []);
        window.dispatchEvent(new CustomEvent(OPEN_POSTS_EVENT, { detail: countOpenPosts(list.posts || []) }));
    }, []);

    useEffect(() => {
        refreshList().then(() => setLoadError("")).catch(() => setLoadError(TEXT.loadError));
        const t = setInterval(() => refreshList().catch(() => {}), 15000);
        return () => clearInterval(t);
    }, [refreshList]);

    const run = useCallback(
        async (fn, okMessage) => {
            setBusy(true);
            setMessage("");
            try {
                const result = await fn();
                if (okMessage) setMessage(typeof okMessage === "function" ? okMessage(result) : okMessage);
                await refreshList();
                setVersion((v) => v + 1);
                return result;
            } catch (err) {
                setMessage(`${TEXT.actionError}: ${err.message}`);
                return null;
            } finally {
                setBusy(false);
            }
        },
        [refreshList]
    );

    // Recebe do estúdio os arquivos já gerados: cria o rascunho (ou atualiza o do mesmo caso) e anexa a mídia.
    const saveToQueue = (items) => {
        const reset = []; // ativos cuja aprovação o servidor desfaz ao trocar o conteúdo
        return run(async () => {
            let lastId = "";
            for (const it of items) {
                const all = await call("/posts");
                const existing = (all.posts || []).find(
                    (p) => p.kind === it.kind && p.asset === it.asset && p.ref_date === it.refDate && !["rejected", "failed"].includes(p.status)
                );
                let id;
                if (existing) {
                    if (!["draft", "approved"].includes(existing.status)) {
                        throw new Error(`${it.asset}: ${TEXT.studioBusy} (${STATUS_LABEL[existing.status] || existing.status}).`);
                    }
                    id = existing.id;
                    if (existing.status === "approved") reset.push(it.asset);
                    await call(`/posts/${id}`, {
                        method: "PATCH",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ caption: it.caption }),
                    });
                } else {
                    const r = await call("/posts", {
                        method: "POST",
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({ channel: "instagram", kind: it.kind, asset: it.asset, ref_date: it.refDate, caption: it.caption }),
                    });
                    id = r.post.id;
                }
                await call(`/posts/${id}/media`, { method: "POST", headers: { "Content-Type": it.mime }, body: it.blob });
                lastId = id;
            }
            return lastId;
        }, () => (reset.length ? `${TEXT.studioSaved} ${TEXT.approvalReset(reset)}` : TEXT.studioSaved));
    };

    const channelConfigured = state?.channels?.instagram?.configured;
    const openByAsset = countOpenPosts(posts);

    return (
        <div style={{ minHeight: "100vh", background: "var(--mw-bg)", color: "var(--mw-text-1)", padding: "20px 16px" }}>
            <div style={{ maxWidth: 1180, margin: "0 auto", display: "grid", gap: 14 }}>
                <header style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                    <h1 style={{ fontSize: 22, margin: 0 }}>{TEXT.title}</h1>
                    <span style={{ color: "var(--mw-text-2)", fontSize: 13, flex: 1, minWidth: 200 }}>{TEXT.subtitle}</span>
                </header>

                {loadError && <div style={{ ...card, color: "var(--mw-neg)" }}>{loadError}</div>}

                <section style={{ ...card, padding: "10px 14px", display: "flex", gap: 10, flexWrap: "wrap", alignItems: "center" }} data-testid="marketing-status">
                    {!state ? (
                        <span>{TEXT.loading}</span>
                    ) : (
                        <>
                            <Pill tone={state.live ? "neg" : "ok"} testId="mode-label" title={state.live ? TEXT.modeLiveHint : TEXT.modeDryRunHint}>
                                {state.live ? TEXT.modeLive : TEXT.modeDryRun}
                            </Pill>
                            <Pill tone={channelConfigured ? "ok" : "warn"} testId="channel-state">
                                {channelConfigured ? TEXT.channelOk : TEXT.channelMissing}
                            </Pill>
                            <Pill tone={state.enabled ? "ok" : "warn"}>{state.enabled ? TEXT.switchOn : TEXT.switchOff}</Pill>
                            <span style={{ flex: 1 }} />
                            <button
                                type="button"
                                className="mw-btn mw-btn-secondary"
                                data-testid="switch-btn"
                                disabled={busy}
                                onClick={() =>
                                    run(
                                        () =>
                                            call("/switch", {
                                                method: "PUT",
                                                headers: { "Content-Type": "application/json" },
                                                body: JSON.stringify({ enabled: !state.enabled }),
                                            }),
                                        TEXT.saved
                                    )
                                }
                            >
                                {state.enabled ? TEXT.turnOff : TEXT.turnOn}
                            </button>
                        </>
                    )}
                </section>

                {message && (
                    <div role="status" data-testid="marketing-message" style={{ ...card, padding: 12, fontSize: 14 }}>
                        {message}
                    </div>
                )}

                <div role="tablist" aria-label="Seções" style={{ display: "flex", gap: 2, borderBottom: "1px solid var(--mw-hairline-strong)", alignItems: "flex-end" }}>
                    <MainTab id="WIN" selected={tab === "WIN"} onClick={() => setTab("WIN")} open={openByAsset.WIN}>WIN</MainTab>
                    <MainTab id="WDO" selected={tab === "WDO"} onClick={() => setTab("WDO")} open={openByAsset.WDO}>WDO</MainTab>
                    <MainTab id="VIDEO" selected={false} disabled>
                        Vídeo <span style={{ fontSize: 11, color: "var(--mw-text-3)", border: "1px solid var(--mw-hairline-strong)", borderRadius: 999, padding: "0 7px" }}>{TEXT.soon}</span>
                    </MainTab>
                </div>

                <div>
                    <CardStudio onSave={saveToQueue} busy={busy} posts={posts} active={tab} focus={focus} appState={state} run={run} version={version} />
                </div>
            </div>
        </div>
    );
}
