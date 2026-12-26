"""A API de workday da B3 devolve dias úteis sem pregão (24/12/2026). O cálculo tem que usar o pregão anterior: não existe
barra das 16:55 nesse dia, e as Walls do pregão seguinte ficavam sem cálculo."""
import datetime
import sys
import types

import pytest

pytest.importorskip("pandas")
sys.modules.setdefault("MetaTrader5", types.ModuleType("MetaTrader5"))

from gex.engine import b3_downloader, main  # noqa: E402


def _workday(monkeypatch, day):
    import requests
    resp = types.SimpleNamespace(status_code=200, json=lambda: f'"{day}T00:00:00"')
    monkeypatch.setattr(requests, "get", lambda *a, **k: resp)


@pytest.mark.parametrize("api,expected", [
    ("2026-12-24", "2026-12-23"),  # segunda, 28/12
    ("2026-12-31", "2026-12-30"),  # segunda, 04/01
    ("2026-12-23", "2026-12-23"),
])
def test_expected_day_is_always_a_session(monkeypatch, api, expected):
    class Morning(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 28, 7, 30)

    monkeypatch.setattr(main, "datetime", types.SimpleNamespace(
        datetime=Morning, date=datetime.date, timedelta=datetime.timedelta))
    _workday(monkeypatch, api)
    assert main.get_expected_trading_day() == datetime.date.fromisoformat(expected)


def test_download_asks_for_the_last_session(monkeypatch):
    asked = []
    _workday(monkeypatch, "2026-12-24")
    monkeypatch.setattr(b3_downloader.os.path, "getsize", lambda p: 0)
    monkeypatch.setattr(b3_downloader, "_download_via_b3_api", lambda day, dest: asked.append(day) or True)
    b3_downloader.download_b3_positions()
    assert asked == ["2026-12-23"]
