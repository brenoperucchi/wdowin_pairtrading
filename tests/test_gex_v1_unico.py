"""Motor único de GEX (v1), decidido na issue #8 em 25/12/2026: espessura por ranking (3, 2, 2, 1...) e calendário da B3."""
import datetime
import pathlib
import sys
import types

import pytest

pytest.importorskip("pandas")
import pandas as pd

sys.modules.setdefault("MetaTrader5", types.ModuleType("MetaTrader5"))

from gex.engine import main, main_dol, walls_calculator  # noqa: E402
from gex.engine.b3_dol_parser import _get_dol_expiration  # noqa: E402

WIN, IBOV = 167755.0, 166662.0
DAY, EXPIRY = datetime.date(2026, 11, 26), "2026-12-16"
ROOT = pathlib.Path(__file__).resolve().parents[1]


def _chain():
    """Puts concentradas abaixo do preço e calls acima, com pesos diferentes por strike."""
    rows = []
    for i, k in enumerate(range(150000, 185000, 1000)):
        put, call = (900 - 23 * i, 60 + 7 * i) if k < IBOV else (40 + 3 * i, 300 + 31 * i)
        rows.append(dict(ticker=f"P{k}", type="PUT", strike=float(k), oi=max(put, 10) * 100, expiry=EXPIRY))
        rows.append(dict(ticker=f"C{k}", type="CALL", strike=float(k), oi=max(call, 10) * 100, expiry=EXPIRY))
    return pd.DataFrame(rows)


def test_win_levels_are_the_v1_ones():
    walls = walls_calculator.calculate_gex_profile(
        _chain(), current_win=WIN, current_ibov=IBOV, iv=0.18, expiry_days=14, r=0.14, ref_date=DAY)
    special = {w["type"]: w["price"] for w in walls if w["type"] not in ("Wall", "MidWall")}
    thick = {w["price"]: w["width"] for w in walls if w["type"] == "Wall" and w["width"] > 1}
    assert special == {"GammaFlip": 164199.563, "MaxGamma": 175000.499, "MinGamma": 160206.025}
    # O v2 engrossava quase todas as Walls e mudava os robôs que filtram por espessura (L3, C1)
    assert thick == {169101.775: 2, 170108.333: 3, 171114.891: 2}


@pytest.mark.parametrize("module", [main, main_dol, walls_calculator])
def test_days_to_expiry_skip_b3_holidays(module):
    # 24/12 e 25/12 não têm pregão
    assert module.count_b3_business_days(datetime.date(2026, 12, 23), datetime.date(2026, 12, 28)) == 1
    assert "busday_count" not in pathlib.Path(module.__file__).read_text(encoding="utf-8")


def test_carnival_and_year_end_are_not_trading_days():
    assert not main.is_b3_trading_day(datetime.date(2026, 2, 17))
    assert not main.is_b3_trading_day(datetime.datetime(2026, 12, 31, 10))
    assert main.is_b3_trading_day(datetime.date(2026, 12, 28))


def test_january_dollar_expiry_skips_new_year():
    assert _get_dol_expiration(2027, 1) == datetime.datetime(2027, 1, 4)
    assert _get_dol_expiration(2027, 2) == datetime.datetime(2027, 2, 1)
    assert _get_dol_expiration(2026, 12) == datetime.datetime(2026, 12, 1)


def test_no_environment_can_switch_the_engine():
    """Um motor só: rotina nenhuma escolhe outro cálculo para os arquivos que os robôs leem."""
    files = [*ROOT.glob("GEX_DAILY*.bat"), ROOT / "deploy/ks4/container/run_gex.sh", *(ROOT / "gex/engine").glob("*.py")]
    assert len(files) > 10
    assert [f.name for f in files if "MW_GEX_ENGINE" in f.read_text(encoding="utf-8", errors="ignore")] == []
