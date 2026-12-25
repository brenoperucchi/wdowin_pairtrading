"""Registro dos motores de GEX. Cada motor leva junto as próprias entradas (juros, volatilidade, dias úteis) e o cálculo.

- O motor principal (MW_GEX_ENGINE) alimenta tudo o que já existia: painel, robôs, Profit, TradingView e Firebase.
- Todos os motores rodam todo dia e gravam os próprios arquivos (magicwalls_gex_<ativo>_daily_<motor>.csv).

Motor novo (v3, v4...): criar gex_v3_win.py e gex_v3_wdo.py e acrescentar uma linha em ENGINES. Um motor publicado não
muda mais: correção de cálculo vira outro motor, senão a comparação entre eles perde o sentido.
"""
import os
from collections import namedtuple

from . import gex_v1_wdo, gex_v1_win, gex_v2_wdo, gex_v2_win

GexEngine = namedtuple("GexEngine", "id win wdo")

ENGINES = {
    "v1": GexEngine("v1", gex_v1_win, gex_v1_wdo),
    "v2": GexEngine("v2", gex_v2_win, gex_v2_wdo),
}
DEFAULT_ENGINE = "v1"


def primary_engine_id():
    """Motor principal deste ambiente. Nome desconhecido é erro: seguir com outro motor trocaria as Walls sem aviso."""
    chosen = os.environ.get("MW_GEX_ENGINE", "").strip().lower() or DEFAULT_ENGINE
    if chosen not in ENGINES:
        raise ValueError(f"MW_GEX_ENGINE={chosen!r} não existe. Motores: {', '.join(ENGINES)}")
    return chosen


def run_all(compute):
    """Roda `compute(motor)` em todos os motores. Devolve (id do principal, {id: resultado}).

    Erro no principal interrompe, como sempre foi. Erro em outro motor só avisa: a comparação não pode derrubar as Walls.
    """
    primary = primary_engine_id()
    results = {primary: compute(ENGINES[primary])}
    for engine_id, engine in ENGINES.items():
        if engine_id == primary:
            continue
        try:
            print(f"\n[GEX {engine_id}] Calculando para comparação (não alimenta o painel)...")
            results[engine_id] = compute(engine)
        except Exception as exc:
            print(f"      ATENCAO: motor {engine_id} falhou ({type(exc).__name__}: {exc}). O {primary} segue normal.")
    return primary, results
