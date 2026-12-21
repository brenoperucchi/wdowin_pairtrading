"""Regressão de 21/12/2026: o smoke da demo 72033102 abria e fechava 1 contrato no leilão de abertura e a demo
executava a preços fora do book real (6.715 pontos num contrato). O smoke agora só usa `order_check`."""
from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _executor(monkeypatch, tmp_path, check_retcode=0):
    fake = types.ModuleType("MetaTrader5")
    calls = {"send": 0, "check": 0}
    fake.TRADE_ACTION_DEAL, fake.ORDER_TYPE_BUY, fake.ORDER_TIME_GTC = 1, 0, 0
    fake.ORDER_FILLING_IOC, fake.ORDER_FILLING_RETURN, fake.ORDER_FILLING_FOK = 1, 2, 0

    def order_send(req):
        calls["send"] += 1
        raise AssertionError("o smoke não pode enviar ordem")

    def order_check(req):
        calls["check"] += 1
        return types.SimpleNamespace(retcode=check_retcode, comment="ok")

    fake.order_send, fake.order_check = order_send, order_check
    fake.terminal_info = lambda: types.SimpleNamespace(connected=True, trade_allowed=True)
    fake.symbol_info = lambda s: types.SimpleNamespace(filling_mode=2)
    fake.symbol_info_tick = lambda s: types.SimpleNamespace(bid=168000.0, ask=168005.0, time=0)
    monkeypatch.setitem(sys.modules, "MetaTrader5", fake)
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    sys.modules.pop("esp_paired_executor", None)
    mod = importlib.import_module("esp_paired_executor")
    monkeypatch.setattr(mod, "OUTDIR", str(tmp_path))
    monkeypatch.setattr(mod.time, "sleep", lambda *_: None)
    return mod, calls


class _Ex:
    sym = "WING27"

    def tick(self):
        return sys.modules["MetaTrader5"].symbol_info_tick(self.sym)

    def now(self):
        import datetime
        return datetime.datetime(2026, 12, 22, 9, 0, 30)

    def fills(self):
        return [1]


def test_smoke_valida_sem_enviar_ordem(monkeypatch, tmp_path):
    mod, calls = _executor(monkeypatch, tmp_path)
    assert mod.smoke(_Ex()) == 0
    assert calls == {"send": 0, "check": 1}
    assert list(tmp_path.glob("smoke_ok_*"))


def test_smoke_falha_sem_enviar_quando_a_checagem_recusa(monkeypatch, tmp_path):
    mod, calls = _executor(monkeypatch, tmp_path, check_retcode=10019)
    assert mod.smoke(_Ex()) == 1
    assert calls["send"] == 0 and calls["check"] == 12
