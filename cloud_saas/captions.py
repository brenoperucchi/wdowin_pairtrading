# -*- coding: utf-8 -*-
"""Legendas com IA (variante B): regras, travas e chamada ao llm-gateway (Strata).

Fonte única usada pela rota do servidor (`/api/v1/admin/marketing/caption-suggest`) e pela ponte local
`scripts/caption_bridge.py`. A IA escreve só duas frases (gancho e fechamento); o código monta a variante B =
gancho + legenda original INTACTA + fechamento e valida tudo (números, termos proibidos, hashtags).
A chave do gateway nunca entra aqui: vem de um arquivo privado indicado pela configuração.
"""

from __future__ import annotations

import json
import http.client
import pathlib
import re
import socket
import threading
import unicodedata
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

MAX_BODY_IN = 2200
MAX_B = 1800
MAX_HOOK = 110
MAX_CLOSING = 140
ATTEMPTS = 2

DEFAULT_TONE = "equilibrado"

# Instrução de estilo por nível. Só o estilo muda: as travas (números, termos proibidos, hashtags) valem para todos.
TONES = {
    "sobrio": (
        "tom sóbrio, de manchete de jornal: o gancho é uma frase seca com o fato principal do dia (quantos sinais e o "
        "que aconteceu); o fechamento é uma linha neutra que manda para o resumo abaixo ou para o painel. Sem emoji, "
        "sem pergunta, sem exclamação, sem adjetivo e sem avaliar o desempenho ('conforme o plano', 'resultado "
        "sólido' e similares estão proibidos). Os exemplos mostram só a forma, não os copie nem repita as palavras: gancho 'Dois sinais no WIN, um com stop.' "
        "fechamento 'O detalhe de cada sinal está no resumo e no painel.'"
    ),
    "equilibrado": (
        "tom equilibrado, de analista que comenta com naturalidade: o gancho abre com um contraste ou uma "
        "observação sobre o dia, apoiada só no que a legenda diz; o fechamento é uma frase leve, de conversa, sobre "
        "o que o card mostra, sem explicar motivo nem intenção de ninguém. Evite frases genéricas sobre risco ou "
        "resultado. No máximo 1 emoji. Os exemplos mostram só a forma, não os copie: gancho 'Um stop no meio do pregão e ainda assim o saldo "
        "ficou do lado positivo.' fechamento 'Vale olhar no gráfico onde cada sinal nasceu.'"
    ),
    "chamativo": (
        "tom chamativo, de abertura que dá vontade de abrir o painel: o gancho precisa ser uma PERGUNTA ou um "
        "contraste forte com número em destaque; o fechamento é um convite direto para ver o gráfico, com "
        "verbo no imperativo ('Veja', 'Abra', 'Confira'). Use 1 emoji. Chamativo NÃO é promessa: nunca sugira "
        "ganho, resultado de conta ou que seguir os sinais dá retorno. Os exemplos mostram só a forma, não os copie; varie o convite a cada vez (veja, abra, confira, compare, siga): gancho 'Três sinais e só "
        "um deles virou stop: onde o gráfico mostrou isso?' fechamento 'Abra o painel e veja sinal por sinal. 👀'"
    ),
}

# Temperatura por tom: sóbrio fica previsível, chamativo explora mais.
TEMPERATURES = {"sobrio": 0.3, "equilibrado": 0.7, "chamativo": 0.95}

SYSTEM_TEMPLATE = (
    "Você escreve frases de efeito para o Instagram da Magic Walls, um estudo quantitativo educacional sobre "
    "mini-índice (WIN) e mini-dólar (WDO) da B3. A partir da legenda recebida, escreva duas frases em português "
    "do Brasil, em {tone}:\n"
    "- gancho: frase de abertura que prende a atenção, de uma linha, com no máximo 110 caracteres;\n"
    "- fechamento: frase curta de encerramento, de uma linha, com no máximo 140 caracteres.\n"
    "Regras obrigatórias:\n"
    "1. Use números, horários e pontos SOMENTE se estiverem escritos na legenda recebida, copiados exatamente, "
    "inclusive o sinal (se a legenda diz -250, escreva -250 e não 250). Na dúvida, não use número.\n"
    "2. Nunca prometa ganho, não use 'garantido', 'lucro certo' nem peça para comprar ou vender. Não recomende nada.\n"
    "3. Não escreva hashtags, avisos legais nem a frase 'conteúdo educacional': isso é adicionado depois.\n"
    "4. No máximo 1 emoji em cada frase. Cada frase em uma única linha.\n"
    "5. Responda somente o JSON pedido."
)


def system_prompt(tone: str, styles: Optional[Dict[str, Dict]] = None) -> str:
    """`styles` (opcional) troca a instrução de estilo do tom: {tom: {"style": ..., "temperature": ...}}."""
    style = ((styles or {}).get(tone) or {}).get("style") or TONES[tone]
    return SYSTEM_TEMPLATE.format(tone=style)


SCHEMA = {
    "type": "object",
    "properties": {
        "gancho": {"type": "string", "maxLength": MAX_HOOK},
        "fechamento": {"type": "string", "maxLength": MAX_CLOSING},
    },
    "required": ["gancho", "fechamento"],
    "additionalProperties": False,
}

# Termos que nunca podem aparecer na variante B (comparados sem acento e em minúsculas).
BANNED = (
    "garantid", "lucro certo", "ganho certo", "sem risco", "risco zero", "dinheiro facil", "enriquec", "milion",
    "recomend", "compre ", "venda agora", "aproveite", "nao perca", "imperdivel", "certeza de", "100%",
    # garantias disfarçadas e conversa de lucro: o card mostra pontos, não resultado de conta
    "protege o capital", "protege seu capital", "preserva o capital", "protecao do capital", "lucr",
    "define o resultado", "garante",
)

HASHTAG_RE = re.compile(r"#[^\W\d_]")  # '#WIN' é hashtag; '#1' (número do sinal) não é

NUM_RE = re.compile(r"(?<![\w])[+\-−]?\d[\d.,]*(?::\d{2})?")


class BridgeError(Exception):
    def __init__(self, status: int, code: str, detail: str):
        super().__init__(detail)
        self.status, self.code, self.detail = status, code, detail


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def facts(text: str) -> set:
    """Números e horários do texto, normalizados (sinal unicode vira '-', pontuação final sai)."""
    out = set()
    for raw in NUM_RE.findall(text or ""):
        token = raw.replace("−", "-").rstrip(".,")
        if re.search(r"\d", token):
            out.add(token.lstrip("+"))
    return out


def validate_variant(original: str, candidate: str) -> List[str]:
    """Devolve a lista de problemas da variante (vazia = aprovada)."""
    problems: List[str] = []
    cand = (candidate or "").strip()
    if not cand:
        return ["variante vazia"]
    if len(cand) > MAX_B:
        problems.append(f"passa de {MAX_B} caracteres")
    if cand == (original or "").strip():
        problems.append("igual à original")
    # Termos proibidos e hashtags valem para o que a IA escreveu; o texto original (que pode trazer a linha legal do
    # painel, com "recomendação") é de confiança e sai da checagem.
    own = cand.replace((original or "").strip(), "") if (original or "").strip() in cand else cand
    if HASHTAG_RE.search(own):
        problems.append("traz hashtag (isso é adicionado depois)")
    flat = _strip_accents(own).lower()
    for term in BANNED:
        if term in flat:
            problems.append(f"termo proibido: {term.strip()}")
    want, got = facts(original), facts(cand)
    missing, invented = sorted(want - got), sorted(got - want)
    if missing:
        problems.append("números da original ausentes: " + ", ".join(missing[:8]))
    if invented:
        problems.append("números que não existem na original: " + ", ".join(invented[:8]))
    return problems


def validate_phrases(original: str, hook: str, closing: str) -> List[str]:
    """Problemas das duas frases escritas pela IA (vazia = aprovadas)."""
    problems: List[str] = []
    allowed = facts(original)
    for name, text, limit in (("gancho", hook, MAX_HOOK), ("fechamento", closing, MAX_CLOSING)):
        t = (text or "").strip()
        if not t:
            problems.append(f"{name} vazio")
            continue
        if len(t) > limit:
            problems.append(f"{name} passa de {limit} caracteres")
        if "\n" in t:
            problems.append(f"{name} com mais de uma linha")
        if HASHTAG_RE.search(t):
            problems.append(f"{name} traz hashtag")
        flat = _strip_accents(t).lower()
        for term in BANNED:
            if term in flat:
                problems.append(f"{name} com termo proibido: {term.strip()}")
        invented = sorted(facts(t) - allowed)
        if invented:
            problems.append(f"{name} com número que não existe na original: " + ", ".join(invented[:6]))
    return problems


def assemble(original: str, hook: str, closing: str) -> str:
    """Variante B = gancho + original intacta + fechamento."""
    return f"{hook.strip()}\n\n{original.strip()}\n\n{closing.strip()}"


@dataclass(frozen=True)
class GatewayConfig:
    url: str            # base do llm-gateway, sem barra final (ex.: https://host.ts.net:8444)
    key_file: Optional[pathlib.Path]
    project: str        # projeto aprovado no gateway (aparece no log de uso do gateway)
    timeout: int = 90
    key: str = field(default="", repr=False)   # chave direta (ex.: variável de ambiente); vence o arquivo
    addr: str = ""      # IP a conectar no lugar de resolver o nome (o TLS continua validando o nome da URL)


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS que conecta num IP fixo e valida o certificado pelo nome da URL (o ks4 não resolve nomes da tailnet)."""

    def __init__(self, *args, addr: str, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = lambda address, *a, **k: socket.create_connection((addr, address[1]), *a, **k)


class _PinnedHandler(urllib.request.HTTPSHandler):
    def __init__(self, addr: str):
        super().__init__()
        self._addr = addr

    def https_open(self, req):
        return self.do_open(lambda host, **kw: _PinnedHTTPS(host, addr=self._addr, **kw), req)


def _urlopen(cfg: "GatewayConfig", req: urllib.request.Request):
    if cfg.addr and req.full_url.startswith("https://"):
        return urllib.request.build_opener(_PinnedHandler(cfg.addr)).open(req, timeout=cfg.timeout)
    return urllib.request.urlopen(req, timeout=cfg.timeout)


def load_key(cfg: GatewayConfig) -> str:
    if cfg.key:
        return cfg.key
    try:
        data = json.loads(pathlib.Path(cfg.key_file or "").read_text(encoding="utf-8"))
        key = data["api_key"]
        if isinstance(key, str) and key:
            return key
    except (OSError, ValueError, KeyError):
        pass
    raise BridgeError(503, "NO_KEY", "chave do gateway ausente neste servidor")


def call_gateway(cfg: GatewayConfig, key: str, original: str, asset: str, feedback: Optional[List[str]], tone: str = DEFAULT_TONE, styles: Optional[Dict[str, Dict]] = None) -> Tuple[Dict[str, str], Dict]:
    user = f"Ativo: {asset}\n\nLegenda original:\n{original}"
    if feedback:
        user += "\n\nA tentativa anterior foi recusada por: " + "; ".join(feedback) + ". Corrija e use apenas números da legenda."
    payload = {
        "project": cfg.project,
        # Sem "model" o gateway cai no perfil fixo no Qwen (pode estar em manutenção: 503). "default" usa o modelo ativo.
        "model": "default",
        "messages": [{"role": "system", "content": system_prompt(tone, styles)}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema", "json_schema": {"name": "variante_legenda", "strict": True, "schema": SCHEMA}},
        "max_tokens": 1200,
        "temperature": ((styles or {}).get(tone) or {}).get("temperature", TEMPERATURES.get(tone, 0.6)),
    }
    req = urllib.request.Request(
        cfg.url.rstrip("/") + "/v1/structured/local",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
        method="POST",
    )
    try:
        with _urlopen(cfg, req) as resp:
            body = json.load(resp)
    except urllib.error.HTTPError as exc:
        status = exc.code
        if status in (401, 403):
            raise BridgeError(502, "GATEWAY_AUTH", f"gateway recusou a chave ({status})") from exc
        if status == 429:
            raise BridgeError(429, "GATEWAY_BUSY", "a IA está ocupada; tente em instantes") from exc
        raise BridgeError(502, "GATEWAY_ERROR", f"gateway respondeu {status}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise BridgeError(502, "GATEWAY_DOWN", "gateway fora do ar ou sem resposta") from exc
    result = body.get("result")
    if not isinstance(result, dict) or not all(isinstance(result.get(k), str) for k in ("gancho", "fechamento")):
        raise BridgeError(502, "GATEWAY_SHAPE", "resposta do gateway sem gancho e fechamento")
    meta = {k: body.get(k) for k in ("model_resolved", "latency_ms", "input_tokens", "output_tokens", "request_id")}
    return {"gancho": result["gancho"].strip(), "fechamento": result["fechamento"].strip()}, meta


_lock = threading.Lock()


def suggest(cfg: GatewayConfig, original: str, asset: str, tone: str = DEFAULT_TONE, styles: Optional[Dict[str, Dict]] = None) -> Dict:
    original = (original or "").strip()
    if tone not in TONES:
        raise BridgeError(422, "TONE", "tom inválido (use sobrio, equilibrado ou chamativo)")
    if not original:
        raise BridgeError(422, "EMPTY", "legenda vazia")
    if len(original) > MAX_BODY_IN:
        raise BridgeError(422, "TOO_LONG", f"legenda original passa de {MAX_BODY_IN} caracteres")
    if not re.fullmatch(r"[A-Z0-9]{1,8}", asset or ""):
        raise BridgeError(422, "ASSET", "ativo inválido")
    if not _lock.acquire(blocking=False):
        raise BridgeError(429, "BUSY", "já há uma sugestão em andamento")
    try:
        key = load_key(cfg)
        feedback: Optional[List[str]] = None
        problems: List[str] = []
        meta: Dict = {}
        for attempt in range(1, ATTEMPTS + 1):
            phrases, meta = call_gateway(cfg, key, original, asset, feedback, tone, styles)
            problems = validate_phrases(original, phrases["gancho"], phrases["fechamento"])
            if not problems:
                candidate = assemble(original, phrases["gancho"], phrases["fechamento"])
                final = validate_variant(original, candidate)  # defesa em profundidade sobre a legenda inteira
                if not final:
                    return {"ok": True, "variant_b": candidate, "hook": phrases["gancho"], "closing": phrases["fechamento"], "attempts": attempt, "tone": tone, "meta": meta}
                problems = final
            feedback = problems
        raise BridgeError(422, "VARIANT_REJECTED", "a IA não gerou uma variante válida: " + "; ".join(problems))
    finally:
        _lock.release()
