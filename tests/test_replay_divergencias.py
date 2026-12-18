from scripts.replay_divergencias import bars_and_walls, replay


def test_replay_registra_primeira_emissao_e_repintura():
    calls = []

    def fake_detect(asset, bars, walls, engine, trades=None):
        calls.append(len(bars))
        if len(bars) < 6:
            return []
        f2 = "09:25" if len(bars) < 8 else "09:35"
        return [{"dir": -1, "f1_time": "09:00", "f2_time": f2, "trigger_time": None}]

    bars = [{"time": f"09:{m:02d}", "open": 1, "high": 1, "low": 1, "close": 1, "wave": 0} for m in range(0, 50, 5)]
    out = replay(fake_detect, "WIN", bars, [])
    assert [h for h, _ in out] == ["09:20", "09:25", "09:35"]
    assert out[2][1][0]["f2_time"] == "09:35"


def test_bars_ignora_dia_anterior_e_barra_aberta():
    obj = {"caminho_a": {"m5_dealer_vs_flow_series": [
        {"time": "16:55", "is_prev_day": True, "close": 1},
        {"time": "09:00", "close": 2, "smart_swing_wave": 5},
        {"time": "09:05", "close": 3, "is_bar_closed": False},
    ]}, "all_walls": [{"type": "MW", "price": 10}]}
    bars, walls = bars_and_walls(obj)
    assert [b["time"] for b in bars] == ["09:00"] and bars[0]["wave"] == 5.0
    assert walls == [{"type": "MW", "price": 10.0}]
