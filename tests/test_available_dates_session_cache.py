"""Lista de pregões inclui os dias salvos no cache de sessões (18/12/2026).

Com o histórico de Walls local parado em 10/11, depois da meia-noite o servidor mostrava o 10/11 como "último pregão
fechado" em vez do 17/12, que estava salvo em data/processed/gex_historical_sessions_v1/2026-12-17.json.
"""
import os

import pytest

pytest.importorskip("numpy")  # o motor importa numpy; o venv do servidor não tem


def test_dias_do_cache_de_sessoes_entram_na_lista(tmp_path, monkeypatch):
    import core.profit_mt5_flow_engine as eng

    root = tmp_path / "proj"
    (root / "mt5" / "Files").mkdir(parents=True)
    (root / "mt5" / "Files" / "magicwalls_gex_win_history.csv").write_text("session_date;type;price\n2026-11-10;Wall;1\n")
    cache = root / "data" / "processed" / "gex_historical_sessions_v1"
    cache.mkdir(parents=True)
    for d in ("2026-12-16", "2026-12-17"):
        (cache / f"{d}.json").write_text("{}")
    (cache / "lixo.json").write_text("{}")
    common = tmp_path / "common"
    common.mkdir()
    (common / "magicwalls_gex_win_history.csv").write_text("2026-11-05;Wall;1\n")
    monkeypatch.setattr(eng, "PROJECT_ROOT", str(root))
    monkeypatch.setattr(eng, "COMMON_FILES_DIR", str(common))

    dates = eng.list_available_gex_dates(260)
    prev = [d for d in dates if d < "2026-12-18"]
    assert prev[:2] == ["2026-12-17", "2026-12-16"]
    assert "2026-11-10" in dates and "2026-11-05" in dates  # os dois históricos contam
    assert "lixo" not in "".join(dates)
