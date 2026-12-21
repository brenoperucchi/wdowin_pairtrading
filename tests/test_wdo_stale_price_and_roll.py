"""Regressão de 30/11/2026, dia de rolagem WDOZ26 -> WDOF27.

1. O cálculo das 07h32 pegou o último 16:55 que o MT5 tinha (26/11, WDOF27 = 5783,00) porque as barras de
   27/11 ainda não tinham sincronizado. O correto era 5550,50. Agora, com a data do pregão esperado, o preço
   velho é recusado (StaleMarketData) e o dia não é marcado como concluído, para o timer tentar de novo.
2. O servidor ligado desde sexta seguiu em WDOZ26, que vencia na segunda, porque o contrato só era escolhido
   quando estava vazio. Agora a escolha é refeita uma vez por dia e prefere o contrato do calendário da B3.
"""
import datetime
import sys
import types

import pytest

pytest.importorskip("pandas")
pytest.importorskip("numpy")

fake_mt5 = sys.modules.setdefault("MetaTrader5", types.ModuleType("MetaTrader5"))

from gex.engine import d1_price, main_dol  # noqa: E402

UTC = datetime.timezone.utc
EXPECTED = datetime.date(2026, 11, 27)


def _ts(day, hour, minute):
    return int(datetime.datetime(2026, 11, day, hour, minute, tzinfo=UTC).timestamp())


class FakeMt5:
    TIMEFRAME_M5, TIMEFRAME_D1 = 5, 16408

    def __init__(self, bars, d1=None, tick=None):
        self.bars, self.d1, self.tick = bars, d1, tick

    def symbol_select(self, *_):
        return True

    def copy_rates_from_pos(self, sym, tf, start, count):
        rows = self.bars if tf == self.TIMEFRAME_M5 else self.d1
        return rows[-count:] if rows else None

    def symbol_info_tick(self, sym):
        return self.tick

    def shutdown(self):
        pass


def _bar(day, hour, minute, close):
    return (_ts(day, hour, minute), 0.0, 0.0, 0.0, close)


@pytest.fixture(autouse=True)
def _sem_fontes_externas(monkeypatch, tmp_path):
    # o d1_price não pode ler o arquivo gravado de verdade nem consultar o motor, nem esperar entre tentativas
    from gex.engine import d1_price
    monkeypatch.setattr(d1_price, "PRICES_PATH", str(tmp_path / "d1_close_prices.json"))
    monkeypatch.setattr(d1_price, "_engine_day", lambda *a, **k: None)
    monkeypatch.setattr(d1_price.time, "sleep", lambda *_: None)


@pytest.fixture
def mt5_com(monkeypatch):
    def install(bars, **kw):
        monkeypatch.setattr(main_dol, "mt5", FakeMt5(bars, **kw))
    return install


def test_preco_velho_e_recusado_quando_falta_a_barra_do_pregao_esperado(mt5_com):
    # só existe o 16:55 de quinta 26/11 (5783,00): era o que o motor usava às 07h32 de segunda
    mt5_com([_bar(26, 16, 55, 5783.0), _bar(26, 18, 25, 5700.0)], d1=[(0, 0, 0, 0, 5692.0)])
    assert d1_price.resolve(main_dol.mt5, "WDOF27", EXPECTED) is None


def test_sem_data_esperada_mantem_o_comportamento_antigo(mt5_com):
    mt5_com([_bar(26, 16, 55, 5783.0), _bar(26, 18, 25, 5700.0)])
    price, _ = main_dol._get_synced_m5_price("WDOF27")
    assert price == 5783.0


def test_usa_o_1655_do_pregao_esperado(mt5_com):
    mt5_com([_bar(26, 16, 55, 5783.0), _bar(27, 16, 55, 5550.5), _bar(27, 18, 25, 5614.0)])
    got = d1_price.resolve(main_dol.mt5, "WDOF27", EXPECTED)
    assert got.close == 5550.5 and got.bar_ts == _ts(27, 16, 55)


def test_de_manha_a_ultima_barra_do_dia_nao_substitui_o_1655(mt5_com):
    # pode ser um dia sincronizado pela metade; pregão que fechou cedo só é aceito pela gravação da noite (d1_price)
    mt5_com([_bar(26, 16, 55, 5783.0), _bar(27, 14, 55, 5560.0), _bar(27, 15, 25, 5558.0)])
    assert d1_price.resolve(main_dol.mt5, "WDOF27", EXPECTED) is None


def test_get_wdo_price_levanta_stale_e_nao_devolve_preco(monkeypatch, mt5_com):
    mt5_com([_bar(26, 16, 55, 5783.0)])
    monkeypatch.setattr(main_dol, "init_mt5_robust", lambda *_: True)
    monkeypatch.setattr(main_dol, "_detect_active_wdo", lambda *_: "WDOF27")
    with pytest.raises(main_dol.StaleMarketData):
        main_dol.get_wdo_price(datetime.date(2026, 11, 30), expected_date=EXPECTED, strict_expected_date=True)


def test_run_gex_nao_marca_o_dia_como_concluido_quando_um_modulo_falha():
    import pathlib
    sh = (pathlib.Path(__file__).resolve().parents[1] / "deploy/ks4/container/run_gex.sh").read_text(encoding="utf-8")
    assert sh.index('if [ "$rc" -ne 0 ]') < sh.index('touch "$MARK"')


# --- rolagem do contrato no servidor de fluxo ---------------------------------------------------------------

def _engine_class(monkeypatch):
    pytest.importorskip("core.profit_mt5_flow_engine")
    from core import profit_mt5_flow_engine as pe
    return pe


class _Sym:
    def __init__(self, name, deals):
        self.name, self.session_deals = name, deals


def _fake_engine(pe, monkeypatch, symbols, expected):
    monkeypatch.setattr(pe, "mt5", types.SimpleNamespace(
        symbols_get=lambda pat: [s for s in symbols if s.name.startswith(pat.rstrip("*"))],
        symbol_select=lambda *_: True,
        symbol_info=lambda name: object() if name in {s.name for s in symbols} else None,
        copy_rates_from_pos=lambda *a: None,
        TIMEFRAME_D1=16408,
    ))
    monkeypatch.setattr("gex.engine.mt5_prices.get_b3_expected_wdo_contract", lambda d=None: (expected, "WDOZ26"))
    # o calendário do WIN também depende da data: depois de 16/12/2026 ele já devolvia WING27 e o teste de pré-pregão
    # quebrava (relatório do Miqueias na issue #3). Aqui o calendário não opina, como no WDO com expected="".
    monkeypatch.setattr("gex.engine.mt5_prices.get_b3_expected_win_contract", lambda d=None: ("", "WINZ26"))
    eng = pe.ProfitMt5FlowEngine.__new__(pe.ProfitMt5FlowEngine)
    eng.win_state = types.SimpleNamespace(active_contract="WINZ26")
    eng.wdo_state = types.SimpleNamespace(active_contract="WDOZ26")  # ligado desde sexta
    return eng


def test_servidor_ligado_desde_sexta_vira_para_o_contrato_do_dia(monkeypatch):
    pe = _engine_class(monkeypatch)
    eng = _fake_engine(pe, monkeypatch, [_Sym("WDOZ26", 13473), _Sym("WDOF27", 71833), _Sym("WINZ26", 5)], "WDOF27")
    eng._detect_mt5_contracts()
    assert eng.wdo_state.active_contract == "WDOF27"


def test_sem_liquidez_no_pre_pregao_mantem_o_contrato_atual(monkeypatch):
    pe = _engine_class(monkeypatch)
    eng = _fake_engine(pe, monkeypatch, [_Sym("WINZ26", 0)], "")
    eng._detect_mt5_contracts()
    assert eng.wdo_state.active_contract == "WDOZ26" and eng.win_state.active_contract == "WINZ26"


def test_pre_pregao_sem_negocios_tenta_de_novo_no_proximo_ciclo(monkeypatch):
    pe = _engine_class(monkeypatch)
    symbols = [_Sym("WINZ26", 0), _Sym("WING27", 0)]
    eng = _fake_engine(pe, monkeypatch, symbols, "")
    eng._detect_mt5_contracts()
    assert eng.win_state.active_contract == "WINZ26"
    symbols[1].session_deals = 900  # abriu o pregão e o contrato novo ganhou liquidez
    eng._detect_mt5_contracts()
    assert eng.win_state.active_contract == "WING27"
