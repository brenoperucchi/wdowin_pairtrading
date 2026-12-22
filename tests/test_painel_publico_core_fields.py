import json

from scripts.painel_publico import _M5_UNUSED_FIELDS, _sanitize_etapa1, _sanitize_etapa1_5176


def _payload():
    bar = {"time": "10:00", "close": 1, "smart_swing_wave": 2.5, "cvd_inst": 3}
    bar.update({k: 1 for k in _M5_UNUSED_FIELDS})
    # brokers_available=True: com feed de corretoras as camadas por player são reais; sem ele o servidor do Miqueias
    # (cd8bb20, Bloco P) tira as camadas estimadas do MT5, regra que não é a deste teste.
    return json.dumps({"WIN": {"brokers_available": True, "caminho_a": {"m5_dealer_vs_flow_series": [bar]}}}).encode()


def test_core_corta_campos_sem_uso_e_mantem_os_usados():
    out = json.loads(_sanitize_etapa1(_payload()))
    bar = out["WIN"]["caminho_a"]["m5_dealer_vs_flow_series"][0]
    assert not (set(bar) & _M5_UNUSED_FIELDS)
    assert bar["smart_swing_wave"] == 2.5 and bar["cvd_inst"] == 3 and bar["close"] == 1


def test_pro_continua_recebendo_tudo():
    out = json.loads(_sanitize_etapa1_5176(_payload()))
    bar = out["WIN"]["caminho_a"]["m5_dealer_vs_flow_series"][0]
    assert _M5_UNUSED_FIELDS <= set(bar)
