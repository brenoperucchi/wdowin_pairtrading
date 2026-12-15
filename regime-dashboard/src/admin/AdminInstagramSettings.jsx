import { useCallback, useEffect, useState } from "react";
import { adminCall } from "./adminApi";

// Marketing > Configuração (somente plano admin). Caminho /admin/marketing/settings. Hoje guarda o Instagram.
// O token e o ID da conta do Instagram ficam salvos no sistema (cifrados no banco) e valem na hora, sem reiniciar nada.
// O token nunca volta para a tela: só aparece se existe, de onde vem e os 4 últimos caracteres. Sem valor salvo aqui,
// vale o que estiver no ambiente do servidor.

const TEXT = {
    title: "Marketing · Configuração (Instagram)",
    subtitle: "O que for salvo aqui vale na hora, sem reiniciar o servidor, e manda sobre o que está no ambiente.",
    token: "Token de acesso",
    tokenHint: "Cole o token longo gerado na Meta (Explorador da Graph API). Ele é guardado cifrado e não aparece mais depois de salvo.",
    userId: "ID da conta do Instagram",
    userIdHint: "Só números. A conta @magicwallsb3 é 17841422373577562.",
    save: "Salvar",
    saving: "Salvando…",
    saved: "Salvo. Já vale para as próximas leituras e publicações.",
    remove: "Remover do sistema",
    removeHint: "Sem valor salvo aqui, volta a valer o do ambiente do servidor.",
    test: "Testar conexão",
    testing: "Testando…",
    testOk: "Conexão ok com a conta",
    notSet: "Não configurado",
    set: "Configurado",
    sourcePanel: "salvo aqui",
    sourceEnv: "do ambiente do servidor",
    last4: "final",
    unreadable: "O valor salvo ficou ilegível com a chave atual do servidor. Salve de novo.",
    loading: "Carregando…",
    placeholderToken: "Cole o token novo (deixe em branco para manter o atual)",
};

const card = { background: "var(--mw-card)", border: "1px solid var(--mw-hairline)", borderRadius: 10, padding: 14, display: "grid", gap: 10 };
const input = { width: "100%", boxSizing: "border-box", height: 36, padding: "0 10px", borderRadius: 6, border: "1px solid var(--mw-hairline-strong)", background: "var(--mw-bg)", color: "var(--mw-text-1)", fontSize: 13, fontFamily: "inherit" };
const small = { fontSize: 12, color: "var(--mw-text-3)" };

function Status({ field }) {
    if (!field?.configured) return <span style={{ ...small, color: "var(--mw-neg)" }}>{TEXT.notSet}</span>;
    const origin = field.source === "painel" ? TEXT.sourcePanel : TEXT.sourceEnv;
    return <span style={{ ...small, color: "var(--mw-pos)" }}>{TEXT.set} · {origin}{field.last4 ? ` · ${TEXT.last4} ${field.last4}` : ""}</span>;
}

export default function AdminInstagramSettings() {
    const [data, setData] = useState(null);
    const [token, setToken] = useState("");
    const [userId, setUserId] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [notice, setNotice] = useState("");
    const [test, setTest] = useState("");

    const adopt = useCallback((r) => { setData(r); setUserId(r.user_id?.value || ""); setToken(""); }, []);
    const load = useCallback(() => adminCall("/marketing/instagram").then((r) => { adopt(r); setError(""); }).catch((e) => setError(String(e.message || e))), [adopt]);
    useEffect(() => { load(); }, [load]);

    const idChanged = data && userId.trim() !== (data.user_id?.value || "");
    const dirty = token.trim() !== "" || idChanged;

    const save = async () => {
        setBusy(true); setError(""); setNotice(""); setTest("");
        try {
            const body = {};
            if (token.trim()) body.token = token.trim();
            if (idChanged && userId.trim()) body.user_id = userId.trim();
            adopt(await adminCall("/marketing/instagram", { method: "PUT", body: JSON.stringify(body) }));
            setNotice(TEXT.saved);
        } catch (e) { setError(String(e.message || e)); } finally { setBusy(false); }
    };
    const clear = async (field) => {
        setBusy(true); setError(""); setNotice(""); setTest("");
        try { adopt(await adminCall(`/marketing/instagram/${field}`, { method: "DELETE" })); } catch (e) { setError(String(e.message || e)); } finally { setBusy(false); }
    };
    const runTest = async () => {
        setBusy(true); setError(""); setNotice(""); setTest(TEXT.testing);
        try {
            const r = await adminCall("/marketing/channels/instagram/check");
            setTest(`${TEXT.testOk} @${r.account?.username || r.account?.id || ""}`.trim());
        } catch (e) { setTest(""); setError(String(e.message || e)); } finally { setBusy(false); }
    };

    return (
        <div style={{ minHeight: "100vh", background: "var(--mw-bg)", color: "var(--mw-text-1)", padding: "20px 16px" }}>
            <div style={{ maxWidth: 1180, margin: "0 auto", display: "grid", gap: 14 }}>
                <header style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                    <h1 style={{ margin: 0, fontSize: 20 }}>{TEXT.title}</h1>
                    <span style={{ color: "var(--mw-text-2)", fontSize: 13, flex: 1, minWidth: 200 }}>{TEXT.subtitle}</span>
                </header>
                {error && <div role="alert" data-testid="ig-error" style={{ ...card, color: "var(--mw-neg)", fontSize: 13 }}>{error}</div>}
                {notice && <div data-testid="ig-notice" style={{ ...card, color: "var(--mw-pos)", fontSize: 13 }}>{notice}</div>}
                {!data && !error && <div style={{ color: "var(--mw-text-2)" }}>{TEXT.loading}</div>}
                {data && (
                    <section style={card} data-testid="ig-form">
                        {data.unreadable?.length > 0 && <div style={{ ...small, color: "var(--mw-neg)" }}>{TEXT.unreadable}</div>}
                        <label style={{ display: "grid", gap: 4 }}>
                            <span style={{ display: "flex", gap: 10, alignItems: "center", fontSize: 13, fontWeight: 600 }}>{TEXT.userId} <Status field={data.user_id} /></span>
                            <input style={input} value={userId} inputMode="numeric" onChange={(e) => setUserId(e.target.value)} data-testid="ig-user-id" autoComplete="off" />
                            <span style={small}>{TEXT.userIdHint}</span>
                        </label>
                        <label style={{ display: "grid", gap: 4 }}>
                            <span style={{ display: "flex", gap: 10, alignItems: "center", fontSize: 13, fontWeight: 600 }}>{TEXT.token} <Status field={data.token} /></span>
                            <input style={input} type="password" value={token} placeholder={TEXT.placeholderToken} onChange={(e) => setToken(e.target.value)} data-testid="ig-token" autoComplete="new-password" spellCheck={false} />
                            <span style={small}>{TEXT.tokenHint}</span>
                        </label>
                        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                            <button type="button" className="mw-btn mw-btn-primary" disabled={busy || !dirty} onClick={save} data-testid="ig-save">{busy ? TEXT.saving : TEXT.save}</button>
                            <button type="button" className="mw-btn mw-btn-secondary" disabled={busy || !(data.token.configured && data.user_id.configured)} onClick={runTest} data-testid="ig-test">{TEXT.test}</button>
                            <button type="button" className="mw-btn mw-btn-secondary" disabled={busy || data.token.source !== "painel"} onClick={() => clear("token")} data-testid="ig-remove-token">{TEXT.remove}</button>
                            {test && <span data-testid="ig-test-result" style={{ fontSize: 13 }}>{test}</span>}
                        </div>
                        <span style={small}>{TEXT.removeHint}</span>
                    </section>
                )}
            </div>
        </div>
    );
}
