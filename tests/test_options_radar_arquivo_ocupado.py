"""Radar Opções: no Windows/Wine, trocar um arquivo que o outro processo está lendo dá "Access denied". No ks4 isso
interrompia a rodada do worker no meio (13 vezes de 18 a 26/12/2026) e deixava temporários na pasta."""
import json
import os
import threading
import types

import pytest

pytest.importorskip("httpx")

from scripts import cloud_publisher, options_radar_worker as worker  # noqa: E402


@pytest.fixture
def busy(monkeypatch):
    """Faz os próximos `left` os.replace falharem, como quando o outro processo está com o arquivo aberto."""
    state = types.SimpleNamespace(left=0, calls=0)
    real = os.replace

    def replace(src, dst):
        state.calls += 1
        if state.left > 0:
            state.left -= 1
            raise PermissionError(13, "Access denied")
        real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr("time.sleep", lambda s: None)
    return state


def _worker(tmp_path):
    w = worker.RadarWorker.__new__(worker.RadarWorker)
    w.bundle_path = str(tmp_path / "bundle.json")
    w.state_lock = threading.Lock()
    w.bundle = {"analyze": {}, "quotes": {}}
    w.unsaved = False
    return w


def test_worker_waits_for_the_reader(tmp_path, busy):
    busy.left = 3
    _worker(tmp_path).save()
    assert json.loads((tmp_path / "bundle.json").read_text())["quotes"] == {}
    assert os.listdir(tmp_path) == ["bundle.json"]


def test_worker_keeps_going_and_saves_later(tmp_path, busy):
    w = _worker(tmp_path)
    busy.left = 10_000
    w.save()  # não pode derrubar a rodada
    assert w.unsaved and os.listdir(tmp_path) == []
    busy.left = 0
    w.save()
    assert not w.unsaved and os.listdir(tmp_path) == ["bundle.json"]


def _publisher(tmp_path, monkeypatch, answers):
    monkeypatch.setattr(cloud_publisher, "OPTIONS_RADAR_DIR", str(tmp_path))
    p = cloud_publisher.CloudPublisher.__new__(cloud_publisher.CloudPublisher)
    p._radar_req_ts, p._radar_reqs = float("-inf"), None
    p.hmac_secret, p.producer_id, p.role, p.cloud_url = "x" * 32, "t", "primary", "http://site"
    p._cloud = types.SimpleNamespace(get=lambda *a, **k: types.SimpleNamespace(
        status_code=200, json=lambda: {"requests": answers.pop(0)}))
    return p


def test_publisher_writes_requests_only_when_they_change(tmp_path, monkeypatch, busy):
    one = [{"kind": "analyze", "symbol": "PETR4", "ts": 1}]
    p = _publisher(tmp_path, monkeypatch, [[], [], one, one, []])
    writes = []
    for _ in range(5):
        p.relay_options_radar_requests(every_s=0)
        writes.append(busy.calls)
    assert writes == [1, 1, 2, 2, 3]
    assert json.loads((tmp_path / "requests.json").read_text()) == []


def test_publisher_tries_again_after_a_busy_file(tmp_path, monkeypatch, busy):
    one = [{"kind": "analyze", "symbol": "PETR4", "ts": 1}]
    p = _publisher(tmp_path, monkeypatch, [one, one])
    busy.left = 10_000
    p.relay_options_radar_requests(every_s=0)
    assert os.listdir(tmp_path) == []
    busy.left = 0
    p.relay_options_radar_requests(every_s=0)
    assert json.loads((tmp_path / "requests.json").read_text()) == one
