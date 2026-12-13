"""
Auditoria Anti-Overfitting de Vizinhanca e Trades Bloqueados:
  - TR1/SMA(50/100) e TR1/ATR14 (pico de volatilidade na barra b1 / noticia)
  - WDO BW50/SMA(100/200/500) (largura NWE50 relativa no WDO)
  - Gap de Abertura (WIN, WDO, SmartGrids apenas)
  - Combinacoes parcimoniosas (sem data-mining)
"""
import os
import sys
import numpy as np
import pandas as pd

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from research.gap_vol_filters.run_gap_vol_study import (
    build_asset_features,
    attach_features_to_trades,
    eval_subset,
    eval_with_m1_stop,
    B3_DIR,
)
from research.stop_diario.data_loader import load_portfolio_trades, load_m1_bars, PORTFOLIO_PRESETS


def main():
    codes = PORTFOLIO_PRESETS["top_10"]["robots"]
    raw_trades = load_portfolio_trades(codes, htm_dir=B3_DIR)
    all_dates = sorted({t["date"] for t in raw_trades})
    win_d, win_m5 = build_asset_features("WIN")
    wdo_d, wdo_m5 = build_asset_features("WDO")
    trades = attach_features_to_trades(raw_trades, win_d, win_m5, wdo_d, wdo_m5)
    win_m1, wdo_m1 = load_m1_bars()

    for t in trades:
        t["tr1_atr14"] = (
            t["tr"] / t["atr14"]
            if (pd.notna(t["tr"]) and pd.notna(t["atr14"]) and t["atr14"] > 0)
            else np.nan
        )

    tests = [
        ("BASELINE (Sem filtro)", lambda t: True),
        # 1. TR1 / SMA50 neighborhood
        ("BOTH TR1/SMA50 <= 1.75x", lambda t: not (pd.notna(t["tr1_ratio_50"]) and t["tr1_ratio_50"] > 1.75)),
        ("BOTH TR1/SMA50 <= 2.00x", lambda t: not (pd.notna(t["tr1_ratio_50"]) and t["tr1_ratio_50"] > 2.00)),
        ("BOTH TR1/SMA50 <= 2.25x", lambda t: not (pd.notna(t["tr1_ratio_50"]) and t["tr1_ratio_50"] > 2.25)),
        ("BOTH TR1/SMA50 <= 2.50x", lambda t: not (pd.notna(t["tr1_ratio_50"]) and t["tr1_ratio_50"] > 2.50)),
        ("BOTH TR1/SMA50 <= 3.00x", lambda t: not (pd.notna(t["tr1_ratio_50"]) and t["tr1_ratio_50"] > 3.00)),
        # 2. TR1 / SMA100 neighborhood
        ("BOTH TR1/SMA100 <= 2.00x", lambda t: not (pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.00)),
        ("BOTH TR1/SMA100 <= 2.25x", lambda t: not (pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.25)),
        ("BOTH TR1/SMA100 <= 2.50x", lambda t: not (pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.50)),
        ("BOTH TR1/SMA100 <= 2.75x", lambda t: not (pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.75)),
        ("BOTH TR1/SMA100 <= 3.00x", lambda t: not (pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 3.00)),
        # Split WIN vs WDO for TR1/SMA100 <= 2.50x
        ("WIN-only TR1/SMA100 <= 2.50x", lambda t: not (t["asset"] == "WIN" and pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.50)),
        ("WDO-only TR1/SMA100 <= 2.50x", lambda t: not (t["asset"] == "WDO" and pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.50)),
        # 3. TR1 / ATR14 (local spike)
        ("BOTH TR1/ATR14 <= 1.75x", lambda t: not (pd.notna(t["tr1_atr14"]) and t["tr1_atr14"] > 1.75)),
        ("BOTH TR1/ATR14 <= 2.00x", lambda t: not (pd.notna(t["tr1_atr14"]) and t["tr1_atr14"] > 2.00)),
        ("BOTH TR1/ATR14 <= 2.25x", lambda t: not (pd.notna(t["tr1_atr14"]) and t["tr1_atr14"] > 2.25)),
        ("BOTH TR1/ATR14 <= 2.50x", lambda t: not (pd.notna(t["tr1_atr14"]) and t["tr1_atr14"] > 2.50)),
        # 4. WDO BW50/SMA100 neighborhood
        ("WDO BW50/SMA100 <= 1.25x", lambda t: not (t["asset"] == "WDO" and pd.notna(t["bw50_ratio_100"]) and t["bw50_ratio_100"] > 1.25)),
        ("WDO BW50/SMA100 <= 1.30x", lambda t: not (t["asset"] == "WDO" and pd.notna(t["bw50_ratio_100"]) and t["bw50_ratio_100"] > 1.30)),
        ("WDO BW50/SMA100 <= 1.40x", lambda t: not (t["asset"] == "WDO" and pd.notna(t["bw50_ratio_100"]) and t["bw50_ratio_100"] > 1.40)),
        ("WDO BW50/SMA100 <= 1.50x", lambda t: not (t["asset"] == "WDO" and pd.notna(t["bw50_ratio_100"]) and t["bw50_ratio_100"] > 1.50)),
        ("WDO BW50/SMA100 <= 1.65x", lambda t: not (t["asset"] == "WDO" and pd.notna(t["bw50_ratio_100"]) and t["bw50_ratio_100"] > 1.65)),
        # 5. Gap on SmartGrids only & combos
        ("WIN_SG Gap <= 1.00%", lambda t: not (t["strat"] in {"EST-13", "EST-14", "EST-15"} and pd.notna(t["gap_pct"]) and t["gap_pct"] > 1.00)),
        ("COMBO: WIN TR1/SMA100<=2.5 + SG Gap<=1%", lambda t: (not (t["asset"] == "WIN" and pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.50)) and (not (t["strat"] in {"EST-13", "EST-14", "EST-15"} and pd.notna(t["gap_pct"]) and t["gap_pct"] > 1.00))),
        ("COMBO: TR1/SMA100<=2.5 + SG Gap<=1%", lambda t: (not (pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.50)) and (not (t["strat"] in {"EST-13", "EST-14", "EST-15"} and pd.notna(t["gap_pct"]) and t["gap_pct"] > 1.00))),
        ("COMBO: TR1/SMA100<=2.5 + WDO BW<=1.4", lambda t: (not (pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.50)) and (not (t["asset"] == "WDO" and pd.notna(t["bw50_ratio_100"]) and t["bw50_ratio_100"] > 1.40))),
        ("COMBO: TR1/SMA100<=2.5 + WDO ATR<=1.75", lambda t: (not (pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.50)) and (not (t["asset"] == "WDO" and pd.notna(t["atr14_ratio_100"]) and t["atr14_ratio_100"] > 1.75))),
    ]

    print("=== AUDITORIA DE VIZINHANCA ANTI-OVERFITTING (COM STOP G950/W400/D0 + SEM STOP) ===")
    print(f"{'Filtro':<39} | {'Cut%':>4} | {'Net950':>7} | {'DD950':>5} | {'R/DD950':>7} | {'Shrp':>4} | {'IS':>6} | {'OOS':>6} | {'OOSNet':>6} | {'H1':>5} | {'Stop':>4} | {'Mo':>5} | {'NS_RDD':>6}")
    for lbl, fn in tests:
        kept = [t for t in trades if fn(t)]
        ns = eval_subset(kept, all_dates)
        ms = eval_with_m1_stop(kept, win_m1, wdo_m1, all_dates, 950.0, 400.0, 0.0)
        cut = 100.0 * (1.0 - len(kept) / len(trades))
        print(
            f"{lbl:<39} | {cut:>4.1f} | {ms['net']:>7.0f} | {ms['dd']:>5.0f} | "
            f"{ms['ret_dd']:>6.2f}x | {ms['sharpe']:>4.2f} | {ms['is_rdd']:>5.2f}x | "
            f"{ms['oos_rdd']:>5.2f}x | {ms['oos_net']:>6.0f} | {ms['h1_rdd']:>4.2f}x | "
            f"{ms['stopped']:>3}d | {ms['pos_mo']:>5} | {ns['ret_dd']:>5.2f}x"
        )

    for nm, cond in [
        ("WIN TR1/SMA100 > 2.50x", lambda t: t["asset"] == "WIN" and pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.50),
        ("WIN TR1/SMA100 > 2.25x", lambda t: t["asset"] == "WIN" and pd.notna(t["tr1_ratio_100"]) and t["tr1_ratio_100"] > 2.25),
        ("WIN_SG Gap > 1.00%", lambda t: t["strat"] in {"EST-13", "EST-14", "EST-15"} and pd.notna(t["gap_pct"]) and t["gap_pct"] > 1.00),
        ("WIN_SG Gap > 1.25%", lambda t: t["strat"] in {"EST-13", "EST-14", "EST-15"} and pd.notna(t["gap_pct"]) and t["gap_pct"] > 1.25),
        ("WDO ATR14/SMA100 > 1.75x", lambda t: t["asset"] == "WDO" and pd.notna(t["atr14_ratio_100"]) and t["atr14_ratio_100"] > 1.75),
        ("WDO Gap > 30pt", lambda t: t["asset"] == "WDO" and pd.notna(t["gap_pts"]) and t["gap_pts"] > 30.0),
    ]:
        blk = [t for t in trades if cond(t)]
        print(f"\n=== TRADES BLOQUEADOS POR {nm} ===")
        for slbl, sub in [
            ("TOTAL", blk),
            ("IS (Jan-Jul)", [t for t in blk if t["date"] < "2026-08-01"]),
            ("OOS (Ago-Nov)", [t for t in blk if t["date"] >= "2026-08-01"]),
            ("WIN", [t for t in blk if t["asset"] == "WIN"]),
            ("WDO", [t for t in blk if t["asset"] == "WDO"]),
        ]:
            p = sum(t["pnl"] for t in sub)
            wr = 100.0 * sum(1 for t in sub if t["pnl"] > 0) / max(1, len(sub))
            print(f"  {slbl:<15}: n={len(sub):>3} | PnL={p:>+7.0f} | Avg={p/max(1,len(sub)):>+6.1f} | WR={wr:4.1f}%")


if __name__ == "__main__":
    main()
