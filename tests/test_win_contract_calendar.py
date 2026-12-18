"""Escolha do contrato WIN pelo calendário da B3 (core/profit_mt5_flow_engine.py).

Regressão de 17/12/2026: antes da abertura o WINZ26 (vencido em 16/12) ainda tinha os negócios do dia anterior,
ganhava a escolha por liquidez e o dia ficava marcado como resolvido; o gráfico ficou vazio até reiniciar.
"""
import sys
import types
from datetime import datetime as _dt

import pytest

pytest.importorskip("numpy")  # o motor importa numpy; o venv do servidor não tem (roda com o python3 do sistema)


class _Sym:
    def __init__(self, name, deals):
        self.name = name
        self.session_deals = deals


@pytest.fixture
def engine_mod(monkeypatch):
    fake = types.ModuleType("MetaTrader5")
    symbols = {"WINZ26": _Sym("WINZ26", 500000), "WING27": _Sym("WING27", 0),
               "WDOF27": _Sym("WDOF27", 1000), "WDOZ26": _Sym("WDOZ26", 0)}
    fake.symbols_get = lambda pat="": [s for n, s in symbols.items() if n.startswith(pat.rstrip("*"))]
    fake.symbol_info = lambda name: symbols.get(name)
    fake.symbol_select = lambda name, on=True: True
    fake.copy_rates_from_pos = lambda *a, **k: None
    fake.TIMEFRAME_D1 = 16408
    fake.__getattr__ = lambda name: 0  # constantes do MT5 que o módulo só lê na importação
    monkeypatch.setitem(sys.modules, "MetaTrader5", fake)
    for m in ("core.profit_mt5_flow_engine", "gex.engine.mt5_prices"):
        monkeypatch.delitem(sys.modules, m, raising=False)
    import core.profit_mt5_flow_engine as mod
    return mod


def _fake_now(monkeypatch, mod, day):
    class FakeDT(_dt):
        @classmethod
        def now(cls, tz=None):
            return _dt.fromisoformat(day + "T08:30:00")
    monkeypatch.setattr(mod, "datetime", FakeDT)
    import gex.engine.mt5_prices as mp
    monkeypatch.setattr(mp, "datetime", FakeDT, raising=False)


def test_win_uses_b3_calendar_before_open(engine_mod, monkeypatch):
    _fake_now(monkeypatch, engine_mod, "2026-12-17")
    assert engine_mod.ProfitMt5FlowEngine._expected_win_contract() == "WING27"


def test_detect_contracts_picks_new_win_even_if_old_has_more_deals(engine_mod, monkeypatch):
    _fake_now(monkeypatch, engine_mod, "2026-12-17")
    eng = engine_mod.ProfitMt5FlowEngine.__new__(engine_mod.ProfitMt5FlowEngine)
    eng.win_state = types.SimpleNamespace(active_contract="WINZ26")
    eng.wdo_state = types.SimpleNamespace(active_contract="WDOF27")
    eng._contracts_day = {}
    eng._detect_mt5_contracts()
    assert eng.win_state.active_contract == "WING27"
