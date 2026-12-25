# -*- coding: utf-8 -*-
"""
Grava uma linha por pregão e ativo com o Gamma Flip publicado (v1) e o recalculado (v2)
em `gex/data/gamma_flip_v2_history.csv`, para o backtest comparativo.

Somente histórico: os robôs não leem este arquivo e nada do que eles leem é alterado.
Rodar de novo no mesmo dia substitui as linhas daquele pregão.

Uso: python -m gex.engine.gex_v2_daily_log
"""
from __future__ import annotations

import csv
import os
import sys
from typing import Dict, List

from gex.engine.gex_v2_calculator import _GEX_DATA_DIR, build_gex_v2_comparison_payload

HISTORY_PATH = os.path.join(_GEX_DATA_DIR, "gamma_flip_v2_history.csv")
FIELDS = [
    "session_date", "asset", "ref_oi_date", "front_expiry", "spot",
    "gamma_flip_v1", "gamma_flip_v2", "gamma_flip_v2_45d", "flip_diff_pts",
    "regime_v1", "regime_v2", "du_b3", "iv_v2_pct", "mt5_connected", "generated_at",
]


def rows_from_payload(payload: dict) -> List[Dict[str, object]]:
    rows = []
    for asset, spot_key in (("WIN", "spot_win"), ("WDO", "spot_wdo")):
        res = payload.get(asset) or {}
        v1, v2 = res.get("v1") or {}, res.get("v2") or {}
        if not res.get("ok") or v2.get("gamma_flip") is None:
            continue
        rows.append({
            "session_date": payload.get("session_date"),
            "asset": asset,
            "ref_oi_date": payload.get("ref_oi_date"),
            "front_expiry": res.get("front_expiry") or res.get("front_expiry_v2"),
            "spot": res.get(spot_key),
            "gamma_flip_v1": v1.get("gamma_flip"),
            "gamma_flip_v2": v2.get("gamma_flip"),
            "gamma_flip_v2_45d": v2.get("gamma_flip_45d"),
            "flip_diff_pts": v2.get("flip_diff_pts"),
            "regime_v1": v1.get("regime"),
            "regime_v2": v2.get("regime"),
            "du_b3": v2.get("du_b3"),
            "iv_v2_pct": v2.get("iv_pct"),
            "mt5_connected": payload.get("mt5_connected"),
            "generated_at": payload.get("generated_at"),
        })
    return rows


def upsert_rows(new_rows: List[Dict[str, object]], path: str = HISTORY_PATH) -> int:
    """Junta as linhas novas ao histórico (chave: pregão + ativo) e devolve o total gravado."""
    merged: Dict[tuple, dict] = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f, delimiter=";"):
                merged[(r["session_date"], r["asset"])] = r
    for r in new_rows:
        merged[(str(r["session_date"]), str(r["asset"]))] = r
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, delimiter=";", extrasaction="ignore")
        w.writeheader()
        for key in sorted(merged):
            w.writerow({k: ("" if merged[key].get(k) is None else merged[key].get(k)) for k in FIELDS})
    os.replace(tmp, path)
    return len(merged)


def main() -> int:
    payload = build_gex_v2_comparison_payload(force=True)
    if not payload.get("ok"):
        print(f"[GEX v2] Não gravado: {payload.get('error')}")
        return 1
    rows = rows_from_payload(payload)
    if not rows:
        print("[GEX v2] Não gravado: nenhum Flip v2 calculado.")
        return 1
    total = upsert_rows(rows)
    for r in rows:
        print(f"[GEX v2] {r['session_date']} {r['asset']}: v1={r['gamma_flip_v1']} v2={r['gamma_flip_v2']} dif={r['flip_diff_pts']}")
    print(f"[GEX v2] Histórico com {total} linhas em {os.path.basename(HISTORY_PATH)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
