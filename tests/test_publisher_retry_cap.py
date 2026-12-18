"""A espera do publicador depois de erros não passa de 10 s (a demo só aceita sinal com até 90 s)."""
import importlib.util
import os
import pytest

pytest.importorskip("httpx")
_spec = importlib.util.spec_from_file_location(
    "cloud_publisher", os.path.join(os.path.dirname(__file__), "..", "scripts", "cloud_publisher.py"))
cp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cp)


def test_sem_erro_usa_o_intervalo_normal():
    assert cp._retry_interval(2.5, 0) == 2.5


def test_erros_seguidos_dobram_mas_param_em_10s():
    assert cp._retry_interval(2.5, 1) == 5.0
    assert cp._retry_interval(2.5, 2) == 10.0
    assert cp._retry_interval(2.5, 7) == 10.0
    assert cp._retry_interval(2.5, 50) == 10.0
