# -*- coding: utf-8 -*-
"""
research/bt_petr4_options_radar_2026.py
=======================================
Backtest causal 2026 do Radar de Estratégias de Opções B3 para PETR4.

Fontes 100% nominais e oficiais da B3:
  - Spot warm-up 2025: COTAHIST_A2025.ZIP (PETR4 vista, TPMERC=010)
  - Spot e Opções 2026: COTAHIST_A2026.ZIP (PETR4 vista + Opções PN TPMERC 070/080)
  - Open Interest causal (D-1): gex/data/Posi*.csv (Ativo=PETR, EQUITY CALL/PUT)

Ciclos avaliados (apenas estratégias de risco travado):
  - MENSAL: entrada ~12 du (10..15 du) antes de cada vencimento mensal de 2026
  - SEMANAL: entrada ~5 du (4..6 du) antes de cada vencimento semanal/curto de 2026

Regras de saída:
  - VENC_INTRINSIC: liquidação pelo valor intrínseco no fechamento do dia do vencimento (com strike ajustado)
  - CARRY_D1: encerramento a mercado no fechamento de D-1 antes do vencimento
  - TP50_D1: realização com >= 50% do lucro máximo (ou +50% do débito se lucro máx. ilimitado), senão D-1
"""

from __future__ import annotations

import csv
import gzip
import json
import math
import os
import re
import sys
import zipfile
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd
import requests

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from core.b3_options_strategy_radar import (
    B3OptionsStrategyRadar,
    SELIC_RATE,
    TRADING_DAYS_YEAR,
    bs_greeks,
    business_days_between,
    implied_vol_bs,
    is_monthly_expiry,
)

COTAHIST_DIR = os.path.join(PROJECT_ROOT, "data", "cotahist")
REPORTS_DIR = os.path.join(PROJECT_ROOT, "data", "reports")
GEX_DATA_DIR = os.path.join(PROJECT_ROOT, "gex", "data")

ZIP_2025 = os.path.join(COTAHIST_DIR, "COTAHIST_A2025.ZIP")
ZIP_2026 = os.path.join(COTAHIST_DIR, "COTAHIST_A2026.ZIP")
SPOT_2025_CSV = os.path.join(COTAHIST_DIR, "petr4_spot_2025.csv")
SPOT_2026_CSV = os.path.join(COTAHIST_DIR, "petr4_spot_2026.csv")
OPTS_2026_GZ = os.path.join(COTAHIST_DIR, "petr4_options_2026.csv.gz")
OI_2026_GZ = os.path.join(COTAHIST_DIR, "petr4_oi_2026.csv.gz")

SUMMARY_JSON = os.path.join(REPORTS_DIR, "bt_petr4_options_radar_2026_summary.json")
TRADES_CSV = os.path.join(REPORTS_DIR, "bt_petr4_options_radar_2026_trades.csv")

DATE_FILE_RE = re.compile(r"(\d{2})-(\d{2})-(\d{4})\.csv$", re.IGNORECASE)


def _download_if_missing(url: str, dest: str) -> None:
    if os.path.exists(dest) and os.path.getsize(dest) > 10_000_000:
        return
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    print(f"Baixando {os.path.basename(dest)}...", flush=True)
    with requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=180) as r:
        r.raise_for_status()
        tmp = f"{dest}.part"
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 512):
                if chunk:
                    f.write(chunk)
        os.replace(tmp, dest)


def _fmt_yyyymmdd(s: str) -> str:
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"


def prepare_cotahist_caches() -> None:
    os.makedirs(COTAHIST_DIR, exist_ok=True)
    _download_if_missing("https://bvmf.bmfbovespa.com.br/InstDados/SerHist/COTAHIST_A2025.ZIP", ZIP_2025)
    _download_if_missing("https://bvmf.bmfbovespa.com.br/InstDados/SerHist/COTAHIST_A2026.ZIP", ZIP_2026)

    if not os.path.exists(SPOT_2025_CSV):
        print("Extraindo petr4_spot_2025.csv...", flush=True)
        rows_25 = []
        with zipfile.ZipFile(ZIP_2025) as zf:
            with zf.open(zf.namelist()[0]) as f:
                for raw in f:
                    ln = raw.decode("latin1", errors="ignore")
                    if not ln.startswith("01"):
                        continue
                    if ln[12:24].strip() == "PETR4" and ln[24:27] == "010":
                        rows_25.append(
                            {
                                "date": _fmt_yyyymmdd(ln[2:10]),
                                "close": int(ln[108:121]) / 100.0,
                                "especi": ln[39:49].strip(),
                                "vol": int(ln[170:188]) / 100.0,
                            }
                        )
        pd.DataFrame(rows_25).sort_values("date").to_csv(SPOT_2025_CSV, index=False)

    if not os.path.exists(SPOT_2026_CSV) or not os.path.exists(OPTS_2026_GZ):
        print("Extraindo petr4_spot_2026.csv e petr4_options_2026.csv.gz...", flush=True)
        spot_rows = []
        opt_rows = []
        with zipfile.ZipFile(ZIP_2026) as zf:
            with zf.open(zf.namelist()[0]) as f:
                for raw in f:
                    ln = raw.decode("latin1", errors="ignore")
                    if not ln.startswith("01"):
                        continue
                    codneg = ln[12:24].strip()
                    tpmerc = ln[24:27]
                    if codneg == "PETR4" and tpmerc == "010":
                        spot_rows.append(
                            {
                                "date": _fmt_yyyymmdd(ln[2:10]),
                                "close": int(ln[108:121]) / 100.0,
                                "especi": ln[39:49].strip(),
                                "vol": int(ln[170:188]) / 100.0,
                            }
                        )
                    elif codneg.startswith("PETR") and tpmerc in ("070", "080"):
                        especi = ln[39:49].strip()
                        if not especi.startswith("PN"):
                            continue
                        opt_rows.append(
                            {
                                "date": _fmt_yyyymmdd(ln[2:10]),
                                "ticker": codneg,
                                "typ": "CE" if tpmerc == "070" else "PE",
                                "close": int(ln[108:121]) / 100.0,
                                "premed": int(ln[95:108]) / 100.0,
                                "totneg": int(ln[147:152]),
                                "qty": int(ln[152:170]),
                                "vol": int(ln[170:188]) / 100.0,
                                "strike": int(ln[188:201]) / 100.0,
                                "expiry": _fmt_yyyymmdd(ln[202:210]),
                            }
                        )
        pd.DataFrame(spot_rows).sort_values("date").to_csv(SPOT_2026_CSV, index=False)
        pd.DataFrame(opt_rows).sort_values(["date", "expiry", "strike"]).to_csv(
            OPTS_2026_GZ, index=False, compression="gzip"
        )


def prepare_oi_cache() -> None:
    if os.path.exists(OI_2026_GZ) and os.path.getsize(OI_2026_GZ) > 100_000:
        return
    print("Extraindo petr4_oi_2026.csv.gz dos CSVs da B3...", flush=True)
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

    frames = []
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
        sub = df[(df["Ativo"] == "PETR") & (df["Segmento"].isin(["EQUITY CALL", "EQUITY PUT"]))].copy()
        if sub.empty:
            continue
        sub["date"] = d_iso
        sub["ticker"] = sub["Instrumento financeiro"].astype(str).str.strip().str.upper()
        sub["oi"] = pd.to_numeric(sub["Total de posições"], errors="coerce").fillna(0.0)
        sub["cov"] = pd.to_numeric(sub["Quantidade coberta"], errors="coerce").fillna(0.0)
        sub["uncov"] = pd.to_numeric(sub["Quantidade descoberta"], errors="coerce").fillna(0.0)
        frames.append(sub[["date", "ticker", "oi", "cov", "uncov"]])

    out_df = pd.concat(frames, ignore_index=True)
    out_df.to_csv(OI_2026_GZ, index=False, compression="gzip")


def load_data():
    prepare_cotahist_caches()
    prepare_oi_cache()

    s25 = pd.read_csv(SPOT_2025_CSV)
    s26 = pd.read_csv(SPOT_2026_CSV)
    spot_all = pd.concat([s25, s26], ignore_index=True).drop_duplicates("date").sort_values("date").reset_index(drop=True)

    opts = pd.read_csv(OPTS_2026_GZ)
    oi_df = pd.read_csv(OI_2026_GZ)

    # Indexação rápida
    spot_map = dict(zip(spot_all["date"], spot_all["close"]))
    dates_2026 = sorted(s26["date"].unique().tolist())

    opts_by_date: dict[str, pd.DataFrame] = {
        d: g for d, g in opts.groupby("date", sort=False)
    }
    # Lookup de preço e strike vigente em qualquer data (para marcação diária)
    opt_quote_lookup: dict[tuple[str, str], tuple[float, float]] = {}
    for row in opts[["date", "ticker", "close", "strike"]].itertuples(index=False):
        opt_quote_lookup[(row.date, row.ticker)] = (float(row.close), float(row.strike))

    oi_dates = sorted(oi_df["date"].unique().tolist())
    oi_by_date: dict[str, dict[str, tuple[float, float, float]]] = {}
    for d, g in oi_df.groupby("date", sort=False):
        oi_by_date[d] = {
            r.ticker: (float(r.oi), float(r.cov), float(r.uncov))
            for r in g[["ticker", "oi", "cov", "uncov"]].itertuples(index=False)
        }

    return spot_all, spot_map, dates_2026, opts_by_date, opt_quote_lookup, oi_dates, oi_by_date


def build_causal_radar_payload(
    radar: B3OptionsStrategyRadar,
    t_iso: str,
    target_exp: str,
    spot_all: pd.DataFrame,
    opts_by_date: dict[str, pd.DataFrame],
    oi_dates: list[str],
    oi_by_date: dict[str, dict[str, tuple[float, float, float]]],
) -> dict | None:
    df_day = opts_by_date.get(t_iso)
    if df_day is None or df_day.empty:
        return None

    hist_closes = spot_all[spot_all["date"] <= t_iso]["close"].tolist()
    if len(hist_closes) < 55:
        return None
    spot = float(hist_closes[-1])

    # OI estritamente causal: último pregão de OI < t_iso (publicação D+1 da B3)
    prev_oi_candidates = [d for d in oi_dates if d < t_iso]
    cur_oi_date = prev_oi_candidates[-1] if prev_oi_candidates else None
    prev2_oi_date = prev_oi_candidates[-2] if len(prev_oi_candidates) >= 2 else None
    cur_oi_map = oi_by_date.get(cur_oi_date, {}) if cur_oi_date else {}
    prev_oi_map = oi_by_date.get(prev2_oi_date, {}) if prev2_oi_date else {}

    t_dt = date.fromisoformat(t_iso)
    exp_dt = date.fromisoformat(target_exp)
    bdays = business_days_between(t_dt, exp_dt)
    if bdays <= 0:
        return None
    t_years = bdays / TRADING_DAYS_YEAR
    dte_cal = (exp_dt - t_dt).days

    # Dia anterior para PChange das opções
    prev_opt_df = None
    prev_spot_dates = spot_all[spot_all["date"] < t_iso]["date"].tolist()
    if prev_spot_dates:
        prev_opt_df = opts_by_date.get(prev_spot_dates[-1])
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
        buckets: dict[tuple[float, str], list[dict]] = {}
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

        grid: dict[float, dict] = {}
        for (k, typ), items in buckets.items():
            items.sort(key=lambda x: (x["openInterest"], x["volume"]), reverse=True)
            slot = grid.setdefault(k, {"ce": {}, "pe": {}})
            slot["ce" if typ == "CE" else "pe"] = items[0]
        return grid

    grid = _grid_for_exp(target_exp, t_years)
    if len(grid) < 5:
        return None

    exp_dates = sorted({e for e in df_day["expiry"].unique().tolist() if e >= t_iso})

    # Term structure IV: próximo mensal >= 10 du diferente de target_exp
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
        "symbol": "PETR4",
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
    oi_meta = {"oi_date": cur_oi_date, "oi_prev_date": prev2_oi_date}
    try:
        return radar._build_analysis_payload(raw, oi_meta, [])
    except Exception:
        return None


def compute_strategy_value(
    strat: dict,
    d_iso: str,
    exp_iso: str,
    spot_d: float,
    latest_strikes: dict[str, float],
    opt_quote_lookup: dict[tuple[str, str], tuple[float, float]],
    atm_iv: float,
) -> float:
    """Valor de marcação a mercado (ou liquidação no vencimento) por 1 opção."""
    d_dt = date.fromisoformat(d_iso)
    exp_dt = date.fromisoformat(exp_iso)
    rem_bdays = business_days_between(d_dt, exp_dt)
    rem_t = rem_bdays / TRADING_DAYS_YEAR

    total = 0.0
    for leg in strat["legs"]:
        tk = leg["ticker"]
        typ = leg["type"]
        q = opt_quote_lookup.get((d_iso, tk))
        if q is not None:
            px, adj_k = q
            latest_strikes[tk] = adj_k
        else:
            adj_k = latest_strikes.get(tk, leg["strike"])
            if d_iso >= exp_iso or rem_bdays <= 0:
                px = max(0.0, (spot_d - adj_k) if typ == "CE" else (adj_k - spot_d))
            else:
                iv = leg.get("iv") or atm_iv or 30.0
                px = bs_greeks(spot_d, adj_k, rem_t, iv, typ)["bs_price"]

        sign = 1.0 if leg["action"] == "BUY" else -1.0
        total += sign * px
    return total


def slippage_and_fees_per_opt(strat: dict, exit_leg_prices: list[float] | None = None) -> float:
    """
    Custo conservador por 1 unidade de estrutura (entrada + saída):
      - Slippage por perna por ponta: max(R$ 0,02, 2,5% do prêmio)
      - Emolumentos B3: ~0,06% sobre o financeiro movimentado
    """
    cost = 0.0
    for idx, leg in enumerate(strat["legs"]):
        p_in = float(leg["price"])
        p_out = float(exit_leg_prices[idx]) if exit_leg_prices else p_in
        slip_in = max(0.02, 0.025 * p_in)
        slip_out = max(0.02, 0.025 * p_out) if p_out > 0.01 else 0.0
        fees = 0.0006 * (p_in + p_out)
        cost += slip_in + slip_out + fees
    return cost


def simulate_trade(
    strat: dict,
    entry_date: str,
    exp_date: str,
    dates_2026: list[str],
    spot_map: dict[str, float],
    opt_quote_lookup: dict[tuple[str, str], tuple[float, float]],
    atm_iv: float,
) -> dict:
    entry_val = sum((1.0 if l["action"] == "BUY" else -1.0) * l["price"] for l in strat["legs"])
    latest_strikes = {l["ticker"]: float(l["strike"]) for l in strat["legs"]}

    # Dias entre entrada+1 e vencimento
    path_dates = [d for d in dates_2026 if entry_date < d <= exp_date]
    if not path_dates:
        return {}

    d1_date = path_dates[-2] if len(path_dates) >= 2 else path_dates[-1]
    exp_close_date = path_dates[-1]

    # Target TP 50%
    if strat["unit"] == "CREDIT":
        tp_target = 0.50 * float(strat["maxProfit"] or strat["net"])
    else:
        if strat["maxProfit"] is not None:
            tp_target = 0.50 * float(strat["maxProfit"])
        else:
            tp_target = 0.50 * float(strat["net"])

    tp_hit_date = None
    tp_pnl_gross = None
    d1_pnl_gross = None
    venc_pnl_gross = None

    for d in path_dates:
        sp = spot_map.get(d)
        if sp is None:
            continue
        # Atualiza strikes ajustados e calcula valor
        val_d = compute_strategy_value(strat, d, exp_date, sp, latest_strikes, opt_quote_lookup, atm_iv)
        # Se for exatamente o dia do vencimento, computa também liquidação intrínseca pura
        if d == exp_close_date:
            intr_val = 0.0
            for leg in strat["legs"]:
                adj_k = latest_strikes.get(leg["ticker"], leg["strike"])
                intr = max(0.0, (sp - adj_k) if leg["type"] == "CE" else (adj_k - sp))
                intr_val += (1.0 if leg["action"] == "BUY" else -1.0) * intr
            venc_pnl_gross = intr_val - entry_val

        pnl_d = val_d - entry_val
        if d == d1_date:
            d1_pnl_gross = pnl_d

        if tp_hit_date is None and d <= d1_date and pnl_d >= tp_target:
            tp_hit_date = d
            tp_pnl_gross = pnl_d

    if d1_pnl_gross is None:
        d1_pnl_gross = venc_pnl_gross or 0.0
    if venc_pnl_gross is None:
        venc_pnl_gross = d1_pnl_gross
    if tp_pnl_gross is None:
        tp_pnl_gross = d1_pnl_gross
        tp_hit_date = d1_date

    # Slippage conservador (no vencimento intrínseco, saída não paga spread de livro para opções que viram pó)
    cost_carry = slippage_and_fees_per_opt(strat)
    max_risk_per_opt = float(strat["maxLoss"] or strat["net"] or 0.5)
    max_risk_per_opt = max(max_risk_per_opt, 0.05)

    return {
        "entry_val": round(entry_val, 4),
        "max_risk_opt": round(max_risk_per_opt, 4),
        "d1_date": d1_date,
        "tp_date": tp_hit_date,
        "venc_gross": round(venc_pnl_gross, 4),
        "venc_net": round(venc_pnl_gross - cost_carry, 4),
        "d1_gross": round(d1_pnl_gross, 4),
        "d1_net": round(d1_pnl_gross - cost_carry, 4),
        "tp50_gross": round(tp_pnl_gross, 4),
        "tp50_net": round(tp_pnl_gross - cost_carry, 4),
        "cost_opt": round(cost_carry, 4),
    }


def select_cycles(dates_2026: list[str], opts_by_date: dict[str, pd.DataFrame], spot_all: pd.DataFrame) -> dict[str, list[tuple[str, str, int]]]:
    """Retorna ciclos MENSAL e SEMANAL já expirados até 2026-12-11."""
    # Descobre todos os vencimentos de opções PN de PETR4 em 2026 com liquidez real
    all_exps = set()
    for d in dates_2026:
        df = opts_by_date.get(d)
        if df is not None and not df.empty:
            exps_ok = df[df["qty"] >= 500]["expiry"].unique().tolist()
            for e in exps_ok:
                if "2026-01-15" <= e <= "2026-12-11":
                    all_exps.add(e)

    sorted_exps = sorted(all_exps)
    valid_dates = [d for d in dates_2026 if len(spot_all[spot_all["date"] <= d]) >= 55]

    mensal: list[tuple[str, str, int]] = []
    semanal: list[tuple[str, str, int]] = []

    for exp_iso in sorted_exps:
        exp_dt = date.fromisoformat(exp_iso)
        if is_monthly_expiry(exp_dt):
            cands = []
            for d in valid_dates:
                if d >= exp_iso:
                    continue
                bd = business_days_between(date.fromisoformat(d), exp_dt)
                if 10 <= bd <= 15:
                    cands.append((abs(bd - 12), d, bd))
            if cands:
                cands.sort()
                mensal.append((cands[0][1], exp_iso, cands[0][2]))

        # Para semanal, considera todo vencimento com janela curta 4..6 du
        cands_w = []
        for d in valid_dates:
            if d >= exp_iso:
                continue
            bd = business_days_between(date.fromisoformat(d), exp_dt)
            if 4 <= bd <= 6:
                cands_w.append((abs(bd - 5), d, bd))
        if cands_w:
            cands_w.sort()
            semanal.append((cands_w[0][1], exp_iso, cands_w[0][2]))

    return {"MENSAL": mensal, "SEMANAL": semanal}


def summarize_trades(rows: list[dict], metric_col: str) -> dict:
    if not rows:
        return {"trades": 0}
    pnls_100 = [r[metric_col] * 100.0 for r in rows]
    pnls_1k = [r[metric_col] * (1000.0 / r["max_risk_opt"]) for r in rows]

    wins = sum(1 for x in pnls_100 if x > 0)
    gross_pos = sum(x for x in pnls_1k if x > 0)
    gross_neg = abs(sum(x for x in pnls_1k if x < 0))
    pf = round(gross_pos / gross_neg, 2) if gross_neg > 0 else (99.0 if gross_pos > 0 else 0.0)

    eq = 0.0
    peak = 0.0
    max_dd_1k = 0.0
    for x in pnls_1k:
        eq += x
        peak = max(peak, eq)
        max_dd_1k = min(max_dd_1k, eq - peak)

    eq100 = 0.0
    pk100 = 0.0
    max_dd_100 = 0.0
    for x in pnls_100:
        eq100 += x
        pk100 = max(pk100, eq100)
        max_dd_100 = min(max_dd_100, eq100 - pk100)

    return {
        "trades": len(rows),
        "win_rate_pct": round((wins / len(rows)) * 100.0, 1),
        "pnl_lote100": round(sum(pnls_100), 2),
        "max_dd_lote100": round(max_dd_100, 2),
        "pnl_risk1k": round(sum(pnls_1k), 2),
        "max_dd_risk1k": round(max_dd_1k, 2),
        "profit_factor": pf,
        "avg_ret_on_risk_pct": round((sum(pnls_1k) / (len(rows) * 1000.0)) * 100.0, 2),
    }


def main():
    os.makedirs(REPORTS_DIR, exist_ok=True)
    spot_all, spot_map, dates_2026, opts_by_date, opt_quote_lookup, oi_dates, oi_by_date = load_data()
    print(
        f"Dados carregados: spot 2025+2026={len(spot_all)} pregoes | dates_2026={len(dates_2026)} | oi_dates={len(oi_dates)}",
        flush=True,
    )

    cycles = select_cycles(dates_2026, opts_by_date, spot_all)
    print(f"Ciclos identificados: MENSAL={len(cycles['MENSAL'])} | SEMANAL={len(cycles['SEMANAL'])}", flush=True)

    radar = B3OptionsStrategyRadar()
    all_trade_records: list[dict[str, Any]] = []
    view_records: list[dict[str, Any]] = []

    for cycle_name, cycle_list in cycles.items():
        for entry_date, exp_date, bdays in cycle_list:
            payload = build_causal_radar_payload(
                radar, entry_date, exp_date, spot_all, opts_by_date, oi_dates, oi_by_date
            )
            if not payload:
                continue

            spot_entry = payload["spot"]
            spot_exp = spot_map.get(exp_date, spot_entry)
            ret_pct = ((spot_exp / spot_entry) - 1.0) * 100.0
            view = payload["view"]
            em_pct = payload["em_pct"]

            # Acurácia do viés
            view_hit = None
            if view == "bullish":
                view_hit = ret_pct > 0
            elif view == "bearish":
                view_hit = ret_pct < 0
            elif view == "neutral":
                view_hit = abs(ret_pct) <= max(em_pct, 2.0)
            elif view == "volatile":
                view_hit = abs(ret_pct) >= em_pct * 0.85

            view_records.append(
                {
                    "cycle": cycle_name,
                    "entry_date": entry_date,
                    "expiry": exp_date,
                    "bdays": bdays,
                    "spot_entry": spot_entry,
                    "spot_exp": spot_exp,
                    "ret_pct": round(ret_pct, 2),
                    "em_pct": em_pct,
                    "view": view,
                    "confidence": payload["confidence"],
                    "pcr": payload["pcr"],
                    "atm_iv": payload["atm_iv"],
                    "view_hit": view_hit,
                }
            )

            # Apenas risco travado (excluindo vendas descobertas e lançamento coberto)
            defined_strats = [
                s for s in payload["strategies"] if s.get("defined_risk") and s.get("key") != "covered_call"
            ]
            spreads_only = [
                s for s in defined_strats if s.get("key") not in ("long_call", "protective_put")
            ]

            top_rec_key = defined_strats[0]["key"] if defined_strats else None
            top_spread_key = spreads_only[0]["key"] if spreads_only else None

            for st in defined_strats:
                sim = simulate_trade(
                    st, entry_date, exp_date, dates_2026, spot_map, opt_quote_lookup, payload["atm_iv"]
                )
                if not sim:
                    continue
                all_trade_records.append(
                    {
                        "cycle": cycle_name,
                        "entry_date": entry_date,
                        "expiry": exp_date,
                        "bdays": bdays,
                        "spot_entry": spot_entry,
                        "spot_exp": spot_exp,
                        "ret_pct": round(ret_pct, 2),
                        "view": view,
                        "confidence": payload["confidence"],
                        "strategy_key": st["key"],
                        "strategy_name": st["name"],
                        "fit": st["fit"],
                        "unit": st["unit"],
                        "net_opt": st["net"],
                        "legs_desc": " | ".join(
                            f"{l['action']} {l['ticker']}@{l['strike']}({l['price']})" for l in st["legs"]
                        ),
                        "is_top_rec": st["key"] == top_rec_key,
                        "is_top_spread": st["key"] == top_spread_key,
                        **sim,
                    }
                )

    df_trades = pd.DataFrame(all_trade_records)
    df_trades.to_csv(TRADES_CSV, index=False)

    # Monta resumo estruturado
    summary: dict[str, Any] = {
        "cycles_count": {k: len(v) for k, v in cycles.items()},
        "view_accuracy": {},
        "portfolios": {},
        "by_strategy": {},
    }

    df_views = pd.DataFrame(view_records)
    for cyc in ("MENSAL", "SEMANAL"):
        sub_v = df_views[df_views["cycle"] == cyc]
        acc_by_view = {}
        for vw, g in sub_v.groupby("view"):
            hits = [bool(x) for x in g["view_hit"] if x is not None]
            acc_by_view[vw] = {
                "count": len(g),
                "hit_rate_pct": round((sum(hits) / len(hits)) * 100.0, 1) if hits else None,
                "avg_ret_pct": round(float(g["ret_pct"].mean()), 2),
            }
        all_hits = [bool(x) for x in sub_v["view_hit"] if x is not None]
        summary["view_accuracy"][cyc] = {
            "total": len(sub_v),
            "overall_hit_rate_pct": round((sum(all_hits) / len(all_hits)) * 100.0, 1) if all_hits else None,
            "by_view": acc_by_view,
        }

        sub_t = df_trades[df_trades["cycle"] == cyc]
        top_rec = sub_t[sub_t["is_top_rec"]].to_dict("records")
        top_spr = sub_t[sub_t["is_top_spread"]].to_dict("records")

        summary["portfolios"][cyc] = {
            "top_rec": {
                m: summarize_trades(top_rec, m)
                for m in ("d1_gross", "d1_net", "tp50_gross", "tp50_net", "venc_gross", "venc_net")
            },
            "top_spread": {
                m: summarize_trades(top_spr, m)
                for m in ("d1_gross", "d1_net", "tp50_gross", "tp50_net", "venc_gross", "venc_net")
            },
        }

        strat_map = {}
        for skey, g in sub_t.groupby("strategy_key"):
            recs = g.to_dict("records")
            strat_map[skey] = {
                "d1_gross": summarize_trades(recs, "d1_gross"),
                "d1_net": summarize_trades(recs, "d1_net"),
                "tp50_net": summarize_trades(recs, "tp50_net"),
                "venc_net": summarize_trades(recs, "venc_net"),
            }
        summary["by_strategy"][cyc] = strat_map

    with open(SUMMARY_JSON, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("\n=== ACURÁCIA DO VIÉS DO RADAR (PETR4 2026) ===")
    for cyc, vinfo in summary["view_accuracy"].items():
        print(f"{cyc} (n={vinfo['total']}): Acerto geral = {vinfo['overall_hit_rate_pct']}% | {vinfo['by_view']}")

    print("\n=== CARTEIRAS DO RADAR (APENAS RISCO TRAVADO) ===")
    for cyc in ("MENSAL", "SEMANAL"):
        print(f"\n--- {cyc} ---")
        for pname, label in (("top_rec", "Top #1 Recomendada"), ("top_spread", "Top #1 Spread Travado")):
            print(f"  {label}:")
            for mode in ("d1_gross", "d1_net", "tp50_gross", "tp50_net", "venc_net"):
                st = summary["portfolios"][cyc][pname][mode]
                print(
                    f"    {mode:10s} | trades={st['trades']:2d} | WR={st['win_rate_pct']:5.1f}% | "
                    f"Lote100=R$ {st['pnl_lote100']:8.2f} (DD {st['max_dd_lote100']:8.2f}) | "
                    f"Risco1k=R$ {st['pnl_risk1k']:9.2f} (DD {st['max_dd_risk1k']:8.2f}) | PF={st['profit_factor']:.2f}"
                )

    print("\n=== BREAKDOWN POR ESTRATÉGIA (TP50 Líquido vs D-1 Líquido) ===")
    for cyc in ("MENSAL", "SEMANAL"):
        print(f"\n--- {cyc} ---")
        for skey, sdict in sorted(summary["by_strategy"][cyc].items()):
            tp = sdict["tp50_net"]
            d1 = sdict["d1_net"]
            print(
                f"  {skey:18s} | n={tp['trades']:2d} | "
                f"TP50_Net: WR={tp['win_rate_pct']:5.1f}% Risco1k=R${tp['pnl_risk1k']:8.2f} PF={tp['profit_factor']:4.2f} | "
                f"D1_Net: WR={d1['win_rate_pct']:5.1f}% Risco1k=R${d1['pnl_risk1k']:8.2f} PF={d1['profit_factor']:4.2f}"
            )

    print("\n=== AMOSTRA DE 5 TRADES TOP #1 SPREAD (AUDITORIA) ===")
    sample_top = df_trades[df_trades["is_top_spread"]].head(5)
    for row in sample_top.itertuples(index=False):
        print(
            f"  [{row.cycle}] {row.entry_date}->{row.expiry} ({row.bdays}du) spot={row.spot_entry}->{row.spot_exp} "
            f"| {row.view} | {row.strategy_key} | {row.legs_desc} | risk={row.max_risk_opt} | "
            f"d1_net={row.d1_net} tp50_net={row.tp50_net} venc_net={row.venc_net}"
        )


if __name__ == "__main__":
    main()
