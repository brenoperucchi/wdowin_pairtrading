"""Regressão: MaxGamma/MinGamma não podem sair muito longe do preço.

Em 26/11/2026 o MaxGamma saiu em 225.353 (+34% do WIN 167.755). A janela local de +-4,5% estava toda
negativa (IV 0,1948), o motor caiu na curva larga e pegou o pico das calls IBOVL240/L220, que não serve
como nível operacional. Agora o pico só vale dentro de +-EXTREME_BAND (15%) do WIN; sem pico ali, o
nível fica indisponível (não entra na lista) em vez de inventado.
"""
import datetime
import sys
import types

import pytest

pytest.importorskip("pandas")
import pandas as pd

# O motor importa MetaTrader5 (só existe no Wine do ks4); o cálculo da curva não usa.
sys.modules.setdefault("MetaTrader5", types.ModuleType("MetaTrader5"))

from gex.engine import walls_calculator as wc  # noqa: E402

WIN, IBOV, IV = 167755.0, 166662.0, 0.1948
EXPIRY = "2026-12-16"


def _options(far_call_strikes=(), far_call_oi=3_000_000):
    rows = []
    for k in range(150000, 180000, 1000):
        # puts pesadas em volta do preço deixam a janela local toda negativa
        rows.append(dict(ticker=f"P{k}", type="PUT", strike=float(k), oi=1_000_000, expiry=EXPIRY))
        rows.append(dict(ticker=f"C{k}", type="CALL", strike=float(k), oi=10_000, expiry=EXPIRY))
    for k in far_call_strikes:
        rows.append(dict(ticker=f"C{k}", type="CALL", strike=float(k), oi=far_call_oi, expiry=EXPIRY))
    return pd.DataFrame(rows)


def _levels(df):
    walls = wc.calculate_gex_profile(df, current_win=WIN, current_ibov=IBOV, iv=IV, expiry_days=14,
                                     ref_date=datetime.date(2026, 11, 26))
    return {w["type"]: w["price"] for w in walls if w["type"] in ("MaxGamma", "MinGamma", "GammaFlip")}


def test_far_call_peak_is_not_used_as_maxgamma():
    lv = _levels(_options(far_call_strikes=(220000, 230000, 240000)))
    if "MaxGamma" in lv:
        assert lv["MaxGamma"] <= WIN * (1 + wc.EXTREME_BAND), f"MaxGamma {lv['MaxGamma']} fora da banda"
    # antes da correção: MaxGamma ~ +34% do WIN
    assert not ("MaxGamma" in lv and lv["MaxGamma"] > WIN * 1.20)


def test_maxgamma_is_omitted_when_there_is_no_peak_inside_the_band():
    lv = _levels(_options(far_call_strikes=(240000,)))
    assert "MaxGamma" not in lv


def test_minmax_stay_inside_the_band_when_present():
    lv = _levels(_options(far_call_strikes=(220000, 230000, 240000)))
    for k in ("MaxGamma", "MinGamma"):
        if k in lv:
            assert abs(lv[k] / WIN - 1) <= wc.EXTREME_BAND + 1e-9


def test_normal_day_is_unchanged():
    # curva local com calls e puts equilibradas: pico e vale dentro da janela, sem usar a curva larga
    rows = []
    for k in range(150000, 185000, 1000):
        rows.append(dict(ticker=f"P{k}", type="PUT", strike=float(k), oi=500_000 if k < WIN else 50_000, expiry=EXPIRY))
        rows.append(dict(ticker=f"C{k}", type="CALL", strike=float(k), oi=500_000 if k > WIN else 50_000, expiry=EXPIRY))
    lv = _levels(pd.DataFrame(rows))
    assert {"MaxGamma", "MinGamma", "GammaFlip"} <= set(lv)
    assert abs(lv["MaxGamma"] / WIN - 1) <= 0.045 + 1e-9
    assert abs(lv["MinGamma"] / WIN - 1) <= 0.045 + 1e-9
