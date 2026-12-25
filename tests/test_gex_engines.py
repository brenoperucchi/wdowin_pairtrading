"""Motores de GEX lado a lado: v1 (produção do ks4 até 24/12/2026) e v2 (upstream/main 77383d98).

Os níveis abaixo travam cada motor publicado. Se um deles mudar, a comparação entre motores perde o sentido: correção de
cálculo entra como motor novo. Na criação, os dois foram comparados com o código de origem em 211 pregões de 2026.
"""
import datetime
import sys
import types

import pytest

pytest.importorskip("pandas")
import pandas as pd

sys.modules.setdefault("MetaTrader5", types.ModuleType("MetaTrader5"))

from gex.engine import gex_engines, main, mt5_exporter  # noqa: E402

WIN, IBOV, WDO = 167755.0, 166662.0, 5480.0
DAY, EXPIRY = datetime.date(2026, 11, 26), datetime.date(2026, 12, 16)


def _chain(start, stop, step, spot):
    """Puts concentradas abaixo do preço e calls acima, com pesos diferentes por strike."""
    rows = []
    for i, k in enumerate(range(start, stop, step)):
        put, call = (900 - 23 * i, 60 + 7 * i) if k < spot else (40 + 3 * i, 300 + 31 * i)
        rows.append(dict(ticker=f"P{k}", type="PUT", strike=float(k), oi=max(put, 10) * 100, expiry=EXPIRY.isoformat()))
        rows.append(dict(ticker=f"C{k}", type="CALL", strike=float(k), oi=max(call, 10) * 100, expiry=EXPIRY.isoformat()))
    return pd.DataFrame(rows)


def _win(engine):
    return gex_engines.ENGINES[engine].win.calculate_gex_profile(
        _chain(150000, 185000, 1000, IBOV), current_win=WIN, current_ibov=IBOV, iv=0.18, expiry_days=14, r=0.14, ref_date=DAY)


def _wdo(engine):
    df = _chain(5200, 5800, 25, WDO)
    df["carry_ratio"], df["T_opt"], df["strike_wdo"] = 1.0, 14 / 252, df["strike"]
    return gex_engines.ENGINES[engine].wdo.calculate_wdo_levels(df, WDO, 0.12, 0.14)["walls"]


def _summary(walls):
    special = {w["type"]: w["price"] for w in walls if w["type"] not in ("Wall", "MidWall")}
    thick = {w["price"]: w["width"] for w in walls if w["type"] == "Wall" and w["width"] > 1}
    return special, thick


GOLDEN = {('wdo', 'v1'): ({'GammaFlip': 5489.39, 'MaxGamma': 5650.0, 'MinGamma': 5302.31}, {5500.0: 2, 5520.0: 3, 5550.0: 2}),
 ('wdo', 'v2'): ({'GammaFlip': 5470.51, 'MaxGamma': 5694.82, 'MinGamma': 5273.95},
                 {5280.0: 2,
                  5300.0: 2,
                  5320.0: 3,
                  5350.0: 3,
                  5380.0: 3,
                  5400.0: 3,
                  5420.0: 3,
                  5450.0: 3,
                  5480.0: 3,
                  5500.0: 3,
                  5520.0: 3,
                  5550.0: 3,
                  5580.0: 3,
                  5600.0: 3,
                  5620.0: 3,
                  5650.0: 3}),
 ('win', 'v1'): ({'GammaFlip': 164199.563, 'MaxGamma': 175000.499, 'MinGamma': 160206.025},
                 {169101.775: 2, 170108.333: 3, 171114.891: 2}),
 ('win', 'v2'): ({'GammaFlip': 163739.791, 'MaxGamma': 177484.79, 'MinGamma': 154670.11},
                 {159036.193: 2,
                  160042.751: 2,
                  161049.309: 2,
                  162055.868: 2,
                  163062.426: 2,
                  164068.984: 2,
                  165075.542: 2,
                  166082.1: 2,
                  167088.658: 2,
                  168095.217: 3,
                  169101.775: 3,
                  170108.333: 3,
                  171114.891: 3,
                  172121.449: 3,
                  173128.008: 3,
                  174134.566: 3,
                  175141.124: 3,
                  176147.682: 3,
                  177154.24: 3})}


@pytest.mark.parametrize("asset,engine", [("win", "v1"), ("win", "v2"), ("wdo", "v1"), ("wdo", "v2")])
def test_published_engine_does_not_change(asset, engine):
    assert _summary({"win": _win, "wdo": _wdo}[asset](engine)) == GOLDEN[asset, engine]


@pytest.mark.parametrize("levels", [_win, _wdo])
def test_wall_prices_are_the_same_in_every_engine(levels):
    """As Estratégias 1 e 2 usam só o preço das Walls e MidWalls."""
    prices = [[w["price"] for w in levels(e) if w["type"] in ("Wall", "MidWall")] for e in gex_engines.ENGINES]
    assert all(p == prices[0] for p in prices)


def test_business_days_follow_each_engine_calendar():
    # 24/12 e 25/12 não têm pregão: o v1 conta os dois, o v2 desconta
    start, end = datetime.date(2026, 12, 23), datetime.date(2026, 12, 28)
    assert gex_engines.ENGINES["v1"].wdo.business_days(start, end) == 3
    assert gex_engines.ENGINES["v2"].wdo.business_days(start, end) == 1


def test_primary_engine_comes_from_the_environment(monkeypatch):
    monkeypatch.delenv("MW_GEX_ENGINE", raising=False)
    assert gex_engines.primary_engine_id() == "v1"
    monkeypatch.setenv("MW_GEX_ENGINE", "V2")
    assert gex_engines.primary_engine_id() == "v2"
    monkeypatch.setenv("MW_GEX_ENGINE", "v9")
    with pytest.raises(ValueError):
        gex_engines.primary_engine_id()


def test_comparison_engine_failure_does_not_stop_the_primary(monkeypatch, capsys):
    monkeypatch.setenv("MW_GEX_ENGINE", "v1")

    def compute(engine, broken):
        if engine.id == broken:
            raise RuntimeError("sem dado")
        return engine.id

    assert gex_engines.run_all(lambda e: compute(e, "v2")) == ("v1", {"v1": "v1"})
    assert "ATENCAO: motor v2 falhou" in capsys.readouterr().out
    with pytest.raises(RuntimeError):
        gex_engines.run_all(lambda e: compute(e, "v1"))


@pytest.mark.parametrize("asset,export", [("win", mt5_exporter.export_to_mt5_common), ("wdo", mt5_exporter.export_wdo_to_mt5_common)])
def test_each_engine_writes_its_own_files(tmp_path, monkeypatch, asset, export):
    common, repo = tmp_path / "common", tmp_path / "repo"
    (repo / "mt5" / "Files").mkdir(parents=True)
    common.mkdir()
    monkeypatch.setattr(mt5_exporter, "get_mt5_common_files_dir", lambda: str(common))
    monkeypatch.setattr(mt5_exporter, "__file__", str(repo / "gex" / "engine" / "mt5_exporter.py"))
    shared = repo / "mt5" / "Files" / f"magicwalls_gex_{asset}_history.csv"
    shared.write_text("session_date;type;price;width\n2026-12-22;Wall;1.00;1\n")
    before = shared.read_text()

    export([dict(type="Wall", price=100.0, width=3)], session_date=DAY, engine="v1")
    export([dict(type="Wall", price=100.0, width=1)], session_date=DAY, engine="v2")

    for engine, width in (("v1", 3), ("v2", 1)):
        daily = (common / f"magicwalls_gex_{asset}_daily_{engine}.csv").read_text()
        history = (common / f"magicwalls_gex_{asset}_history_{engine}.csv").read_text()
        assert f"Wall;100.00;{width}" in daily and f"Wall;100.00;{width}" in history
        assert "2026-12-22" not in history  # o histórico comum pode misturar motores
    assert shared.read_text() == before
    assert not (common / f"magicwalls_gex_{asset}_daily.csv").exists()


def test_win_pipeline_feeds_the_panel_with_the_primary_and_writes_every_engine(monkeypatch):
    from gex.engine import analyzer, b3_downloader, b3_parser, profit_exporter, tradingview_exporter
    written, cached = {}, []
    monkeypatch.setenv("MW_GEX_ENGINE", "v2")
    monkeypatch.setattr(b3_downloader, "download_b3_positions", lambda **k: None)
    monkeypatch.setattr(b3_parser, "_find_latest_oi_file", lambda: "Posicoes em aberto-25-11-2026.csv")
    monkeypatch.setattr(main, "get_expected_trading_day", lambda *a: datetime.date(2026, 11, 25))
    chain = _chain(150000, 185000, 1000, IBOV).assign(expiry="2099-12-16")
    monkeypatch.setattr(main, "get_b3_options_data", lambda *a: chain)
    for engine in gex_engines.ENGINES.values():
        monkeypatch.setattr(engine.win, "estimate_inputs", lambda **k: {"iv": 0.18, "r": 0.14, "expiry_days": 14})
    monkeypatch.setattr(analyzer, "generate_gex_report", lambda *a, **k: None)
    monkeypatch.setattr(profit_exporter, "export_all", lambda **k: None)
    monkeypatch.setattr(tradingview_exporter, "save_walls_to_cache", lambda walls, **k: cached.append(walls))
    monkeypatch.setattr(tradingview_exporter, "export_unified_tradingview", lambda **k: None)
    monkeypatch.setattr(main, "push_walls_to_firebase", lambda walls: None)
    monkeypatch.setattr(mt5_exporter, "export_to_mt5_common", lambda walls, engine=None, **k: written.__setitem__(engine, walls))

    main.run_gex_pipeline(WIN, IBOV)

    assert set(written) == {None, "v1", "v2"}
    assert written[None] is written["v2"] and cached == [written["v2"]]
    assert _summary(written["v1"]) != _summary(written["v2"])


def test_ks4_declares_its_engine_and_deploy_checks_the_engine_files():
    import pathlib
    from deploy.ks4 import engine_drift
    root = pathlib.Path(__file__).resolve().parents[1]
    assert "MW_GEX_ENGINE=v1" in (root / "deploy/ks4/container/run_gex.sh").read_text(encoding="utf-8")
    for name in ("gex_engines", "gex_v1_win", "gex_v1_wdo", "gex_v2_win", "gex_v2_wdo", "wall_structure"):
        assert engine_drift._matches(f"gex/engine/{name}.py")


def test_carnival_and_year_end_are_not_trading_days():
    assert not main.is_b3_trading_day(datetime.date(2026, 2, 17))
    assert not main.is_b3_trading_day(datetime.datetime(2026, 12, 31, 10))
    assert main.is_b3_trading_day(datetime.date(2026, 12, 28))


@pytest.mark.parametrize("name", ["GEX_DAILY.bat", "GEX_DAILY_ALL.bat", "GEX_DAILY_SCHEDULED.bat"])
def test_windows_routines_keep_v2_as_primary(name):
    """Sem isso o computador do Miqueias voltaria ao v1 sem aviso."""
    import pathlib
    text = (pathlib.Path(__file__).resolve().parents[1] / name).read_text(encoding="utf-8")
    assert text.index("set MW_GEX_ENGINE=v2") < text.index("python.exe")
