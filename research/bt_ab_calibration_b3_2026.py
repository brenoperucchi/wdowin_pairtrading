# -*- coding: utf-8 -*-
"""
research/bt_ab_calibration_b3_2026.py
=======================================
Validação A/B causal 2026 (legacy_nse vs b3) em 3 ativos B3:
  - In-Sample: PETR4
  - Out-of-Sample: VALE3, BBAS3
"""

from __future__ import annotations

import json
import os
import sys
import zipfile
from datetime import date

import pandas as pd

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.b3_options_strategy_radar import B3OptionsStrategyRadar, business_days_between, is_monthly_expiry
from research.bt_petr4_options_radar_2026 import (
    COTAHIST_DIR,
    DATE_FILE_RE,
    GEX_DATA_DIR,
    REPORTS_DIR,
    ZIP_2025,
    ZIP_2026,
    _fmt_yyyymmdd,
    prepare_cotahist_caches,
    prepare_oi_cache,
    select_cycles,
    simulate_trade,
    summarize_trades,
    TRADING_DAYS_YEAR,
)
from core.b3_options_strategy_radar import implied_vol_bs

ASSETS = {
    "PETR4": {"opt_prefix": "PETR", "especi_prefix": "PN", "oi_ativo": "PETR", "role": "IN_SAMPLE"},
    "VALE3": {"opt_prefix": "VALE", "especi_prefix": "ON", "oi_ativo": "VALE", "role": "OOS"},
    "BBAS3": {"opt_prefix": "BBAS", "especi_prefix": "ON", "oi_ativo": "BBAS", "role": "OOS"},
}

AB_JSON = os.path.join(REPORTS_DIR, "bt_ab_hygiene_b3_2026.json")


def ensure_multi_asset_caches() -> None:
    prepare_cotahist_caches()
    prepare_oi_cache()

    missing_spot_25 = [sym for sym in ASSETS if not os.path.exists(os.path.join(COTAHIST_DIR, f"{sym.lower()}_spot_2025.csv"))]
    if missing_spot_25:
        print(f"Extraindo spot 2025 para {missing_spot_25}...", flush=True)
        buckets = {sym: [] for sym in missing_spot_25}
        with zipfile.ZipFile(ZIP_2025) as zf:
            with zf.open(zf.namelist()[0]) as f:
                for raw in f:
                    ln = raw.decode("latin1", errors="ignore")
                    if not ln.startswith("01"):
                        continue
                    cod = ln[12:24].strip()
                    if cod in buckets and ln[24:27] == "010":
                        buckets[cod].append(
                            {
                                "date": _fmt_yyyymmdd(ln[2:10]),
                                "close": int(ln[108:121]) / 100.0,
                                "especi": ln[39:49].strip(),
                                "vol": int(ln[170:188]) / 100.0,
                            }
                        )
        for sym, rows in buckets.items():
            pd.DataFrame(rows).sort_values("date").to_csv(
                os.path.join(COTAHIST_DIR, f"{sym.lower()}_spot_2025.csv"), index=False
            )

    missing_26 = [
        sym
        for sym in ASSETS
        if not os.path.exists(os.path.join(COTAHIST_DIR, f"{sym.lower()}_spot_2026.csv"))
        or not os.path.exists(os.path.join(COTAHIST_DIR, f"{sym.lower()}_options_2026.csv.gz"))
    ]
    if missing_26:
        print(f"Extraindo spot+opções 2026 para {missing_26}...", flush=True)
        spot_b = {sym: [] for sym in missing_26}
        opt_b = {sym: [] for sym in missing_26}
        pfx_map = {ASSETS[sym]["opt_prefix"]: sym for sym in missing_26}

        with zipfile.ZipFile(ZIP_2026) as zf:
            with zf.open(zf.namelist()[0]) as f:
                for raw in f:
                    ln = raw.decode("latin1", errors="ignore")
                    if not ln.startswith("01"):
                        continue
                    cod = ln[12:24].strip()
                    tp = ln[24:27]
                    if cod in spot_b and tp == "010":
                        spot_b[cod].append(
                            {
                                "date": _fmt_yyyymmdd(ln[2:10]),
                                "close": int(ln[108:121]) / 100.0,
                                "especi": ln[39:49].strip(),
                                "vol": int(ln[170:188]) / 100.0,
                            }
                        )
                    elif tp in ("070", "080"):
                        sym = pfx_map.get(cod[:4])
                        if sym is None:
                            continue
                        especi = ln[39:49].strip()
                        if not especi.startswith(ASSETS[sym]["especi_prefix"]):
                            continue
                        opt_b[sym].append(
                            {
                                "date": _fmt_yyyymmdd(ln[2:10]),
                                "ticker": cod,
                                "typ": "CE" if tp == "070" else "PE",
                                "close": int(ln[108:121]) / 100.0,
                                "premed": int(ln[95:108]) / 100.0,
                                "totneg": int(ln[147:152]),
                                "qty": int(ln[152:170]),
                                "vol": int(ln[170:188]) / 100.0,
                                "strike": int(ln[188:201]) / 100.0,
                                "expiry": _fmt_yyyymmdd(ln[202:210]),
                            }
                        )
        for sym in missing_26:
            pd.DataFrame(spot_b[sym]).sort_values("date").to_csv(
                os.path.join(COTAHIST_DIR, f"{sym.lower()}_spot_2026.csv"), index=False
            )
            pd.DataFrame(opt_b[sym]).sort_values(["date", "expiry", "strike"]).to_csv(
                os.path.join(COTAHIST_DIR, f"{sym.lower()}_options_2026.csv.gz"),
                index=False,
                compression="gzip",
            )

    missing_oi = [sym for sym in ASSETS if not os.path.exists(os.path.join(COTAHIST_DIR, f"{sym.lower()}_oi_2026.csv.gz"))]
    if missing_oi:
        print(f"Extraindo OI 2026 para {missing_oi}...", flush=True)
        files = []
        for path in os.listdir(GEX_DATA_DIR):
            if not path.startswith("Posi") or not path.endswith(".csv"):
                continue
            m = DATE_FILE_RE.search(path)
            if not m:
                continue
            dt = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            if dt.year == 2026:
                files.append((dt.isoformat(), os.path.join(GEX_DATA_DIR, path)))
        files.sort()

        ativos = {ASSETS[sym]["oi_ativo"]: sym for sym in missing_oi}
        frames = {sym: [] for sym in missing_oi}
        usecols = [
            "Instrumento financeiro",
            "Ativo",
            "Segmento",
            "Quantidade coberta",
            "Quantidade descoberta",
            "Total de posições",
        ]
        for d_iso, fpath in files:
            try:
                df = pd.read_csv(fpath, sep=";", skiprows=2, encoding="latin1", usecols=usecols, low_memory=False)
            except Exception:
                continue
            sub_all = df[df["Ativo"].isin(ativos.keys()) & df["Segmento"].isin(["EQUITY CALL", "EQUITY PUT"])]
            if sub_all.empty:
                continue
            for ativo, g in sub_all.groupby("Ativo"):
                sym = ativos[ativo]
                sub = g.copy()
                sub["date"] = d_iso
                sub["ticker"] = sub["Instrumento financeiro"].astype(str).str.strip().str.upper()
                sub["oi"] = pd.to_numeric(sub["Total de posições"], errors="coerce").fillna(0.0)
                sub["cov"] = pd.to_numeric(sub["Quantidade coberta"], errors="coerce").fillna(0.0)
                sub["uncov"] = pd.to_numeric(sub["Quantidade descoberta"], errors="coerce").fillna(0.0)
                frames[sym].append(sub[["date", "ticker", "oi", "cov", "uncov"]])
        for sym, f_list in frames.items():
            pd.concat(f_list, ignore_index=True).to_csv(
                os.path.join(COTAHIST_DIR, f"{sym.lower()}_oi_2026.csv.gz"),
                index=False,
                compression="gzip",
            )


def load_asset_data(sym: str):
    p = sym.lower()
    s25 = pd.read_csv(os.path.join(COTAHIST_DIR, f"{p}_spot_2025.csv"))
    s26 = pd.read_csv(os.path.join(COTAHIST_DIR, f"{p}_spot_2026.csv"))
    spot_all = pd.concat([s25, s26], ignore_index=True).drop_duplicates("date").sort_values("date").reset_index(drop=True)
    opts = pd.read_csv(os.path.join(COTAHIST_DIR, f"{p}_options_2026.csv.gz"))
    oi_df = pd.read_csv(os.path.join(COTAHIST_DIR, f"{p}_oi_2026.csv.gz"))

    spot_map = dict(zip(spot_all["date"], spot_all["close"]))
    dates_2026 = sorted(s26["date"].unique().tolist())
    opts_by_date = {d: g for d, g in opts.groupby("date", sort=False)}
    opt_quote_lookup = {
        (row.date, row.ticker): (float(row.close), float(row.strike))
        for row in opts[["date", "ticker", "close", "strike"]].itertuples(index=False)
    }
    oi_dates = sorted(oi_df["date"].unique().tolist())
    oi_by_date = {
        d: {
            r.ticker: (float(r.oi), float(r.cov), float(r.uncov))
            for r in g[["ticker", "oi", "cov", "uncov"]].itertuples(index=False)
        }
        for d, g in oi_df.groupby("date", sort=False)
    }
    return spot_all, spot_map, dates_2026, opts_by_date, opt_quote_lookup, oi_dates, oi_by_date


def build_raw_for_day(sym, t_iso, target_exp, spot_all, opts_by_date, oi_dates, oi_by_date):
    df_day = opts_by_date.get(t_iso)
    if df_day is None or df_day.empty:
        return None, None
    hist_closes = spot_all[spot_all["date"] <= t_iso]["close"].tolist()
    if len(hist_closes) < 55:
        return None, None
    spot = float(hist_closes[-1])

    prev_oi_candidates = [d for d in oi_dates if d < t_iso]
    cur_oi_date = prev_oi_candidates[-1] if prev_oi_candidates else None
    prev2_oi_date = prev_oi_candidates[-2] if len(prev_oi_candidates) >= 2 else None
    cur_oi_map = oi_by_date.get(cur_oi_date, {}) if cur_oi_date else {}
    prev_oi_map = oi_by_date.get(prev2_oi_date, {}) if prev2_oi_date else {}

    t_dt = date.fromisoformat(t_iso)
    exp_dt = date.fromisoformat(target_exp)
    bdays = business_days_between(t_dt, exp_dt)
    if bdays <= 0:
        return None, None
    t_years = bdays / TRADING_DAYS_YEAR
    dte_cal = (exp_dt - t_dt).days

    prev_spot_dates = spot_all[spot_all["date"] < t_iso]["date"].tolist()
    prev_opt_df = opts_by_date.get(prev_spot_dates[-1]) if prev_spot_dates else None
    prev_opt_px = (
        dict(zip(prev_opt_df["ticker"], prev_opt_df["close"]))
        if prev_opt_df is not None and not prev_opt_df.empty
        else {}
    )

    def _grid_for_exp(exp_str: str, t_yr: float) -> dict[float, dict]:
        sub = df_day[
            (df_day["expiry"] == exp_str)
            & (df_day["close"] > 0.0)
            & (df_day["qty"] >= 500)
            & ((df_day["strike"] - spot).abs() / spot <= 0.25)
        ]
        if sub.empty:
            return {}
        buckets = {}
        for row in sub.itertuples(index=False):
            tk = str(row.ticker)
            k = round(float(row.strike), 2)
            typ = str(row.typ)
            px = float(row.close)
            iv = implied_vol_bs(px, spot, k, t_yr, typ == "CE")
            oi_v, cov_v, uncov_v = cur_oi_map.get(tk, (0.0, 0.0, 0.0))
            p_oi = prev_oi_map.get(tk, (oi_v, 0.0, 0.0))[0]
            p_px = prev_opt_px.get(tk, 0.0)
            pct = ((px / p_px) - 1.0) * 100.0 if p_px > 0 else 0.0
            obj = {
                "ticker": tk,
                "strike": k,
                "type": typ,
                "american": typ == "CE",
                "buyPrice1": px,
                "sellPrice1": px,
                "lastPrice": px,
                "midPrice": px,
                "impliedVolatility": iv,
                "openInterest": oi_v,
                "changeinOpenInterest": oi_v - p_oi,
                "oiCovered": cov_v,
                "oiUncovered": uncov_v,
                "PChange": round(pct, 2),
                "volume": int(row.qty),
                "is_live": False,
            }
            buckets.setdefault((k, typ), []).append(obj)
        grid = {}
        for (k, typ), items in buckets.items():
            items.sort(key=lambda x: (x["openInterest"], x["volume"]), reverse=True)
            slot = grid.setdefault(k, {"ce": {}, "pe": {}})
            slot["ce" if typ == "CE" else "pe"] = items[0]
        return grid

    grid = _grid_for_exp(target_exp, t_years)
    if len(grid) < 5:
        return None, None

    exp_dates = sorted({e for e in df_day["expiry"].unique().tolist() if e >= t_iso})
    term_iv = None
    for e in exp_dates:
        if e == target_exp:
            continue
        edt = date.fromisoformat(e)
        b_m = business_days_between(t_dt, edt)
        if is_monthly_expiry(edt) and b_m >= 10:
            gm = _grid_for_exp(e, b_m / TRADING_DAYS_YEAR)
            ms = sorted(gm)
            if ms:
                atm_m = min(ms, key=lambda x: abs(x - spot))
                vals = [
                    v
                    for v in (
                        gm[atm_m]["ce"].get("impliedVolatility", 0.0),
                        gm[atm_m]["pe"].get("impliedVolatility", 0.0),
                    )
                    if v > 0
                ]
                if vals:
                    term_iv = round(sum(vals) / len(vals), 2)
            break

    raw = {
        "symbol": sym,
        "spot": spot,
        "closes": hist_closes[-140:],
        "exp_dates": exp_dates,
        "near": target_exp,
        "dte_cal": dte_cal,
        "bdays": bdays,
        "t_years": t_years,
        "grid": grid,
        "term_iv": term_iv,
        "data_source": "COTAHIST_B3",
        "timestamp": t_iso,
    }
    return raw, {"oi_date": cur_oi_date, "oi_prev_date": prev2_oi_date}


def run_ab():
    ensure_multi_asset_caches()
    radar = B3OptionsStrategyRadar()
    report = {"by_asset": {}, "consolidated_oos": {}, "consolidated_all": {}}

    all_trades_by_mode = {"legacy_nse": {"MENSAL": [], "SEMANAL": []}, "legacy_hygiene": {"MENSAL": [], "SEMANAL": []}}
    oos_trades_by_mode = {"legacy_nse": {"MENSAL": [], "SEMANAL": []}, "legacy_hygiene": {"MENSAL": [], "SEMANAL": []}}
    all_views_by_mode = {"legacy_nse": {"MENSAL": [], "SEMANAL": []}, "legacy_hygiene": {"MENSAL": [], "SEMANAL": []}}
    oos_views_by_mode = {"legacy_nse": {"MENSAL": [], "SEMANAL": []}, "legacy_hygiene": {"MENSAL": [], "SEMANAL": []}}

    for sym, cfg in ASSETS.items():
        spot_all, spot_map, dates_2026, opts_by_date, opt_quote_lookup, oi_dates, oi_by_date = load_asset_data(sym)
        cycles = select_cycles(dates_2026, opts_by_date, spot_all)
        asset_res = {"role": cfg["role"], "cycles": {k: len(v) for k, v in cycles.items()}, "modes": {}}

        for mode in ("legacy_nse", "legacy_hygiene"):
            mode_res = {}
            for cyc in ("MENSAL", "SEMANAL"):
                top_rows = []
                spread_rows = []
                hits = []

                for entry_date, exp_date, bdays in cycles[cyc]:
                    raw, oi_meta = build_raw_for_day(
                        sym, entry_date, exp_date, spot_all, opts_by_date, oi_dates, oi_by_date
                    )
                    if not raw:
                        continue
                    try:
                        payload = radar._build_analysis_payload(raw, oi_meta, [], scoring_mode=mode)
                    except Exception:
                        continue

                    spot_entry = payload["spot"]
                    spot_exp = spot_map.get(exp_date, spot_entry)
                    ret_pct = ((spot_exp / spot_entry) - 1.0) * 100.0
                    vw = payload["view"]
                    em_pct = payload["em_pct"]

                    if vw == "bullish":
                        hit = ret_pct > 0
                    elif vw == "bearish":
                        hit = ret_pct < 0
                    elif vw == "neutral":
                        hit = abs(ret_pct) <= max(em_pct, 2.0)
                    else:
                        hit = abs(ret_pct) >= em_pct * 0.85
                    hits.append(hit)

                    defined = [
                        s for s in payload["strategies"] if s.get("defined_risk") and s.get("key") != "covered_call"
                    ]
                    if not defined:
                        continue
                    top_st = defined[0]
                    sim = simulate_trade(
                        top_st, entry_date, exp_date, dates_2026, spot_map, opt_quote_lookup, payload["atm_iv"]
                    )
                    if sim:
                        row = {"symbol": sym, "strategy": top_st["key"], "view": vw, "ret_pct": ret_pct, **sim}
                        top_rows.append(row)
                        all_trades_by_mode[mode][cyc].append(row)
                        if cfg["role"] == "OOS":
                            oos_trades_by_mode[mode][cyc].append(row)

                    spr_list = [s for s in defined if s.get("key") not in ("long_call", "protective_put")]
                    if spr_list:
                        sim_s = simulate_trade(
                            spr_list[0], entry_date, exp_date, dates_2026, spot_map, opt_quote_lookup, payload["atm_iv"]
                        )
                        if sim_s:
                            spread_rows.append({"symbol": sym, "strategy": spr_list[0]["key"], **sim_s})

                all_views_by_mode[mode][cyc].extend(hits)
                if cfg["role"] == "OOS":
                    oos_views_by_mode[mode][cyc].extend(hits)

                mode_res[cyc] = {
                    "view_hit_rate_pct": round((sum(hits) / len(hits)) * 100.0, 1) if hits else None,
                    "top_rec": {
                        m: summarize_trades(top_rows, m) for m in ("tp50_gross", "tp50_net", "d1_net", "venc_net")
                    },
                    "top_spread": {
                        m: summarize_trades(spread_rows, m) for m in ("tp50_gross", "tp50_net", "d1_net")
                    },
                }
            asset_res["modes"][mode] = mode_res
        report["by_asset"][sym] = asset_res

    for bucket_name, tr_map, vw_map in (
        ("consolidated_oos", oos_trades_by_mode, oos_views_by_mode),
        ("consolidated_all", all_trades_by_mode, all_views_by_mode),
    ):
        for mode in ("legacy_nse", "legacy_hygiene"):
            report[bucket_name][mode] = {}
            for cyc in ("MENSAL", "SEMANAL"):
                hits = vw_map[mode][cyc]
                rows = tr_map[mode][cyc]
                report[bucket_name][mode][cyc] = {
                    "view_hit_rate_pct": round((sum(hits) / len(hits)) * 100.0, 1) if hits else None,
                    "tp50_gross": summarize_trades(rows, "tp50_gross"),
                    "tp50_net": summarize_trades(rows, "tp50_net"),
                    "d1_net": summarize_trades(rows, "d1_net"),
                }

    with open(AB_JSON, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("\n================ COMPARATIVO A/B: legacy_nse vs legacy_hygiene (2026) ================")
    for sym, info in report["by_asset"].items():
        print(f"\n>>> {sym} ({info['role']}) | ciclos={info['cycles']}")
        for cyc in ("MENSAL", "SEMANAL"):
            a = info["modes"]["legacy_nse"][cyc]
            b = info["modes"]["legacy_hygiene"][cyc]
            print(f"  [{cyc}]")
            print(
                f"    A (legacy_nse)    : Acerto={a['view_hit_rate_pct']:5.1f}% | "
                f"TP50_Net Lote100=R$ {a['top_rec']['tp50_net']['pnl_lote100']:8.2f} "
                f"Risco1k=R$ {a['top_rec']['tp50_net']['pnl_risk1k']:9.2f} PF={a['top_rec']['tp50_net']['profit_factor']:.2f} | "
                f"D1_Net Risco1k=R$ {a['top_rec']['d1_net']['pnl_risk1k']:9.2f}"
            )
            print(
                f"    B (legacy_hygiene): Acerto={b['view_hit_rate_pct']:5.1f}% | "
                f"TP50_Net Lote100=R$ {b['top_rec']['tp50_net']['pnl_lote100']:8.2f} "
                f"Risco1k=R$ {b['top_rec']['tp50_net']['pnl_risk1k']:9.2f} PF={b['top_rec']['tp50_net']['profit_factor']:.2f} | "
                f"D1_Net Risco1k=R$ {b['top_rec']['d1_net']['pnl_risk1k']:9.2f}"
            )

    print("\n>>> CONSOLIDADO OUT-OF-SAMPLE (VALE3 + BBAS3)")
    for cyc in ("MENSAL", "SEMANAL"):
        a = report["consolidated_oos"]["legacy_nse"][cyc]
        b = report["consolidated_oos"]["legacy_hygiene"][cyc]
        print(f"  [{cyc}]")
        print(f"    A (legacy_nse)    : Acerto={a['view_hit_rate_pct']:5.1f}% | TP50_Net Lote100=R$ {a['tp50_net']['pnl_lote100']:8.2f} Risco1k=R$ {a['tp50_net']['pnl_risk1k']:9.2f} PF={a['tp50_net']['profit_factor']:.2f}")
        print(f"    B (legacy_hygiene): Acerto={b['view_hit_rate_pct']:5.1f}% | TP50_Net Lote100=R$ {b['tp50_net']['pnl_lote100']:8.2f} Risco1k=R$ {b['tp50_net']['pnl_risk1k']:9.2f} PF={b['tp50_net']['profit_factor']:.2f}")

    print("\n>>> CONSOLIDADO GERAL (PETR4 + VALE3 + BBAS3)")
    for cyc in ("MENSAL", "SEMANAL"):
        a = report["consolidated_all"]["legacy_nse"][cyc]
        b = report["consolidated_all"]["legacy_hygiene"][cyc]
        print(f"  [{cyc}]")
        print(f"    A (legacy_nse)    : Acerto={a['view_hit_rate_pct']:5.1f}% | TP50_Net Lote100=R$ {a['tp50_net']['pnl_lote100']:8.2f} Risco1k=R$ {a['tp50_net']['pnl_risk1k']:9.2f} PF={a['tp50_net']['profit_factor']:.2f}")
        print(f"    B (legacy_hygiene): Acerto={b['view_hit_rate_pct']:5.1f}% | TP50_Net Lote100=R$ {b['tp50_net']['pnl_lote100']:8.2f} Risco1k=R$ {b['tp50_net']['pnl_risk1k']:9.2f} PF={b['tp50_net']['profit_factor']:.2f}")


if __name__ == "__main__":
    run_ab()
