"""Registro de operações congeladas (core/div_ops_ledger.py) num pregão real (WIN, 16/12/2026).

Garante que o que o gráfico mostra é o que um operador veria ao vivo, barra a barra:
  - mesmo resultado do estudo (research/div_regras_entrada, regra C) nas duas saídas;
  - reiniciar o processo no meio do dia (estado lido do disco) não muda nada;
  - atualizar com atraso (várias barras de uma vez) dá o mesmo resultado;
  - operação registrada não muda se a fonte reescrever barras antigas depois (repintura).
"""
import json
import os

from core import div_ops_ledger as L
from core.div_engines_view import detect

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "div_ops_win_2026-12-16.json")

EXPECTED = {
    "card_op": [("V1", "10:15", "14:45", "oposto", 70.0), ("C2", "15:10", "16:00", "oposto", 605.0),
                ("V3", "16:05", "17:00", "stop", -315.0)],
    "fixo": [("V1", "10:15", "10:15", "alvo", 240.0), ("C2", "14:45", "14:50", "stop", -280.0),
             ("C3", "15:10", "15:45", "alvo", 240.0), ("V4", "16:05", "16:30", "alvo", 240.0)],
}


def _load():
    d = json.load(open(FIX, encoding="utf-8"))
    return d["bars"], d["walls"]


def _summary(view):
    return {m: [(o["label"], o["entry_time"], o.get("exit_time"), o.get("exit_reason"), o.get("pts")) for o in e["ops"]]
            for m, e in view["exits"].items()}


def _feed(bars, n, forming=True):
    feed = [dict(b, closed=True) for b in bars[:n]]
    if forming and n < len(bars):
        feed.append(dict(bars[n], closed=False))
    return feed


def test_bar_by_bar_matches_study(tmp_path):
    bars, walls = _load()
    led = L.OpsLedger(str(tmp_path), detect=detect)
    for n in range(1, len(bars) + 1):
        view = led.update("2026-12-16", _feed(bars, n), walls)
    assert _summary(view) == EXPECTED
    assert all(o["status"] == "ENCERRADA" for e in view["exits"].values() for o in e["ops"])


def test_restart_midday_reads_state_from_disk(tmp_path):
    bars, walls = _load()
    led = L.OpsLedger(str(tmp_path), detect=detect)
    for n in range(1, 60):
        led.update("2026-12-16", _feed(bars, n), walls)
    led2 = L.OpsLedger(str(tmp_path), detect=detect)  # processo novo, mesmo diretório
    for n in range(60, len(bars) + 1):
        view = led2.update("2026-12-16", _feed(bars, n), walls)
    assert _summary(view) == EXPECTED


def test_late_update_many_bars_at_once(tmp_path):
    bars, walls = _load()
    led = L.OpsLedger(str(tmp_path), detect=detect)
    for n in range(1, 30):
        led.update("2026-12-16", _feed(bars, n), walls)
    view = led.update("2026-12-16", _feed(bars, len(bars)), walls)  # ficou parado e voltou no fim do dia
    assert _summary(view) == EXPECTED
    assert any(o["catchup"] for e in view["exits"].values() for o in e["ops"])


def test_registered_ops_do_not_repaint(tmp_path):
    bars, walls = _load()
    led = L.OpsLedger(str(tmp_path), detect=detect)
    for n in range(1, 40):
        view = led.update("2026-12-16", _feed(bars, n), walls)
    before = _summary(view)
    assert before["fixo"][0][0] == "V1"
    # a fonte reescreve a onda e o preço das barras já fechadas: o registrado não muda
    rewritten = [dict(b, wave=-b["wave"], close=b["close"] + 50) for b in bars[:39]] + bars[39:]
    view = led.update("2026-12-16", _feed(rewritten, 40), walls)
    after = _summary(view)
    for mode in before:
        assert after[mode][: len(before[mode])] == before[mode]


def test_bars_from_series_marks_only_last_as_forming():
    series = [
        {"time": "09:00", "open": 1, "high": 2, "low": 0, "close": 1, "smart_swing_wave": 5, "is_bar_closed": False},
        {"time": "09:05", "open": 1, "high": 2, "low": 0, "close": 1, "smart_swing_wave": 5, "is_bar_closed": False},
        {"time": "08:55", "is_prev_day": True},
    ]
    out = L.bars_from_series(series)
    assert [b["closed"] for b in out] == [True, False]
