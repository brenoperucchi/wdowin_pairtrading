"""Preço das 16:55 de D-1 para as Walls (gex/engine/d1_price.py).

Regressão de 30/11/2026 (WDO com o 16:55 de 26/11, Walls 232 pontos deslocadas) e de 27/11/2026 (WIN estimado pelo
IBOV do Yahoo): com o MT5 atrasado o cálculo tem de achar a barra certa em outra fonte (gravação da noite ou barras do
motor) e, se nenhuma tiver, não calcular. Nunca usar fechamento diário, último tick, barra parcial ou de outro dia.
"""
import datetime
import sys
import types

import pytest

sys.modules.setdefault("MetaTrader5", types.ModuleType("MetaTrader5"))

from gex.engine import d1_price  # noqa: E402

UTC = datetime.timezone.utc
D1 = datetime.date(2026, 11, 27)


def _ts(day, hour, minute):
    return int(datetime.datetime(2026, 11, day, hour, minute, tzinfo=UTC).timestamp())


def _bar(day, hour, minute, close):
    return (_ts(day, hour, minute), 0.0, 0.0, 0.0, close)


class FakeMt5:
    TIMEFRAME_M5, TIMEFRAME_D1 = 5, 16408

    def __init__(self, bars_by_symbol, tick=None, d1=None):
        self.bars, self.tick, self.d1, self.calls = bars_by_symbol, tick, d1, 0

    def symbol_select(self, *_):
        return True

    def copy_rates_from_pos(self, sym, tf, start, count):
        self.calls += 1
        rows = self.bars.get(sym) if tf == self.TIMEFRAME_M5 else self.d1
        return rows[-count:] if rows else None

    def symbol_info_tick(self, sym):
        return self.tick

    def shutdown(self):
        pass


def _engine(symbol_in_source, bars):
    return {"selected_date": D1.isoformat(),
            "WDO": {"source": f"HISTÓRICO MT5 ({D1} · {symbol_in_source})",
                    "caminho_a": {"m5_dealer_vs_flow_series": [{"time": t, "close": c} for t, c in bars]}}}


@pytest.fixture(autouse=True)
def isolado(monkeypatch, tmp_path):
    monkeypatch.setattr(d1_price, "PRICES_PATH", str(tmp_path / "d1_close_prices.json"))
    monkeypatch.setattr(d1_price, "_engine_day", lambda *a, **k: None)
    monkeypatch.setattr(d1_price.time, "sleep", lambda *_: None)


# MT5 da manhã de 30/11: só tem até 26/11, mais o diário e o último tick de 27/11 (substitutos proibidos)
ATRASADO = {"WDOF27": [_bar(26, 16, 55, 5783.0), _bar(26, 18, 25, 5700.0)]}
TICK_27 = types.SimpleNamespace(last=5612.0, time=_ts(27, 21, 29))


def test_mt5_atrasado_sem_outra_fonte_nao_devolve_preco(capsys):
    mt5 = FakeMt5(ATRASADO, tick=TICK_27, d1=[(_ts(27, 0, 0), 0, 0, 0, 5614.0)])
    assert d1_price.resolve(mt5, "WDOF27", D1) is None
    assert "ALERTA" in capsys.readouterr().out


def test_barra_parcial_do_dia_nao_serve_de_manha():
    # o MT5 sincronizou 27/11 só até 14:00: a última barra do dia NÃO é o 16:55
    mt5 = FakeMt5({"WDOF27": [_bar(26, 16, 55, 5783.0), _bar(27, 13, 55, 5560.0)]})
    assert d1_price.resolve(mt5, "WDOF27", D1, use_engine=False) is None


def test_usa_a_barra_exata_do_mt5():
    mt5 = FakeMt5({"WDOF27": [_bar(27, 16, 50, 5552.0), _bar(27, 16, 55, 5550.5), _bar(27, 17, 0, 5560.0)]})
    got = d1_price.resolve(mt5, "WDOF27", D1)
    assert (got.close, got.bar_ts, got.source) == (5550.5, _ts(27, 16, 55), "mt5")


def test_mt5_atrasado_usa_a_gravacao_da_noite_sem_consultar_o_mt5():
    data = {}
    d1_price.record_day(FakeMt5({"WDOF27": [_bar(27, 16, 55, 5550.5)]}), ["WDOF27"], D1, data, use_engine=False)
    d1_price.save_prices(data)
    mt5 = FakeMt5(ATRASADO)
    got = d1_price.resolve(mt5, "WDOF27", D1)
    assert (got.close, got.source) == (5550.5, "gravado") and mt5.calls == 0


def test_mt5_atrasado_usa_as_barras_do_motor_do_mesmo_contrato(monkeypatch):
    monkeypatch.setattr(d1_price, "_engine_day", lambda *a, **k: _engine("WDOF27", [("16:50", 5552.0), ("16:55", 5550.5)]))
    got = d1_price.resolve(FakeMt5(ATRASADO), "WDOF27", D1)
    assert (got.close, got.bar_ts, got.source) == (5550.5, _ts(27, 16, 55), "motor")


def test_barras_do_motor_de_outro_contrato_nao_servem(monkeypatch):
    # dia de rolagem: o motor ainda estava no WDOZ26
    monkeypatch.setattr(d1_price, "_engine_day", lambda *a, **k: _engine("WDOZ26", [("16:55", 5540.0)]))
    assert d1_price.resolve(FakeMt5(ATRASADO), "WDOF27", D1) is None


def test_gravacao_confirmada_quando_mt5_e_motor_batem(monkeypatch):
    monkeypatch.setattr(d1_price, "_engine_day", lambda *a, **k: _engine("WDOF27", [("16:55", 5550.5)]))
    data = {}
    res = d1_price.record_day(FakeMt5({"WDOF27": [_bar(27, 16, 55, 5550.5)]}), ["WDOF27"], D1, data)
    assert res == {"WDOF27": "confirmed"} and data[D1.isoformat()]["WDOF27"]["close"] == 5550.5


def test_fontes_divergentes_nao_gravam_preco_utilizavel(monkeypatch):
    monkeypatch.setattr(d1_price, "_engine_day", lambda *a, **k: _engine("WDOF27", [("16:55", 5600.0)]))
    data = {}
    res = d1_price.record_day(FakeMt5({"WDOF27": [_bar(27, 16, 55, 5550.5)]}), ["WDOF27"], D1, data)
    d1_price.save_prices(data)
    assert res == {"WDOF27": "conflict"} and d1_price.stored_close("WDOF27", D1) is None


def test_pregao_que_fechou_cedo_so_e_aceito_a_noite_com_o_dia_seguinte_presente():
    bars = [_bar(27, 14, 55, 5560.0), _bar(27, 15, 25, 5558.0)]
    assert d1_price.mt5_bar(FakeMt5({"WDOF27": bars}), "WDOF27", D1, allow_early_close=True) is None
    bars_com_30 = bars + [_bar(30, 9, 0, 5530.0)]
    assert d1_price.mt5_bar(FakeMt5({"WDOF27": bars_com_30}), "WDOF27", D1, allow_early_close=True)[0] == 5558.0
    assert d1_price.mt5_bar(FakeMt5({"WDOF27": bars_com_30}), "WDOF27", D1) is None


def test_noite_completa_dias_que_ficaram_sem_preco():
    data = {D1.isoformat(): {"WDOF27": {"status": "missing"}}}
    res = d1_price.record_day(FakeMt5({"WDOF27": [_bar(27, 16, 55, 5550.5)]}), ["WDOF27"], D1, data, use_engine=False)
    assert res == {"WDOF27": "single"} and data[D1.isoformat()]["WDOF27"]["close"] == 5550.5


def _fake_win_mt5(bars):
    fake = FakeMt5(bars)
    fake.initialize = lambda *a, **k: True
    fake.symbols_get = lambda *a: [types.SimpleNamespace(name="WING27")]
    fake.terminal_info = lambda: types.SimpleNamespace(connected=True)
    fake.last_error = lambda: (0, "")
    return fake


def test_win_com_mt5_atrasado_nao_calcula(monkeypatch):
    from gex.engine import mt5_prices
    monkeypatch.setattr(mt5_prices, "mt5", _fake_win_mt5({"WING27": [_bar(26, 16, 55, 160000.0)],
                                                          "IBOV": [_bar(26, 16, 55, 158000.0)]}))
    monkeypatch.setattr(mt5_prices, "_detect_active_win", lambda *a: "WING27")
    monkeypatch.setattr(mt5_prices, "_get_expected_trading_day", lambda: D1)
    monkeypatch.setattr(mt5_prices.time, "sleep", lambda *_: None)
    with pytest.raises(d1_price.StaleMarketData):
        mt5_prices.get_mt5_prices()


def test_win_usa_win_e_ibov_da_barra_16_55_de_d1(monkeypatch):
    from gex.engine import mt5_prices
    monkeypatch.setattr(mt5_prices, "mt5", _fake_win_mt5({
        "WING27": [_bar(27, 16, 55, 161000.0), _bar(27, 18, 25, 161500.0)],
        "IBOV": [_bar(27, 16, 55, 159000.0), _bar(27, 17, 55, 159300.0)]}))
    monkeypatch.setattr(mt5_prices, "_detect_active_win", lambda *a: "WING27")
    monkeypatch.setattr(mt5_prices, "_get_expected_trading_day", lambda: D1)
    f_win, s_ibov, when = mt5_prices.get_mt5_prices()
    assert (f_win, s_ibov) == (161000.0, 159000.0) and when.hour == 16 and when.minute == 55


def test_wdo_com_mt5_atrasado_se_recupera_pela_gravacao_da_noite(monkeypatch):
    pytest.importorskip("pandas")
    from gex.engine import main_dol
    data = {}
    d1_price.record_day(FakeMt5({"WDOF27": [_bar(27, 16, 55, 5550.5)]}), ["WDOF27"], D1, data, use_engine=False)
    d1_price.save_prices(data)
    monkeypatch.setattr(main_dol, "mt5", FakeMt5(ATRASADO))
    monkeypatch.setattr(main_dol, "init_mt5_robust", lambda *_: True)
    monkeypatch.setattr(main_dol, "_detect_active_wdo", lambda *_: "WDOF27")
    monkeypatch.setattr(main_dol.mt5, "symbols_get", lambda *_: [], raising=False)
    price, sym, prices = main_dol.get_wdo_price(datetime.date(2026, 11, 30), expected_date=D1, strict_expected_date=True)
    assert (price, sym) == (5550.5, "WDOF27") and prices["WDOF27"] == 5550.5


# ── Revisão do Miqueias na issue #7 (22/12/2026): três buracos da cascata ──

def test_conflito_da_segunda_rodada_derruba_o_single_da_primeira(monkeypatch):
    # 18:50: só o MT5 respondeu (single). 20:30: o motor responde com outro preço. O single não pode valer de manhã.
    data = {}
    d1_price.record_day(FakeMt5({"WDOF27": [_bar(27, 16, 55, 5550.5)]}), ["WDOF27"], D1, data, use_engine=False)
    monkeypatch.setattr(d1_price, "_engine_day", lambda *a, **k: _engine("WDOF27", [("16:55", 5600.0)]))
    res = d1_price.record_day(FakeMt5({"WDOF27": [_bar(27, 16, 55, 5550.5)]}), ["WDOF27"], D1, data)
    d1_price.save_prices(data)
    rec = data[D1.isoformat()]["WDOF27"]
    assert res == {"WDOF27": "conflict"} and rec["status"] == "conflict" and rec["close"] is None
    assert rec["previous"]["close"] == 5550.5          # o valor antigo fica só para auditoria
    assert d1_price.stored_close("WDOF27", D1) is None


def test_pregao_que_fechou_cedo_e_gravado_na_noite_do_proprio_dia():
    # véspera de feriado: o pregão de 27/11 acabou às 15:25; às 18:50 ainda não existe o dia seguinte no MT5
    bars = [_bar(27, 14, 55, 5560.0), _bar(27, 15, 25, 5558.0)]
    data = {}
    noite = datetime.datetime(2026, 11, 27, 18, 50)
    res = d1_price.record_day(FakeMt5({"WDOF27": bars}), ["WDOF27"], D1, data, use_engine=False, now=noite)
    d1_price.save_prices(data)
    assert res == {"WDOF27": "single"} and d1_price.stored_close("WDOF27", D1) == (5558.0, _ts(27, 15, 25))
    # durante o pregão o mesmo dia ainda não acabou: não grava a última barra
    data2 = {}
    tarde = datetime.datetime(2026, 11, 27, 15, 30)
    assert d1_price.record_day(FakeMt5({"WDOF27": bars}), ["WDOF27"], D1, data2, use_engine=False, now=tarde) == {"WDOF27": "missing"}


def test_win_com_mt5_fechado_usa_a_gravacao_da_noite(monkeypatch):
    from gex.engine import mt5_prices
    data = {}
    d1_price.record_day(FakeMt5({"WING27": [_bar(27, 16, 55, 161000.0)], "IBOV": [_bar(27, 16, 55, 159000.0)]}),
                        ["WING27", "IBOV"], D1, data, use_engine=False)
    d1_price.save_prices(data)
    fechado = _fake_win_mt5({})
    fechado.initialize = lambda *a, **k: False
    monkeypatch.setattr(mt5_prices, "mt5", fechado)
    monkeypatch.setattr(mt5_prices.os.path, "exists", lambda *_: True)
    monkeypatch.setattr(mt5_prices, "get_b3_expected_win_contract", lambda *a: ("WING27", None, None))
    monkeypatch.setattr(mt5_prices, "_get_expected_trading_day", lambda: D1)
    f_win, s_ibov, when = mt5_prices.get_mt5_prices()
    assert (f_win, s_ibov) == (161000.0, 159000.0) and when.hour == 16 and when.minute == 55


def test_wdo_com_mt5_fechado_usa_a_gravacao_da_noite(monkeypatch):
    pytest.importorskip("pandas")
    from gex.engine import main_dol
    data = {}
    d1_price.record_day(FakeMt5({"WDOF27": [_bar(27, 16, 55, 5550.5)]}), ["WDOF27"], D1, data, use_engine=False)
    d1_price.save_prices(data)
    monkeypatch.setattr(main_dol, "init_mt5_robust", lambda *_: False)
    monkeypatch.setattr(main_dol, "get_b3_expected_wdo_contract", lambda *a, **k: ("WDOF27", "WDOZ26"))
    price, sym, prices = main_dol.get_wdo_price(datetime.date(2026, 11, 30), expected_date=D1, strict_expected_date=True)
    assert (price, sym) == (5550.5, "WDOF27") and prices == {"WDOF27": 5550.5}


def test_wdo_com_mt5_fechado_ignora_contrato_extra_vencido(monkeypatch):
    pytest.importorskip("pandas")
    # ressalva do Miqueias na issue #7: com o terminal aberto o contrato vencido já era pulado; fechado, não
    from gex.engine import main_dol

    closes = {"WDOF27": 5400.0, "WDOZ26": 5380.0, "WDOG27": 5420.0}
    monkeypatch.setattr(main_dol, "init_mt5_robust", lambda *_: False)
    monkeypatch.setattr(main_dol, "get_b3_expected_wdo_contract", lambda *a, **k: ("WDOF27", "WDOZ26"))
    monkeypatch.setattr(main_dol.d1_price, "stored_offline",
                        lambda sym, day, path=None: d1_price.D1Close(sym, day, closes[sym], 0, "gravado"))

    def contratos(ref):
        return set(main_dol.get_wdo_price(ref, extra_symbols=["WDOZ26", "WDOG27"], expected_date=D1,
                                          strict_expected_date=True)[2])

    assert contratos(datetime.date(2026, 12, 2)) == {"WDOF27", "WDOG27"}  # WDOZ26 venceu em 01/12
    assert contratos(datetime.date(2026, 11, 30)) == {"WDOF27", "WDOZ26", "WDOG27"}  # ainda valia
