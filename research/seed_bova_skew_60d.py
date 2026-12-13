# -*- coding: utf-8 -*-
"""
research/seed_bova_skew_60d.py
==============================
Extrai o histórico causal recente (últimas 60 observações) do Skew 5% de BOVA11
(`IV_Put_95% - IV_Call_105%`) a partir de `BOVA11_spot_4y.pkl` e `BOVA11_opts_4y.pkl`
e grava em `data/b3_bova_skew_history_60d.json` para alimentar `skew_pct60` ao vivo.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date

import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.b3_options_strategy_radar import (
    TRADING_DAYS_YEAR,
    business_days_between,
    implied_vol_bs,
)

BATTERY_DIR = os.path.join(PROJECT_ROOT, "data", "cotahist", "battery_4y")
OUT_JSON = os.path.join(PROJECT_ROOT, "data", "b3_bova_skew_history_60d.json")


def main():
    sp_df = pd.read_pickle(os.path.join(BATTERY_DIR, "BOVA11_spot_4y.pkl")).sort_values("date").tail(90).reset_index(drop=True)
    op_df = pd.read_pickle(os.path.join(BATTERY_DIR, "BOVA11_opts_4y.pkl"))
    min_d = sp_df["date"].iloc[0]
    op_df = op_df[op_df["date"] >= min_d]
    opts_by_date = {str(d): g for d, g in op_df.groupby("date", sort=False)}

    records: list[dict] = []
    for row in sp_df.itertuples(index=False):
        d_str = str(row.date)
        spot = float(row.close)
        day_opt = opts_by_date.get(d_str)
        if day_opt is None or day_opt.empty or spot <= 0:
            continue

        liq = day_opt[
            (day_opt["close"] > 0.0)
            & ((day_opt["qty"] >= 500) | (day_opt["totneg"] >= 2))
            & ((day_opt["strike"] - spot).abs() / spot <= 0.25)
        ]
        if liq.empty:
            continue

        d_dt = date.fromisoformat(d_str)
        exps = sorted(liq["expiry"].astype(str).unique().tolist())
        cands = []
        for ex in exps:
            bd = business_days_between(d_dt, date.fromisoformat(ex))
            if 10 <= bd <= 45:
                cands.append((abs(bd - 21), bd, ex))
        if not cands:
            for ex in exps:
                bd = business_days_between(d_dt, date.fromisoformat(ex))
                if 5 <= bd <= 60:
                    cands.append((abs(bd - 21), bd, ex))
        if not cands:
            continue

        cands.sort()
        _, bdays, chosen_exp = cands[0]
        t_yr = max(bdays, 1) / TRADING_DAYS_YEAR
        sub_e = liq[liq["expiry"] == chosen_exp]
        puts = sub_e[(sub_e["typ"] == "PE") & (sub_e["strike"] <= spot * 1.005)]
        calls = sub_e[(sub_e["typ"] == "CE") & (sub_e["strike"] >= spot * 0.995)]
        if puts.empty or calls.empty:
            continue

        p_o = puts.loc[(puts["strike"] - spot * 0.95).abs().idxmin()]
        c_o = calls.loc[(calls["strike"] - spot * 1.05).abs().idxmin()]
        iv_po = implied_vol_bs(float(p_o["close"]), spot, float(p_o["strike"]), t_yr, False)
        iv_co = implied_vol_bs(float(c_o["close"]), spot, float(c_o["strike"]), t_yr, True)
        if 3.0 <= iv_po <= 150.0 and 3.0 <= iv_co <= 150.0:
            records.append({"date": d_str, "skew": round(float(iv_po - iv_co), 2)})

    tail60 = records[-60:]
    payload = {"BOVA11": tail60}
    os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print(f"BOVA11 Skew seed: {len(tail60)} obs salvas em {OUT_JSON} (last={tail60[-1] if tail60 else None})")


if __name__ == "__main__":
    main()
