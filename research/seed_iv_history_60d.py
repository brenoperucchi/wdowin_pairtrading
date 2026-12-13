# -*- coding: utf-8 -*-
"""
research/seed_iv_history_60d.py
================================
Extrai os últimos 60 registros cronológicos de `atm_iv` (DTE_15 / DTE_21)
de `data/reports/bt_battery_4y_trades.pkl` para cada um dos 10 ativos B3
e salva em `data/b3_iv_history_60d.json` para alimentar o cálculo de IV Rank 60d ao vivo.
"""

import json
import os
import sys
import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRADES_PKL = os.path.join(PROJECT_ROOT, "data", "reports", "bt_battery_4y_trades.pkl")
OUT_JSON = os.path.join(PROJECT_ROOT, "data", "b3_iv_history_60d.json")


def main():
    df = pd.read_pickle(TRADES_PKL)
    sub = df[df["dte_bucket"].isin(["DTE_15", "DTE_21"]) & (df["atm_iv"] > 0)].copy()
    sub = sub.sort_values(["symbol", "entry_date"])

    out = {}
    for sym, grp in sub.groupby("symbol"):
        daily = grp.groupby("entry_date", as_index=False)["atm_iv"].median().sort_values("entry_date")
        tail60 = daily.tail(60)
        out[sym] = [
            {"date": str(r.entry_date), "iv": round(float(r.atm_iv), 2)}
            for r in tail60.itertuples(index=False)
        ]
        print(f"{sym:6s}: {len(out[sym])} obs (last={out[sym][-1]})")

    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("Saved:", OUT_JSON)


if __name__ == "__main__":
    main()
