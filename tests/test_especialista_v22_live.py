"""Testes unitários de entrada ao vivo e paridade histórica para core/especialista_v22.py."""

from __future__ import annotations

from core import especialista_v22 as esp


def _make_bars(times: list[str]) -> list[dict]:
    bars = []
    for tm in times:
        bars.append(
            {
                "time": tm,
                "open": 129950.0,
                "high": 129980.0,
                "low": 129920.0,
                "close": 129900.0,
                "wave": 100.0,
                "nwe50_line": 130000.0,
                "nwe50_upper": 130200.0,
            }
        )
    return bars


def _patch_v32(monkeypatch, trigger_idx: int) -> None:
    def fake_engine_v32(fb, levels, p, mode, atr=None, opt=None):
        return [{"dir": 1, "k": max(0, trigger_idx - 4), "j": max(1, trigger_idx - 1)}]

    def fake_triggers(fb, cands, p):
        if trigger_idx >= len(fb):
            return [], None
        return [
            {
                "idx": trigger_idx,
                "dir": 1,
                "j": max(1, trigger_idx - 1),
                "super": False,
                "esp": "Wall",
                "sub": "(a)+(b)",
            }
        ], None

    monkeypatch.setattr(esp._M, "engine_v32", fake_engine_v32)
    monkeypatch.setattr(esp._M, "triggers", fake_triggers)


def test_live_trigger_on_last_closed_bar_enters_immediately(monkeypatch) -> None:
    times = [
        "09:30", "09:35", "09:40", "09:45", "09:50", "09:55",
        "10:00", "10:05", "10:10", "10:15", "10:20", "10:25",
    ]
    bars = _make_bars(times)
    sig_bars = bars[:-1]  # última barra fechada: 10:20 (idx 10); barra 10:25 em formação
    _patch_v32(monkeypatch, trigger_idx=len(sig_bars) - 1)

    trades = esp.run(sig_bars, [], exec_bars=bars, is_live=True)
    assert len(trades) == 1
    tr = trades[0]
    assert tr["time"] == "10:25"
    assert tr["entry_idx"] == len(bars) - 1
    assert tr["entry_price"] == bars[-1]["open"]
    assert tr["is_open"] is True
    assert tr["exit_reason"] == "ABERTA"
    assert tr["time_limit"] == "11:30"


def test_live_entry_stable_after_bar_closes(monkeypatch) -> None:
    times = [
        "09:30", "09:35", "09:40", "09:45", "09:50", "09:55",
        "10:00", "10:05", "10:10", "10:15", "10:20", "10:25",
    ]
    bars_live = _make_bars(times)
    sig_live = bars_live[:-1]
    _patch_v32(monkeypatch, trigger_idx=len(sig_live) - 1)
    trades_live = esp.run(sig_live, [], exec_bars=bars_live, is_live=True)

    bars_next = _make_bars(times + ["10:30"])
    sig_next = bars_next[:-1]
    trades_next = esp.run(sig_next, [], exec_bars=bars_next, is_live=True)

    assert len(trades_live) == 1
    assert len(trades_next) == 1
    assert trades_next[0]["time"] == trades_live[0]["time"] == "10:25"
    assert trades_next[0]["entry_idx"] == trades_live[0]["entry_idx"]
    assert trades_next[0]["entry_price"] == trades_live[0]["entry_price"]
    assert trades_next[0]["direction"] == trades_live[0]["direction"]


def test_historical_mode_skips_last_bar_without_exec_next(monkeypatch) -> None:
    times = [
        "09:30", "09:35", "09:40", "09:45", "09:50", "09:55",
        "10:00", "10:05", "10:10", "10:15", "10:20", "10:25",
    ]
    bars = _make_bars(times)
    sig_bars = bars[:-1]
    _patch_v32(monkeypatch, trigger_idx=len(sig_bars) - 1)

    # Sem barra seguinte disponível para entrada em exec_bars
    assert esp.run(sig_bars, [], exec_bars=None, is_live=False) == []

    # Com a barra 10:25 presente em exec_bars, entrada histórica ocorre normalmente em 10:25
    trades = esp.run(bars, [], exec_bars=bars, is_live=False)
    assert len(trades) == 1
    assert trades[0]["time"] == "10:25"
    assert trades[0]["entry_price"] == bars[-1]["open"]
    assert trades[0]["is_open"] is False
    assert trades[0]["exit_reason"] == "FIM"
