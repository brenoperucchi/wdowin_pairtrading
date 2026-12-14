// Quem vê o quê no painel. Função pura, para testar a regra sem navegador.
// O servidor manda user.access: a lista de recursos que o plano libera (admin: todos; demais: Admin > Planos).
// Recursos do terminal: cockpit, xray, stat_arb. Quem tem ao menos um vê o terminal (só com as abas liberadas);
// quem não tem nenhum fica no modo manual (Walls e, se liberado, Radar Opções). radar e matador são recursos soltos.

export const TERMINAL_FEATURES = ["cockpit", "xray", "stat_arb"];

/** O recurso está liberado? Sem login SaaS ou sem a lista (API antiga) não há bloqueio por recurso. */
export function canUseFeature({ saas, user }, feature) {
    if (!saas || !Array.isArray(user?.access)) return true;
    return user.access.includes(feature);
}

/** @param {{manualOnly:boolean, forceWallsFlow:boolean, saas:boolean, user:object|null, route:string, port:string}} c */
export function terminalMode({ manualOnly, forceWallsFlow, saas, user, route, port }) {
    const hasList = Boolean(saas && Array.isArray(user?.access));
    const hasTerminal = hasList && TERMINAL_FEATURES.some((f) => user.access.includes(f));
    let manual;
    if (route === "manual") manual = true;
    else if (manualOnly && !hasTerminal) manual = true;
    else if (hasList) manual = !hasTerminal;
    else if (saas && ["core", "trial"].includes(String(user?.plan || "").toLowerCase())) manual = true;
    else manual = String(port || "") === "5178";
    const wallsFlow = (forceWallsFlow && !hasTerminal) || (route !== "manual" && String(port || "") === "5176");
    return { manual, wallsFlow, fullUser: hasTerminal };
}
