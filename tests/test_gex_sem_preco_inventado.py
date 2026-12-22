"""Revisão do Miqueias na issue #9 (22/12/2026).

1. main_dol.py: com o MT5 fechado, o WDO não pode seguir com um preço inventado (5200,0). Sai com 3 e não calcula.
2. scheduled_runner.py (Windows): desde o d1_price, o passo do WIN também sai com 3 quando o preço está velho;
   o agendador precisa tentar de novo nos dois passos, não só no WDO.
"""
import pandas as pd
import pytest

from gex.engine import main_dol, scheduled_runner


def test_wdo_sem_mt5_sai_com_3_e_nao_calcula(monkeypatch):
    monkeypatch.setattr(main_dol, "get_b3_dol_options_data", lambda: pd.DataFrame())
    monkeypatch.setattr(main_dol, "get_wdo_price", lambda *a, **k: (None, None, {}))
    calculou = []
    monkeypatch.setattr(main_dol, "save_walls_to_json", lambda *a, **k: calculou.append(1), raising=False)
    with pytest.raises(SystemExit) as exc:
        main_dol.run_dol_gex_pipeline()
    assert exc.value.code == 3
    assert not calculou


def test_main_dol_nao_tem_mais_o_preco_inventado():
    src = open(main_dol.__file__, encoding="utf-8").read()
    assert "5200.0" not in src


@pytest.mark.parametrize("mod", ["gex.engine.main", "gex.engine.main_dol"])
def test_agendador_tenta_de_novo_no_win_e_no_wdo(mod):
    assert scheduled_runner.retry_codes_for(mod) == (3,)


def test_agendador_nao_repete_os_outros_passos():
    assert scheduled_runner.retry_codes_for("gex.engine.main_us") == ()
