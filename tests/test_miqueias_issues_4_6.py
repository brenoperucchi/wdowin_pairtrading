"""Regressões das issues #4 e #6 do Miqueias (abertas em 18/12/2026 sobre o merge da feature/marketing-admin).

#4: o publicador do Firebase importava `_attach_precomputed_divs`, removida do cloud_publisher; o import falhava calado
    e os snapshots saíam sem `caminho_a.ops_ledger` (o painel do espelho levava 403 em /api/compass/operacoes).
#6: o merge perdeu as três chamadas de `build_confluence_narrator` no motor de fluxo, e a rota de operações rodava o
    replay dentro do event loop.
"""
from __future__ import annotations

import os
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _import_firebase_publisher(monkeypatch):
    fake = types.ModuleType("firebase_admin")
    fake.credentials = types.ModuleType("firebase_admin.credentials")
    fake.db = types.ModuleType("firebase_admin.db")
    monkeypatch.setitem(sys.modules, "firebase_admin", fake)
    monkeypatch.setitem(sys.modules, "firebase_admin.credentials", fake.credentials)
    monkeypatch.setitem(sys.modules, "firebase_admin.db", fake.db)
    monkeypatch.delitem(sys.modules, "scripts.firebase_publisher", raising=False)
    import scripts.firebase_publisher as fp
    return fp


def test_firebase_publisher_attaches_ops_ledger(monkeypatch):
    import pytest
    pytest.importorskip("httpx")  # o cloud_publisher precisa dele; o python do sistema não tem
    fp = _import_firebase_publisher(monkeypatch)
    assert fp.OpsLedger is not None and fp._attach_ops_ledger is not None and fp._ops_ledger_views is not None
    assert "_attach_precomputed_divs" not in (ROOT / "scripts" / "firebase_publisher.py").read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as d:
        monkeypatch.setattr(fp, "FIREBASE_OPS_LEDGER_DIR", d)
        monkeypatch.setattr(fp, "_OPS_LEDGER", None)
        monkeypatch.setattr(fp, "_ops_ledger_views", lambda ledger, data: {"WIN": {"exits": {}, "dir": ledger.dir}})
        data = {"WIN": {"caminho_a": {}}, "WDO": {"caminho_a": {}}}
        assert fp._attach_ops(data) is True
        assert data["WIN"]["caminho_a"]["ops_ledger"]["dir"] == d
        assert "ops_ledger" not in data["WDO"]["caminho_a"]


def test_firebase_mirror_answers_operacoes_without_403():
    src = (ROOT / "regime-dashboard" / "src" / "utils" / "firebaseMirror.js").read_text(encoding="utf-8")
    i_ops = src.find('pathname === "/api/compass/operacoes"')
    i_403 = src.find("Espelho Firebase somente-leitura.")
    assert 0 <= i_ops < i_403


def test_flow_engine_builds_confluence_narrator_in_three_paths():
    src = (ROOT / "core" / "profit_mt5_flow_engine.py").read_text(encoding="utf-8")
    assert src.count("build_confluence_narrator(") == 3
    assert 'cached_snap["confluence_narrator"]' in src
    assert 'snap["confluence_narrator"]' in src
    assert 'self._cached_payload["confluence_narrator"]' in src


def test_operacoes_route_runs_replay_off_the_event_loop():
    src = (ROOT / "server.py").read_text(encoding="utf-8")
    start = src.index('@app.post("/api/compass/operacoes")')
    body = src[start:start + 1200]
    assert "asyncio.to_thread(replay_from_request" in body
