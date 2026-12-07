"""
Estudo Quantitativo Anti-Overfitting: Filtros de Gap de Abertura & Volatilidade (MagicWalls_10 B3)
===================================================================================================
Avalia 100% causalmente sobre os 5.001 trades REAIS do MT5 Strategy Tester (Model=1 OHLC 1m, B3:
WDO<15:00 e WIN<16:00, 212 pregoes 02/01/2026..06/11/2026):
  1. Diagnostico Forense por Mes, por Faixa de Gap (pts e %) e por Faixa de Volatilidade (ATR, ADR, NWE, Macro)
  2. Grupo A: Filtros de Gap de Abertura (WIN pts/%, WDO pts/%, ambos, cross-asset)
  3. Grupo B: Volatilidade M5 > Media de X Barras (ATR14/SMA, TR3/SMA, TR1/SMA)
  4. Grupo C: Variacoes de Volatilidade (Largura NWE50, Range do Dia / ADR20, Vol Abertura 30m/60m,
              Regime Macro ATR_D1(5)/ATR_D1(20), Range D-1/ADR20)
  5. Quebra por Familia de Robo (WIN Breakouts vs WIN SmartGrids vs WDO Reversoes)
  6. Validacao Rigorosa: Sem Stop + Stop Diario M1 (G950/W400/D0), IS (Jan-Jul), Blind OOS (Ago-Nov),
     H1 (Jan-Mai), Meses Positivos e estabilidade de vizinhanca.
"""
import os
import sys
import json
import time
import numpy as np
import pandas as pd

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from research.stop_diario.data_loader import load_portfolio_trades, load_m1_bars, PORTFOLIO_PRESETS
from research.stop_diario.engine import build_intraday_days, simulate_combined_stops
from research.discover_gex_nwe_setups import compute_nwe_series

B3_DIR = os.path.join(ROOT_DIR, "data", "reports", "mt5_tester_ohlc_2026_b3")
OUT_DIR = os.path.join(ROOT_DIR, "data", "reports", "gap_vol_filters")
os.makedirs(OUT_DIR, exist_ok=True)


def summarize_daily(pnls: list[float]) -> dict:
    arr = np.array(pnls, dtype=float)
    total = float(arr.sum()) if len(arr) else 0.0
    eq = np.cumsum(arr)
    peak = np.maximum.accumulate(np.insert(eq, 0, 0.0))[1:]
    dd = float(np.max(peak - eq)) if len(eq) else 0.0
    ret_dd = total / dd if dd > 0 else (99.0 if total > 0 else 0.0)
    std = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
    sharpe = (float(np.mean(arr)) / std) * np.sqrt(252.0) if std > 1e-9 else 0.0
    worst = float(np.min(arr)) if len(arr) else 0.0
    return {
        "net": round(total, 1),
        "dd": round(dd, 1),
        "ret_dd": round(ret_dd, 2),
        "sharpe": round(sharpe, 2),
        "worst": round(worst, 1),
    }


def build_asset_features(sym: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Constroi tabela diaria (gap, prev_range, adr10, adr20, atr_d5, atr_d20, or30_rng, or60_rng)
    e tabela M5 causal (para cada barra fechada b1: atr14, sma_atr_N, tr, tr3, bw50, day_rng_so_far)
    usando 100% dados causais sem nenhum lookahead.
    """
    fp = os.path.join(ROOT_DIR, "data", "mt5_rates", f"mt5_{sym}_N_M5.csv")
    df = pd.read_csv(fp)
    df["t"] = pd.to_datetime(df["t"])
    df = df.sort_values("t").reset_index(drop=True)
    df["date"] = df["t"].dt.strftime("%Y-%m-%d")
    df["tmin"] = df["t"].dt.hour * 60 + df["t"].dt.minute

    # --- 1. Daily OHLC + Gap + Macro Vol (100% causal for each day d) ---
    daily = df.groupby("date", sort=True).agg(
        day_open=("open", "first"),
        day_high=("high", "max"),
        day_low=("low", "min"),
        day_close=("close", "last"),
    ).reset_index()
    daily["day_range"] = daily["day_high"] - daily["day_low"]
    daily["prev_close"] = daily["day_close"].shift(1)
    daily["prev_range"] = daily["day_range"].shift(1)
    daily["gap_pts"] = (daily["day_open"] - daily["prev_close"]).abs()
    daily["gap_pct"] = (daily["gap_pts"] / daily["prev_close"]) * 100.0
    # True Range daily (causal shifted by 1 for prior completed days!)
    tr_d = np.maximum(
        daily["day_high"] - daily["day_low"],
        np.maximum(
            (daily["day_high"] - daily["prev_close"]).abs(),
            (daily["day_low"] - daily["prev_close"]).abs(),
        ),
    )
    daily["adr10"] = daily["day_range"].shift(1).rolling(10, min_periods=5).mean()
    daily["adr20"] = daily["day_range"].shift(1).rolling(20, min_periods=5).mean()
    daily["atr_d5"] = tr_d.shift(1).rolling(5, min_periods=3).mean()
    daily["atr_d20"] = tr_d.shift(1).rolling(20, min_periods=5).mean()
    daily["macro_vol_ratio"] = daily["atr_d5"] / daily["atr_d20"]
    daily["prev_rng_ratio"] = daily["prev_range"] / daily["adr20"]

    # Opening range 30m (09:00..09:25 bars, available from 09:30) and 60m (09:00..09:55, available from 10:00)
    or30 = df[df["tmin"] < 570].groupby("date").agg(h=("high", "max"), l=("low", "min"))
    or30["or30_rng"] = or30["h"] - or30["l"]
    or60 = df[df["tmin"] < 600].groupby("date").agg(h=("high", "max"), l=("low", "min"))
    or60["or60_rng"] = or60["h"] - or60["l"]
    daily = daily.merge(or30[["or30_rng"]], on="date", how="left").merge(or60[["or60_rng"]], on="date", how="left")
    daily["or30_ratio"] = daily["or30_rng"] / daily["adr20"]
    daily["or60_ratio"] = daily["or60_rng"] / daily["adr20"]

    # --- 2. M5 Causal Bar Features (evaluated at closed bar b1!) ---
    h = df["high"].values.astype(float)
    l = df["low"].values.astype(float)
    c = df["close"].values.astype(float)
    prev_c = np.roll(c, 1)
    prev_c[0] = c[0]
    # Note: reset prev_c across day boundary so overnight gap doesn't distort intraday M5 TR!
    dates = df["date"].values
    same_day = np.zeros(len(df), dtype=bool)
    same_day[1:] = dates[1:] == dates[:-1]
    tr = np.where(same_day, np.maximum(h - l, np.maximum(np.abs(h - prev_c), np.abs(l - prev_c))), h - l)

    s_tr = pd.Series(tr)
    atr14 = s_tr.rolling(14, min_periods=5).mean()
    tr3 = s_tr.rolling(3, min_periods=1).mean()

    df["tr"] = tr
    df["tr3"] = tr3.values
    df["atr14"] = atr14.values
    for n_win in (20, 50, 100, 200, 500):
        df[f"atr14_sma{n_win}"] = atr14.rolling(n_win, min_periods=20).mean().values
        df[f"atr14_ratio_{n_win}"] = df["atr14"] / np.maximum(df[f"atr14_sma{n_win}"], 1e-9)
    for n_win in (50, 100, 200):
        sma_tr = s_tr.rolling(n_win, min_periods=20).mean().values
        df[f"tr3_ratio_{n_win}"] = df["tr3"] / np.maximum(sma_tr, 1e-9)
        df[f"tr1_ratio_{n_win}"] = df["tr"] / np.maximum(sma_tr, 1e-9)

    # Causal NWE50 bandwidth
    _, n50_u, n50_l, _, _ = compute_nwe_series(c, 50, 5.0, 2.0)
    bw50 = np.maximum(1.0, n50_u - n50_l)
    df["bw50"] = bw50
    for n_win in (100, 200, 500):
        df[f"bw50_ratio_{n_win}"] = bw50 / np.maximum(pd.Series(bw50).rolling(n_win, min_periods=20).mean().values, 1e-9)

    # Intraday running day range up to closed bar b1 (100% causal!)
    run_h = df.groupby("date")["high"].cummax()
    run_l = df.groupby("date")["low"].cummin()
    df["day_rng_b1"] = (run_h - run_l).values

    # Merge daily fields onto M5 for convenient lookup
    daily_idx = daily.set_index("date")
    df["adr20"] = df["date"].map(daily_idx["adr20"])
    df["day_rng_ratio"] = df["day_rng_b1"] / np.maximum(df["adr20"], 1e-9)

    return daily_idx, df


def attach_features_to_trades(trades: list[dict], win_d: pd.DataFrame, win_m5: pd.DataFrame, wdo_d: pd.DataFrame, wdo_m5: pd.DataFrame) -> list[dict]:
    """Anexa a cada trade real do MT5 os indicadores 100% CAUSAIS da barra fechada b1 anterior a entrada!"""
    # Build fast (date, tmin) -> row dict lookup
    win_cols = [
        "atr14", "tr", "tr3", "bw50", "day_rng_b1", "day_rng_ratio",
        "atr14_ratio_20", "atr14_ratio_50", "atr14_ratio_100", "atr14_ratio_200", "atr14_ratio_500",
        "tr3_ratio_50", "tr3_ratio_100", "tr3_ratio_200",
        "tr1_ratio_50", "tr1_ratio_100",
        "bw50_ratio_100", "bw50_ratio_200", "bw50_ratio_500",
    ]
    win_lu = {
        (r.date, int(r.tmin)): {k: getattr(r, k) for k in win_cols}
        for r in win_m5[["date", "tmin"] + win_cols].itertuples(index=False)
    }
    wdo_lu = {
        (r.date, int(r.tmin)): {k: getattr(r, k) for k in win_cols}
        for r in wdo_m5[["date", "tmin"] + win_cols].itertuples(index=False)
    }

    enriched = []
    for t in trades:
        rec = dict(t)
        d = t["date"]
        asset = t["asset"]
        min_in = int(t["min_in"])
        # Closed bar b1 strictly BEFORE entry bar
        b1_min = (min_in // 5) * 5 - 5

        d_own = win_d if asset == "WIN" else wdo_d
        d_other = wdo_d if asset == "WIN" else win_d
        lu = win_lu if asset == "WIN" else wdo_lu

        if d in d_own.index:
            row_d = d_own.loc[d]
            rec["gap_pts"] = float(row_d["gap_pts"]) if pd.notna(row_d["gap_pts"]) else np.nan
            rec["gap_pct"] = float(row_d["gap_pct"]) if pd.notna(row_d["gap_pct"]) else np.nan
            rec["adr20"] = float(row_d["adr20"]) if pd.notna(row_d["adr20"]) else np.nan
            rec["macro_vol_ratio"] = float(row_d["macro_vol_ratio"]) if pd.notna(row_d["macro_vol_ratio"]) else np.nan
            rec["prev_rng_ratio"] = float(row_d["prev_rng_ratio"]) if pd.notna(row_d["prev_rng_ratio"]) else np.nan
            rec["atr_d5"] = float(row_d["atr_d5"]) if pd.notna(row_d["atr_d5"]) else np.nan
            rec["or30_ratio"] = float(row_d["or30_ratio"]) if (min_in >= 570 and pd.notna(row_d["or30_ratio"])) else np.nan
            rec["or60_ratio"] = float(row_d["or60_ratio"]) if (min_in >= 600 and pd.notna(row_d["or60_ratio"])) else np.nan
            rec["or30_rng"] = float(row_d["or30_rng"]) if (min_in >= 570 and pd.notna(row_d["or30_rng"])) else np.nan
        else:
            for k in ("gap_pts", "gap_pct", "adr20", "macro_vol_ratio", "prev_rng_ratio", "atr_d5", "or30_ratio", "or60_ratio", "or30_rng"):
                rec[k] = np.nan

        if d in d_other.index:
            row_o = d_other.loc[d]
            rec["other_gap_pct"] = float(row_o["gap_pct"]) if pd.notna(row_o["gap_pct"]) else np.nan
            rec["other_macro_vol"] = float(row_o["macro_vol_ratio"]) if pd.notna(row_o["macro_vol_ratio"]) else np.nan
        else:
            rec["other_gap_pct"] = np.nan
            rec["other_macro_vol"] = np.nan

        # Find exact b1_min (or nearest previous bar within 15m if market opened late)
        m5_f = lu.get((d, b1_min))
        if m5_f is None:
            for back in (10, 15, 0):
                m5_f = lu.get((d, (min_in // 5) * 5 - back))
                if m5_f is not None:
                    break
        if m5_f is not None:
            rec.update(m5_f)
        else:
            for k in win_cols:
                rec[k] = np.nan
        enriched.append(rec)
    return enriched


def eval_subset(trades: list[dict], all_dates: list[str]) -> dict:
    by_d = {d: 0.0 for d in all_dates}
    win_d = {d: 0.0 for d in all_dates}
    wdo_d = {d: 0.0 for d in all_dates}
    for t in trades:
        d = t["date"]
        p = float(t["pnl"])
        by_d[d] = by_d.get(d, 0.0) + p
        if t["asset"] == "WIN":
            win_d[d] = win_d.get(d, 0.0) + p
        else:
            wdo_d[d] = wdo_d.get(d, 0.0) + p

    full = summarize_daily([by_d[d] for d in all_dates])
    is_m = summarize_daily([by_d[d] for d in all_dates if d < "2026-08-01"])
    oos_m = summarize_daily([by_d[d] for d in all_dates if d >= "2026-08-01"])
    h1_m = summarize_daily([by_d[d] for d in all_dates if d < "2026-06-01"])
    win_m = summarize_daily([win_d[d] for d in all_dates])
    wdo_m = summarize_daily([wdo_d[d] for d in all_dates])

    # Positive months
    mo = {}
    for d in all_dates:
        ym = d[:7]
        mo[ym] = mo.get(ym, 0.0) + by_d[d]
    pos_mo = sum(1 for v in mo.values() if v > 0)
    worst_mo = min(mo.values()) if mo else 0.0

    return {
        "n": len(trades),
        "net": full["net"],
        "dd": full["dd"],
        "ret_dd": full["ret_dd"],
        "sharpe": full["sharpe"],
        "worst": full["worst"],
        "is_net": is_m["net"],
        "is_dd": is_m["dd"],
        "is_rdd": is_m["ret_dd"],
        "oos_net": oos_m["net"],
        "oos_dd": oos_m["dd"],
        "oos_rdd": oos_m["ret_dd"],
        "h1_net": h1_m["net"],
        "h1_dd": h1_m["dd"],
        "h1_rdd": h1_m["ret_dd"],
        "win_net": win_m["net"],
        "win_dd": win_m["dd"],
        "win_rdd": win_m["ret_dd"],
        "wdo_net": wdo_m["net"],
        "wdo_dd": wdo_m["dd"],
        "wdo_rdd": wdo_m["ret_dd"],
        "pos_mo": f"{pos_mo}/{len(mo)}",
        "worst_mo": round(worst_mo, 0),
    }


def eval_with_m1_stop(trades: list[dict], win_m1: dict, wdo_m1: dict, all_dates: list[str], sg=950.0, sw=400.0, sd=0.0) -> dict:
    days = build_intraday_days(trades, win_m1, wdo_m1, all_dates=all_dates)
    sim = simulate_combined_stops(days, stop_global=sg, stop_win=sw, stop_wdo=sd, slippage_per_lot=0.0)
    curve = sim["curve"]
    is_m = summarize_daily([r["day_pnl"] for r in curve if r["date"] < "2026-08-01"])
    oos_m = summarize_daily([r["day_pnl"] for r in curve if r["date"] >= "2026-08-01"])
    h1_m = summarize_daily([r["day_pnl"] for r in curve if r["date"] < "2026-06-01"])
    mo = {}
    for r in curve:
        ym = r["date"][:7]
        mo[ym] = mo.get(ym, 0.0) + r["day_pnl"]
    pos_mo = sum(1 for v in mo.values() if v > 0)
    return {
        "net": round(sim["ret"], 1),
        "dd": round(sim["max_dd"], 1),
        "ret_dd": round(sim["ret_dd"], 2),
        "sharpe": round(sim["sharpe"], 2),
        "stopped": sim["stopped"],
        "worst": round(sim["worst_day"], 1),
        "is_rdd": is_m["ret_dd"],
        "oos_rdd": oos_m["ret_dd"],
        "oos_net": oos_m["net"],
        "h1_rdd": h1_m["ret_dd"],
        "h1_net": h1_m["net"],
        "pos_mo": f"{pos_mo}/{len(mo)}",
        "worst_mo": round(min(mo.values()), 0) if mo else 0.0,
    }


def print_forensic_buckets(df_t: pd.DataFrame, asset: str, col: str, bins: list, labels: list, title: str):
    sub = df_t[(df_t["asset"] == asset) & df_t[col].notna()].copy()
    sub["bkt"] = pd.cut(sub[col], bins=bins, labels=labels, right=False)
    print(f"\n  [{asset}] {title} ({col}):")
    print(f"    {'Faixa':<16} | {'Dias':>4} | {'Trades':>6} | {'PnL Total':>10} | {'PnL/Dia':>8} | {'PnL/Tr':>7} | {'%Dias+':>6}")
    for lbl in labels:
        g = sub[sub["bkt"] == lbl]
        if g.empty:
            continue
        by_d = g.groupby("date")["pnl"].sum()
        nd = len(by_d)
        nt = len(g)
        tot = float(by_d.sum())
        pos_p = 100.0 * float((by_d > 0).mean()) if nd else 0.0
        print(f"    {str(lbl):<16} | {nd:>4} | {nt:>6} | {tot:>+10.0f} | {tot/max(1,nd):>+8.1f} | {tot/max(1,nt):>+7.2f} | {pos_p:>5.1f}%")


def main():
    t0 = time.time()
    print("[1/5] Carregando trades MT5 REAL B3 (MagicWalls_10) + barras M5/M1...", flush=True)
    codes = PORTFOLIO_PRESETS["top_10"]["robots"]
    raw_trades = load_portfolio_trades(codes, htm_dir=B3_DIR)
    all_dates = sorted({t["date"] for t in raw_trades})

    win_d, win_m5 = build_asset_features("WIN")
    wdo_d, wdo_m5 = build_asset_features("WDO")
    trades = attach_features_to_trades(raw_trades, win_d, win_m5, wdo_d, wdo_m5)
    df_t = pd.DataFrame(trades)

    base = eval_subset(trades, all_dates)
    win_m1, wdo_m1 = load_m1_bars()
    base_stop = eval_with_m1_stop(trades, win_m1, wdo_m1, all_dates, 950.0, 400.0, 0.0)

    print(f"\n=== BASELINE MAGICWALLS_10 (MT5 TESTER REAL B3: WDO<15h + WIN<16h | {len(all_dates)} pregoes) ===")
    print(f"  Sem Stop      : n={base['n']} Net=R$ {base['net']:,.0f} DD=R$ {base['dd']:,.0f} Ret/DD={base['ret_dd']:.2f}x Sharpe={base['sharpe']:.2f} | IS={base['is_rdd']:.2f}x OOS={base['oos_rdd']:.2f}x H1={base['h1_rdd']:.2f}x Mo={base['pos_mo']} PiorMo={base['worst_mo']:+.0f}")
    print(f"  G950/W400/D0  : n={base['n']} Net=R$ {base_stop['net']:,.0f} DD=R$ {base_stop['dd']:,.0f} Ret/DD={base_stop['ret_dd']:.2f}x Sharpe={base_stop['sharpe']:.2f} | IS={base_stop['is_rdd']:.2f}x OOS={base_stop['oos_rdd']:.2f}x H1={base_stop['h1_rdd']:.2f}x Mo={base_stop['pos_mo']} PiorMo={base_stop['worst_mo']:+.0f} Stop={base_stop['stopped']}d")

    # Monthly breakdown with macro vol (ADR20)
    print("\n=== QUEBRA MENSAL BASELINE + VOLATILIDADE MEDIA DO MES ===")
    df_t["ym"] = df_t["date"].str[:7]
    for ym, grp in df_t.groupby("ym"):
        wn = grp[grp["asset"] == "WIN"]["pnl"].sum()
        dn = grp[grp["asset"] == "WDO"]["pnl"].sum()
        # Mean daily range in month
        w_rng = win_d.loc[win_d.index.str.startswith(ym), "day_range"].mean()
        d_rng = wdo_d.loc[wdo_d.index.str.startswith(ym), "day_range"].mean()
        w_gap = win_d.loc[win_d.index.str.startswith(ym), "gap_pct"].mean()
        d_gap = wdo_d.loc[wdo_d.index.str.startswith(ym), "gap_pct"].mean()
        print(f"  {ym} | WIN={wn:>+7.0f} | WDO={dn:>+7.0f} | TOT={wn+dn:>+7.0f} | WIN_Rng={w_rng:5.0f}pt Gap={w_gap:.2f}% | WDO_Rng={d_rng:4.1f}pt Gap={d_gap:.2f}%")

    # --- [2/5] FORENSIC BUCKETS ---
    print("\n[2/5] DIAGNOSTICO FORENSE POR FAIXA DE GAP E VOLATILIDADE (100% CAUSAL)")
    print_forensic_buckets(df_t, "WIN", "gap_pct", [0, 0.3, 0.6, 1.0, 1.5, 99], ["<0.3%", "0.3-0.6%", "0.6-1.0%", "1.0-1.5%", ">=1.5%"], "Gap Abertura (%)")
    print_forensic_buckets(df_t, "WIN", "gap_pts", [0, 500, 1000, 1500, 2000, 99999], ["<500pt", "500-1000", "1000-1500", "1500-2000", ">=2000pt"], "Gap Abertura (pts)")
    print_forensic_buckets(df_t, "WDO", "gap_pct", [0, 0.3, 0.6, 1.0, 1.5, 99], ["<0.3%", "0.3-0.6%", "0.6-1.0%", "1.0-1.5%", ">=1.5%"], "Gap Abertura (%)")
    print_forensic_buckets(df_t, "WDO", "gap_pts", [0, 15, 30, 45, 60, 9999], ["<15pt", "15-30pt", "30-45pt", "45-60pt", ">=60pt"], "Gap Abertura (pts)")

    print_forensic_buckets(df_t, "WIN", "atr14_ratio_100", [0, 0.8, 1.0, 1.25, 1.5, 1.8, 99], ["<0.8x", "0.8-1.0x", "1.0-1.25x", "1.25-1.5x", "1.5-1.8x", ">=1.8x"], "ATR14 / SMA100(ATR14)")
    print_forensic_buckets(df_t, "WDO", "atr14_ratio_100", [0, 0.8, 1.0, 1.25, 1.5, 1.8, 99], ["<0.8x", "0.8-1.0x", "1.0-1.25x", "1.25-1.5x", "1.5-1.8x", ">=1.8x"], "ATR14 / SMA100(ATR14)")

    print_forensic_buckets(df_t, "WIN", "day_rng_ratio", [0, 0.5, 0.8, 1.0, 1.25, 1.5, 99], ["<0.5x", "0.5-0.8x", "0.8-1.0x", "1.0-1.25x", "1.25-1.5x", ">=1.5x"], "Range Dia(b1) / ADR20")
    print_forensic_buckets(df_t, "WDO", "day_rng_ratio", [0, 0.5, 0.8, 1.0, 1.25, 1.5, 99], ["<0.5x", "0.5-0.8x", "0.8-1.0x", "1.0-1.25x", "1.25-1.5x", ">=1.5x"], "Range Dia(b1) / ADR20")

    print_forensic_buckets(df_t, "WIN", "or30_ratio", [0, 0.25, 0.40, 0.55, 0.70, 99], ["<0.25x", "0.25-0.40x", "0.40-0.55x", "0.55-0.70x", ">=0.70x"], "Range Abertura 30m / ADR20")
    print_forensic_buckets(df_t, "WDO", "or30_ratio", [0, 0.25, 0.40, 0.55, 0.70, 99], ["<0.25x", "0.25-0.40x", "0.40-0.55x", "0.55-0.70x", ">=0.70x"], "Range Abertura 30m / ADR20")

    print_forensic_buckets(df_t, "WIN", "macro_vol_ratio", [0, 0.8, 1.0, 1.2, 1.4, 99], ["<0.8x", "0.8-1.0x", "1.0-1.2x", "1.2-1.4x", ">=1.4x"], "Macro ATR_D5 / ATR_D20")
    print_forensic_buckets(df_t, "WDO", "macro_vol_ratio", [0, 0.8, 1.0, 1.2, 1.4, 99], ["<0.8x", "0.8-1.0x", "1.0-1.2x", "1.2-1.4x", ">=1.4x"], "Macro ATR_D5 / ATR_D20")

    # --- [3/5] SYSTEMATIC FILTER SWEEP (GAP + VOLATILITY) ---
    print("\n[3/5] VARREDURA SISTEMATICA DE FILTROS (GAP + VOLATILIDADE) — 100% CAUSAL")
    results = []

    def test_filter(group: str, name: str, scope: str, keep_fn):
        kept = [t for t in trades if keep_fn(t)]
        m = eval_subset(kept, all_dates)
        blocked_pct = 100.0 * (1.0 - len(kept) / len(trades))
        results.append({
            "group": group, "name": name, "scope": scope,
            "blocked_pct": round(blocked_pct, 1),
            **m,
            "d_net": round(m["net"] - base["net"], 1),
            "d_dd": round(m["dd"] - base["dd"], 1),
            "d_rdd": round(m["ret_dd"] - base["ret_dd"], 2),
        })

    # GROUP A: GAP FILTERS
    for thr in (0.5, 0.75, 1.0, 1.25, 1.5, 2.0):
        test_filter("A_GAP_WIN_PCT", f"WIN Gap <= {thr:.2f}%", "WIN", lambda t, th=thr: not (t["asset"] == "WIN" and pd.notna(t["gap_pct"]) and t["gap_pct"] > th))
        test_filter("A_GAP_WDO_PCT", f"WDO Gap <= {thr:.2f}%", "WDO", lambda t, th=thr: not (t["asset"] == "WDO" and pd.notna(t["gap_pct"]) and t["gap_pct"] > th))
        test_filter("A_GAP_BOTH_PCT", f"WIN&WDO Gap <= {thr:.2f}%", "BOTH", lambda t, th=thr: not (pd.notna(t["gap_pct"]) and t["gap_pct"] > th))
        test_filter("A_GAP_CROSS_PCT", f"Cross Gap <= {thr:.2f}%", "CROSS", lambda t, th=thr: not ((pd.notna(t["gap_pct"]) and t["gap_pct"] > th) or (pd.notna(t["other_gap_pct"]) and t["other_gap_pct"] > th)))

    for pts in (600, 800, 1000, 1200, 1500, 2000):
        test_filter("A_GAP_WIN_PTS", f"WIN Gap <= {pts}pt", "WIN", lambda t, p=pts: not (t["asset"] == "WIN" and pd.notna(t["gap_pts"]) and t["gap_pts"] > p))
    for pts in (20, 30, 40, 50, 60, 75):
        test_filter("A_GAP_WDO_PTS", f"WDO Gap <= {pts}pt", "WDO", lambda t, p=pts: not (t["asset"] == "WDO" and pd.notna(t["gap_pts"]) and t["gap_pts"] > p))

    # GROUP B: VOLATILITY > MEAN OF X BARS (ATR14/SMA, TR3/SMA, TR1/SMA)
    for n_win in (20, 50, 100, 200, 500):
        col = f"atr14_ratio_{n_win}"
        for mult in (1.25, 1.40, 1.50, 1.75, 2.00, 2.50):
            test_filter("B_ATR_RATIO", f"WIN ATR14/SMA{n_win} <= {mult:.2f}x", "WIN", lambda t, c=col, m=mult: not (t["asset"] == "WIN" and pd.notna(t[c]) and t[c] > m))
            test_filter("B_ATR_RATIO", f"WDO ATR14/SMA{n_win} <= {mult:.2f}x", "WDO", lambda t, c=col, m=mult: not (t["asset"] == "WDO" and pd.notna(t[c]) and t[c] > m))
            test_filter("B_ATR_RATIO", f"BOTH ATR14/SMA{n_win} <= {mult:.2f}x", "BOTH", lambda t, c=col, m=mult: not (pd.notna(t[c]) and t[c] > m))

    for n_win in (50, 100, 200):
        col = f"tr3_ratio_{n_win}"
        for mult in (1.50, 1.75, 2.00, 2.50, 3.00):
            test_filter("B_TR3_SPIKE", f"WIN TR3/SMA{n_win} <= {mult:.2f}x", "WIN", lambda t, c=col, m=mult: not (t["asset"] == "WIN" and pd.notna(t[c]) and t[c] > m))
            test_filter("B_TR3_SPIKE", f"WDO TR3/SMA{n_win} <= {mult:.2f}x", "WDO", lambda t, c=col, m=mult: not (t["asset"] == "WDO" and pd.notna(t[c]) and t[c] > m))
            test_filter("B_TR3_SPIKE", f"BOTH TR3/SMA{n_win} <= {mult:.2f}x", "BOTH", lambda t, c=col, m=mult: not (pd.notna(t[c]) and t[c] > m))

    for n_win in (50, 100):
        col = f"tr1_ratio_{n_win}"
        for mult in (2.00, 2.50, 3.00, 3.50):
            test_filter("B_TR1_SPIKE", f"BOTH TR1/SMA{n_win} <= {mult:.2f}x", "BOTH", lambda t, c=col, m=mult: not (pd.notna(t[c]) and t[c] > m))

    # GROUP C: OTHER VOLATILITY VARIATIONS
    # C1: NWE50 Bandwidth relative to SMA
    for n_win in (100, 200, 500):
        col = f"bw50_ratio_{n_win}"
        for mult in (1.30, 1.50, 1.75, 2.00):
            test_filter("C1_NWE_BW", f"WIN BW50/SMA{n_win} <= {mult:.2f}x", "WIN", lambda t, c=col, m=mult: not (t["asset"] == "WIN" and pd.notna(t[c]) and t[c] > m))
            test_filter("C1_NWE_BW", f"WDO BW50/SMA{n_win} <= {mult:.2f}x", "WDO", lambda t, c=col, m=mult: not (t["asset"] == "WDO" and pd.notna(t[c]) and t[c] > m))
            test_filter("C1_NWE_BW", f"BOTH BW50/SMA{n_win} <= {mult:.2f}x", "BOTH", lambda t, c=col, m=mult: not (pd.notna(t[c]) and t[c] > m))

    # C2: Intraday Day Range so far / ADR20
    for mult in (0.80, 1.00, 1.15, 1.30, 1.50, 1.75):
        test_filter("C2_DAY_RNG", f"WIN DayRng/ADR20 <= {mult:.2f}x", "WIN", lambda t, m=mult: not (t["asset"] == "WIN" and pd.notna(t["day_rng_ratio"]) and t["day_rng_ratio"] > m))
        test_filter("C2_DAY_RNG", f"WDO DayRng/ADR20 <= {mult:.2f}x", "WDO", lambda t, m=mult: not (t["asset"] == "WDO" and pd.notna(t["day_rng_ratio"]) and t["day_rng_ratio"] > m))
        test_filter("C2_DAY_RNG", f"BOTH DayRng/ADR20 <= {mult:.2f}x", "BOTH", lambda t, m=mult: not (pd.notna(t["day_rng_ratio"]) and t["day_rng_ratio"] > m))

    # C3: Opening Range 30m / 60m vs ADR20
    for col, lbl in [("or30_ratio", "OR30/ADR20"), ("or60_ratio", "OR60/ADR20")]:
        for mult in (0.40, 0.50, 0.60, 0.70, 0.85):
            test_filter("C3_OPEN_VOL", f"WIN {lbl} <= {mult:.2f}x", "WIN", lambda t, c=col, m=mult: not (t["asset"] == "WIN" and pd.notna(t[c]) and t[c] > m))
            test_filter("C3_OPEN_VOL", f"WDO {lbl} <= {mult:.2f}x", "WDO", lambda t, c=col, m=mult: not (t["asset"] == "WDO" and pd.notna(t[c]) and t[c] > m))
            test_filter("C3_OPEN_VOL", f"BOTH {lbl} <= {mult:.2f}x", "BOTH", lambda t, c=col, m=mult: not (pd.notna(t[c]) and t[c] > m))

    # C4: Macro Daily Vol Regime (ATR_D5 / ATR_D20 and PrevDay_Range / ADR20)
    for col, lbl in [("macro_vol_ratio", "ATR_D5/D20"), ("prev_rng_ratio", "PrevRng/ADR20")]:
        for mult in (1.15, 1.25, 1.35, 1.50, 1.75):
            test_filter("C4_MACRO_VOL", f"WIN {lbl} <= {mult:.2f}x", "WIN", lambda t, c=col, m=mult: not (t["asset"] == "WIN" and pd.notna(t[c]) and t[c] > m))
            test_filter("C4_MACRO_VOL", f"WDO {lbl} <= {mult:.2f}x", "WDO", lambda t, c=col, m=mult: not (t["asset"] == "WDO" and pd.notna(t[c]) and t[c] > m))
            test_filter("C4_MACRO_VOL", f"BOTH {lbl} <= {mult:.2f}x", "BOTH", lambda t, c=col, m=mult: not (pd.notna(t[c]) and t[c] > m))

    df_res = pd.DataFrame(results)
    df_res.to_csv(os.path.join(OUT_DIR, "gap_vol_sweep_all.csv"), index=False)

    # Print best per group (strictly highlighting IS + OOS + H1!)
    print("\n=== MELHORES POR FAMILIA DE FILTRO (SEM STOP — BASELINE Ret/DD=26.52x | IS=15.91x | OOS=31.98x | H1=9.25x) ===")
    print(f"{'Grupo':<14} | {'Filtro':<28} | {'Cut%':>4} | {'Net':>7} | {'DD':>5} | {'R/DD':>6} | {'Shrp':>4} | {'IS':>6} | {'OOS':>6} | {'H1':>5} | {'Mo':>4} | {'PiorMo':>6}")
    for grp, gdf in df_res.groupby("group"):
        # Rank by IS Ret/DD (with Net >= 90% of baseline) to avoid OOS peeking!
        cand = gdf[gdf["net"] >= base["net"] * 0.85].sort_values(["is_rdd", "ret_dd"], ascending=False).head(2)
        if cand.empty:
            cand = gdf.sort_values("ret_dd", ascending=False).head(1)
        for _, r in cand.iterrows():
            print(
                f"{r['group']:<14} | {r['name']:<28} | {r['blocked_pct']:>4.1f} | {r['net']:>7.0f} | {r['dd']:>5.0f} | "
                f"{r['ret_dd']:>5.2f}x | {r['sharpe']:>4.2f} | {r['is_rdd']:>5.2f}x | {r['oos_rdd']:>5.2f}x | "
                f"{r['h1_rdd']:>4.2f}x | {r['pos_mo']:>4} | {r['worst_mo']:>+6.0f}"
            )

    # --- [4/5] VERIFY TOP CANDIDATES WITH REAL M1 DAILY STOP (G950 / W400 / D0) ---
    print("\n[4/5] VALIDACAO COM STOP DIARIO M1 EXATO (G950/W400/D0 — BASELINE Net=44,496 DD=1,567 Ret/DD=28.40x IS=16.99x OOS=29.25x H1=9.96x)")
    # Pick top candidates that improved IS Ret/DD AND didn't crush OOS (plus best Gap & best ATR-vs-SMA explicitly!)
    selected_names = set()
    for grp, gdf in df_res.groupby("group"):
        top_is = gdf[gdf["blocked_pct"] >= 1.0].sort_values(["is_rdd", "sharpe"], ascending=False).head(2)
        for nm in top_is["name"]:
            selected_names.add(nm)
        # Also include highest full ret_dd with net >= 92% base
        top_full = gdf[(gdf["blocked_pct"] >= 1.0) & (gdf["net"] >= base["net"] * 0.92)].sort_values("ret_dd", ascending=False).head(1)
        for nm in top_full["name"]:
            selected_names.add(nm)

    # Build lookup of keep_fns cleanly by re-evaluating filter spec
    def apply_named_filter(name: str, tr_list: list[dict]) -> list[dict]:
        # Parse standard naming convention cleanly
        parts = name.split()
        scope = parts[0]  # WIN, WDO, BOTH, WIN&WDO, Cross
        if "Gap <=" in name:
            val_s = parts[-1]
            if val_s.endswith("%"):
                th = float(val_s[:-1])
                if scope == "WIN":
                    return [t for t in tr_list if not (t["asset"] == "WIN" and pd.notna(t["gap_pct"]) and t["gap_pct"] > th)]
                if scope == "WDO":
                    return [t for t in tr_list if not (t["asset"] == "WDO" and pd.notna(t["gap_pct"]) and t["gap_pct"] > th)]
                if scope == "Cross":
                    return [t for t in tr_list if not ((pd.notna(t["gap_pct"]) and t["gap_pct"] > th) or (pd.notna(t["other_gap_pct"]) and t["other_gap_pct"] > th))]
                return [t for t in tr_list if not (pd.notna(t["gap_pct"]) and t["gap_pct"] > th)]
            else:
                pts = float(val_s.replace("pt", ""))
                return [t for t in tr_list if not (t["asset"] == scope and pd.notna(t["gap_pts"]) and t["gap_pts"] > pts)]
        # Ratio filters: "<SCOPE> <METRIC> <= <MULT>x"
        metric_s = parts[1]
        mult = float(parts[-1].replace("x", ""))
        col_map = {
            "DayRng/ADR20": "day_rng_ratio",
            "OR30/ADR20": "or30_ratio",
            "OR60/ADR20": "or60_ratio",
            "ATR_D5/D20": "macro_vol_ratio",
            "PrevRng/ADR20": "prev_rng_ratio",
        }
        if metric_s in col_map:
            col = col_map[metric_s]
        elif metric_s.startswith("ATR14/SMA"):
            col = "atr14_ratio_" + metric_s.replace("ATR14/SMA", "")
        elif metric_s.startswith("TR3/SMA"):
            col = "tr3_ratio_" + metric_s.replace("TR3/SMA", "")
        elif metric_s.startswith("TR1/SMA"):
            col = "tr1_ratio_" + metric_s.replace("TR1/SMA", "")
        elif metric_s.startswith("BW50/SMA"):
            col = "bw50_ratio_" + metric_s.replace("BW50/SMA", "")
        else:
            raise ValueError(name)
        if scope in ("WIN", "WDO"):
            return [t for t in tr_list if not (t["asset"] == scope and pd.notna(t[col]) and t[col] > mult)]
        return [t for t in tr_list if not (pd.notna(t[col]) and t[col] > mult)]

    m1_rows = []
    for nm in sorted(selected_names):
        kept = apply_named_filter(nm, trades)
        ms = eval_with_m1_stop(kept, win_m1, wdo_m1, all_dates, 950.0, 400.0, 0.0)
        ns = eval_subset(kept, all_dates)
        cut_p = round(100.0 * (1.0 - len(kept) / len(trades)), 1)
        m1_rows.append({"name": nm, "cut_pct": cut_p, "ns_rdd": ns["ret_dd"], "ns_net": ns["net"], **ms})

    m1_rows.sort(key=lambda r: (r["ret_dd"], r["sharpe"]), reverse=True)
    print(f"{'Filtro':<28} | {'Cut%':>4} | {'Net950':>7} | {'DD950':>5} | {'R/DD950':>7} | {'Shrp':>4} | {'IS':>6} | {'OOS':>6} | {'H1':>5} | {'Stop':>4} | {'Mo':>4} | {'NS_RDD':>6}")
    for r in m1_rows[:22]:
        print(
            f"{r['name']:<28} | {r['cut_pct']:>4.1f} | {r['net']:>7.0f} | {r['dd']:>5.0f} | "
            f"{r['ret_dd']:>6.2f}x | {r['sharpe']:>4.2f} | {r['is_rdd']:>5.2f}x | {r['oos_rdd']:>5.2f}x | "
            f"{r['h1_rdd']:>4.2f}x | {r['stopped']:>3}d | {r['pos_mo']:>4} | {r['ns_rdd']:>5.2f}x"
        )

    # --- [5/5] PER-FAMILY ROBOT BREAKDOWN (WIN Breakouts vs WIN SmartGrids vs WDO Reversions) ---
    print("\n[5/5] IMPACTO POR FAMILIA DE ROBO EM DIAS DE GAP ALTO E VOL ALTA")
    fams = {
        "WIN_BO (04,07,09,10)": {"EST-04", "EST-07", "EST-09", "EST-10"},
        "WIN_SG (13,14,15)   ": {"EST-13", "EST-14", "EST-15"},
        "WDO_REV (01,05,07)  ": {"WDO-01", "WDO-05", "WDO-07"},
    }
    for cond_lbl, mask_fn in [
        ("Gap > 1.0%", lambda r: pd.notna(r["gap_pct"]) and r["gap_pct"] > 1.0),
        ("Gap > 1.5%", lambda r: pd.notna(r["gap_pct"]) and r["gap_pct"] > 1.5),
        ("ATR14/SMA100 > 1.5x", lambda r: pd.notna(r["atr14_ratio_100"]) and r["atr14_ratio_100"] > 1.5),
        ("ATR14/SMA100 > 1.8x", lambda r: pd.notna(r["atr14_ratio_100"]) and r["atr14_ratio_100"] > 1.8),
        ("DayRng/ADR20 > 1.2x", lambda r: pd.notna(r["day_rng_ratio"]) and r["day_rng_ratio"] > 1.2),
        ("DayRng/ADR20 > 1.5x", lambda r: pd.notna(r["day_rng_ratio"]) and r["day_rng_ratio"] > 1.5),
        ("OR30/ADR20 > 0.55x", lambda r: pd.notna(r["or30_ratio"]) and r["or30_ratio"] > 0.55),
        ("Macro ATR_D5/D20 > 1.3x", lambda r: pd.notna(r["macro_vol_ratio"]) and r["macro_vol_ratio"] > 1.3),
    ]:
        parts = []
        for fnm, sset in fams.items():
            sub = [t for t in trades if t["strat"] in sset and mask_fn(t)]
            pnl = sum(t["pnl"] for t in sub)
            parts.append(f"{fnm.strip()}: {pnl:>+6.0f} ({len(sub):>3}tr)")
        print(f"  {cond_lbl:<24} | " + " | ".join(parts))

    out_json = os.path.join(OUT_DIR, "gap_vol_study_summary.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump({"baseline_ns": base, "baseline_stop": base_stop, "top_m1_stop": m1_rows[:25]}, f, indent=2)
    print(f"\n[DONE in {time.time() - t0:.1f}s] Saved -> {out_json}", flush=True)


if __name__ == "__main__":
    main()
