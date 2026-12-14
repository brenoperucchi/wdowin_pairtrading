// Wizard de assinatura (/subscribe): passo 1 conta, passo 2 pagamento. Lógica sem React, para testar.
import { onlyDigits } from "./billingLogic.js";

export const STEPS = { account: 1, payment: 2 };
export const TOTAL_STEPS = 2;

/** Passo atual: quem tem sessão vai direto ao pagamento; os demais começam pela conta. */
export function wizardStep({ loggedIn }) {
    return loggedIn ? "payment" : "account";
}

/** Plano escolhido na URL, só se existir e estiver à venda; senão vazio (a tela manda escolher em /plans). */
export function chosenPlanKey(planParam, plans) {
    const key = String(planParam || "").trim().toLowerCase();
    return (plans || []).some((p) => p.key === key && p.available) ? key : "";
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

/** Erros do formulário de cadastro por campo (vazio = válido). O servidor valida de novo. */
export function validateSignup(f) {
    const errors = {};
    if (String(f.full_name || "").trim().length < 3) errors.full_name = "Informe seu nome completo.";
    if (!EMAIL_RE.test(String(f.email || "").trim())) errors.email = "Informe um e-mail válido.";
    let digits = onlyDigits(f.phone || "");
    if (digits.startsWith("55") && digits.length > 11) digits = digits.slice(2);
    if (digits.length < 10 || digits.length > 11) errors.phone = "Informe o WhatsApp com DDD, por exemplo (11) 98765-4321.";
    if (String(f.password || "").length < 8) errors.password = "A senha precisa de pelo menos 8 caracteres.";
    if (!f.accept_terms) errors.accept_terms = "Aceite os Termos de Uso para continuar.";
    return errors;
}

export function signupBody(f, { plan, termsVersion, deviceFp, utm = {} }) {
    return {
        full_name: String(f.full_name).trim(),
        email: String(f.email).trim(),
        phone: String(f.phone).trim(),
        password: f.password,
        accept_terms: Boolean(f.accept_terms),
        terms_version: termsVersion || "",
        device_fp: deviceFp || "browser-default",
        plan: plan || "",
        utm_source: utm.utm_source || "",
        utm_medium: utm.utm_medium || "",
        utm_campaign: utm.utm_campaign || "",
        ref: utm.ref || "",
    };
}

/** Mensagem do cadastro. ACCOUNT_EXISTS pede para usar "Já tenho conta" (a tela troca a aba). */
export function signupError(code, detail) {
    if (code === "ACCOUNT_EXISTS") return { message: "Já existe uma conta com este e-mail. Entre com a sua senha.", switchToLogin: true };
    if (code === "PHONE_IN_USE") return { message: "Este WhatsApp já está vinculado a outra conta. Use outro número ou entre com o e-mail dessa conta.", switchToLogin: false };
    if (code === "RATE_LIMITED") return { message: "Muitas tentativas. Tente de novo em alguns minutos.", switchToLogin: false };
    return { message: detail || "Não foi possível criar a conta agora. Tente de novo.", switchToLogin: false };
}

/** Parâmetros de campanha que a página de planos recebeu e o cadastro repassa. */
export function readUtm(search) {
    const q = new URLSearchParams(search || "");
    const pick = (k) => (q.get(k) || "").slice(0, 120);
    return { utm_source: pick("utm_source"), utm_medium: pick("utm_medium"), utm_campaign: pick("utm_campaign"), ref: pick("ref") };
}

/** O que fica na URL ao trocar de página: o plano e a campanha sobrevivem a recarregar e a login. */
export function subscribeHref(plan, base = "", extra = {}) {
    const q = new URLSearchParams({ plan });
    for (const [k, v] of Object.entries(extra)) if (v) q.set(k, v);
    return `${base}/subscribe?${q.toString()}`;
}
