// Admin > Velocidade: rótulos e cores. O servidor já calcula o veredito; aqui só se traduz para a tela.

export const WINDOWS = [
    { minutes: 30, label: "30 min" },
    { minutes: 120, label: "2 h" },
    { minutes: 1440, label: "24 h" },
];

export const VERDICT = {
    ok: { label: "Rápido", tone: "ok", hint: "Atualizações dentro do esperado." },
    rede_api: { label: "Rede / API lenta", tone: "neg", hint: "As respostas da API demoram para chegar: rede de quem usa ou nuvem." },
    front: { label: "Tela travando", tone: "neg", hint: "A resposta chega rápido, mas o JavaScript do navegador trava a tela (aparelho fraco ou aba pesada)." },
    cadencia: { label: "Dado chega velho", tone: "warn", hint: "Rede e navegador estão bem, mas a atualização demora: o dado nasce atrasado (publicador/feed)." },
    sem_dados: { label: "Sem dados", tone: "muted", hint: "Poucas amostras: a aba ficou oculta ou acabou de abrir." },
};

export function verdictView(key) {
    return VERDICT[key] || VERDICT.sem_dados;
}

/** ms -> "2,7 s" / "340 ms"; zero ou vazio -> "—". */
export function fmtMs(ms) {
    const n = Number(ms);
    if (!Number.isFinite(n) || n <= 0) return "—";
    return n >= 1000 ? `${(n / 1000).toFixed(1).replace(".", ",")} s` : `${Math.round(n)} ms`;
}

export function fmtKb(kb) {
    const n = Number(kb);
    if (!Number.isFinite(n) || n <= 0) return "—";
    return n >= 1024 ? `${(n / 1024).toFixed(1).replace(".", ",")} MB` : `${Math.round(n)} KB`;
}

/** Cor da célula de tempo conforme os limiares que o servidor manda (warn/bad em ms). */
export function toneFor(ms, warn, bad = Infinity) {
    const n = Number(ms);
    if (!Number.isFinite(n) || n <= 0) return "muted";
    if (n > bad) return "neg";
    if (n > warn) return "warn";
    return "ok";
}

/** "há 12 s" / "há 3 min" / "há 2 h". */
export function fmtAge(sec) {
    const n = Number(sec);
    if (!Number.isFinite(n) || n < 0) return "—";
    if (n < 90) return `há ${Math.round(n)} s`;
    if (n < 5400) return `há ${Math.round(n / 60)} min`;
    return `há ${Math.round(n / 3600)} h`;
}

/** Pior veredito do conjunto, para o resumo no topo da tela. */
export function overallVerdict(groups) {
    const order = ["rede_api", "front", "cadencia", "ok", "sem_dados"];
    const seen = new Set((groups || []).map((g) => g.verdict));
    return order.find((k) => seen.has(k)) || "sem_dados";
}
