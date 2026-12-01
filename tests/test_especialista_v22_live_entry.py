"""Regressão de 01/12/2026: a ESP_DIV_V22_WIN só aparecia ao vivo uma barra depois (5 min de atraso).

`run()` descartava o gatilho da última barra fechada porque exigia a barra seguinte dentro de `sig_bars`. Ao vivo o motor
passa `sig_bars = barras fechadas` e `exec_bars = fechadas + a barra em formação (só a abertura)`: a entrada é a abertura
dessa barra em formação e o sinal tem que sair já nela, como na Carteira (`_resolve_entry_idx`)."""
from __future__ import annotations

import pytest

from core import especialista_v22 as E


def _bars(n=13, start_min=600):
    out = []
    for i in range(n):
        m = start_min + 5 * i
        out.append({"time": f"{m // 60:02d}:{m % 60:02d}", "open": 100000.0, "high": 100050.0, "low": 99950.0,
                    "close": 100000.0, "wave": 0.0, "nwe50_line": 100000.0, "nwe50_upper": 100100.0})
    return out


@pytest.fixture
def trigger_at_bar_5(monkeypatch):
    """Força um único gatilho de COMPRA na barra 5 (10:25), com a entrada na barra 6 (10:30)."""
    cands = [{"dir": 1, "j": 4, "k": 2}]
    trig = [{"idx": 5, "dir": 1, "j": 4, "super": False, "esp": "WALL", "sub": "C2"}]
    monkeypatch.setattr(E._M, "atr_series", lambda fb, tick: [50.0] * len(fb))
    monkeypatch.setattr(E._M, "engine_v32", lambda *a, **k: cands)
    monkeypatch.setattr(E._M, "triggers", lambda fb, c, P: (trig, None))


def test_signal_appears_on_the_forming_bar(trigger_at_bar_5):
    exec_bars = _bars()[:7]                 # fechadas até 10:25 + barra em formação 10:30 (só a abertura)
    sig_bars = exec_bars[:-1]
    out = E.run(sig_bars, [], exec_bars=exec_bars, is_live=True)
    assert len(out) == 1, "o gatilho da última barra fechada tem que gerar o sinal na abertura da barra em formação"
    t = out[0]
    assert t["time"] == "10:30" and t["entry_price"] == 100000.0 and t["direction"] == "COMPRA"
    assert t["is_open"] is True and t["trigger_time"] == "10:25"


def test_backtest_entry_is_unchanged(trigger_at_bar_5):
    bars = _bars()                          # dia completo: a barra seguinte ao gatilho existe em sig_bars
    out = E.run(bars, [], exec_bars=bars, is_live=False)
    assert len(out) == 1
    assert out[0]["time"] == "10:30" and out[0]["entry_price"] == 100000.0


def test_live_and_backtest_agree_on_the_entry(trigger_at_bar_5):
    live = E.run(_bars()[:6], [], exec_bars=_bars()[:7], is_live=True)
    bt = E.run(_bars(), [], exec_bars=_bars(), is_live=False)
    assert (live[0]["time"], live[0]["entry_price"], live[0]["direction"]) == (bt[0]["time"], bt[0]["entry_price"], bt[0]["direction"])


def test_no_forming_bar_means_no_signal(trigger_at_bar_5):
    """Sem a barra em formação em exec_bars não há onde entrar: não inventa sinal."""
    closed = _bars()[:6]
    assert E.run(closed, [], exec_bars=closed, is_live=True) == []
