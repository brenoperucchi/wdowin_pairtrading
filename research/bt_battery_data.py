# -*- coding: utf-8 -*-
"""
research/bt_battery_data.py
===========================
Pipeline de extração e preparação de dados nominais da B3 (2023–2026)
para os 10 ativos mais líquidos em opções, + OI causal de 2026 (Posi*.csv).
"""

from __future__ import annotations

import os
import re
import sys
import zipfile
from datetime import date

import pandas as pd
import requests

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

COTAHIST_DIR = os.path.join(PROJECT_ROOT, "data", "cotahist")
BATTERY_DIR = os.path.join(COTAHIST_DIR, "battery_4y")
GEX_DATA_DIR = os.path.join(PROJECT_ROOT, "gex", "data")

YEARS = [2023, 2024, 2025, 2026]

ASSETS_META = {
    "PETR4": {"opt_prefix": "PETR", "especi_prefix": "PN", "oi_ativo": "PETR"},
    "VALE3": {"opt_prefix": "VALE", "especi_prefix": "ON", "oi_ativo": "VALE"},
    "BOVA11": {"opt_prefix": "BOVA", "especi_prefix": "CI", "oi_ativo": "BOVA"},
    "BBAS3": {"opt_prefix": "BBAS", "especi_prefix": "ON", "oi_ativo": "BBAS"},
    "BBDC4": {"opt_prefix": "BBDC", "especi_prefix": "PN", "oi_ativo": "BBDC"},
    "ITUB4": {"opt_prefix": "ITUB", "especi_prefix": "PN", "oi_ativo": "ITUB"},
    "B3SA3": {"opt_prefix": "B3SA", "especi_prefix": "ON", "oi_ativo": "B3SA"},
    "MGLU3": {"opt_prefix": "MGLU", "especi_prefix": "ON", "oi_ativo": "MGLU"},
    "ABEV3": {"opt_prefix": "ABEV", "especi_prefix": "ON", "oi_ativo": "ABEV"},
    "CSAN3": {"opt_prefix": "CSAN", "especi_prefix": "ON", "oi_ativo": "CSAN"},
}

DATE_FILE_RE = re.compile(r"(\d{2})-(\d{2})-(\d{4})\.csv$", re.IGNORECASE)


def _fmt_yyyymmdd(s: str) -> str:
    return f"{s[0:4]}-{s[4:6]}-{s[6:8]}"


def download_cotahist_year(year: int) -> str:
    os.makedirs(COTAHIST_DIR, exist_ok=True)
    dest = os.path.join(COTAHIST_DIR, f"COTAHIST_A{year}.ZIP")
    if os.path.exists(dest) and os.path.getsize(dest) > 10_000_000:
        return dest
    url = f"https://bvmf.bmfbovespa.com.br/InstDados/SerHist/COTAHIST_A{year}.ZIP"
    print(f"[DATA] Baixando COTAHIST_A{year}.ZIP...", flush=True)
    with requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, stream=True, timeout=180) as r:
        r.raise_for_status()
        tmp = f"{dest}.part"
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 512):
                if chunk:
                    f.write(chunk)
        os.replace(tmp, dest)
    print(f"[DATA] COTAHIST_A{year}.ZIP salvo ({os.path.getsize(dest)/1024/1024:.2f} MB)", flush=True)
    return dest


def detect_splits_and_build_adj_closes(spot_df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """
    Detecta desdobramentos/grupamentos causais no spot diário (salto > 85% ou queda > 46% em 1 dia)
    e constrói a coluna `adj_close` apenas para indicadores técnicos (EMA/RSI/RV),
    preservando `close` nominal para casar com os strikes das opções.
    """
    df = spot_df.sort_values("date").drop_duplicates("date").reset_index(drop=True)
    closes = df["close"].astype(float).tolist()
    dates = df["date"].tolist()
    adj = list(closes)
    split_dates: list[str] = []

    for i in range(1, len(closes)):
        prev_c = closes[i - 1]
        cur_c = closes[i]
        if prev_c <= 0 or cur_c <= 0:
            continue
        ratio = cur_c / prev_c
        if ratio >= 1.85 or ratio <= 0.54:
            split_dates.append(dates[i])
            for j in range(0, i):
                adj[j] *= ratio

    df["adj_close"] = [round(x, 4) for x in adj]
    return df, split_dates


def prepare_4y_caches(force: bool = False) -> dict:
    os.makedirs(BATTERY_DIR, exist_ok=True)
    all_exist = all(
        os.path.exists(os.path.join(BATTERY_DIR, f"{sym}_spot_4y.pkl"))
        and os.path.exists(os.path.join(BATTERY_DIR, f"{sym}_opts_4y.pkl"))
        for sym in ASSETS_META
    )
    oi_pkl = os.path.join(BATTERY_DIR, "oi_2026_top10.pkl")
    splits_json = os.path.join(BATTERY_DIR, "splits_4y.json")

    if not force and all_exist and os.path.exists(oi_pkl) and os.path.exists(splits_json):
        import json
        with open(splits_json, "r", encoding="utf-8") as f:
            return json.load(f)

    zips = {yr: download_cotahist_year(yr) for yr in YEARS}

    spot_buckets: dict[str, list[dict]] = {sym: [] for sym in ASSETS_META}
    opt_buckets: dict[str, list[dict]] = {sym: [] for sym in ASSETS_META}
    pfx_to_sym = {cfg["opt_prefix"]: sym for sym, cfg in ASSETS_META.items()}

    for yr in YEARS:
        zpath = zips[yr]
        print(f"[DATA] Lendo {os.path.basename(zpath)}...", flush=True)
        with zipfile.ZipFile(zpath) as zf:
            with zf.open(zf.namelist()[0]) as f:
                for raw in f:
                    ln = raw.decode("latin1", errors="ignore")
                    if not ln.startswith("01"):
                        continue
                    cod = ln[12:24].strip()
                    tp = ln[24:27]
                    if tp == "010" and cod in spot_buckets:
                        px_close = int(ln[108:121]) / 100.0
                        if px_close <= 0:
                            continue
                        spot_buckets[cod].append(
                            {
                                "date": _fmt_yyyymmdd(ln[2:10]),
                                "open": int(ln[56:69]) / 100.0,
                                "high": int(ln[69:82]) / 100.0,
                                "low": int(ln[82:95]) / 100.0,
                                "close": px_close,
                                "vol": int(ln[170:188]) / 100.0,
                                "especi": ln[39:49].strip(),
                            }
                        )
                    elif tp in ("070", "080"):
                        sym = pfx_to_sym.get(cod[:4])
                        if sym is None:
                            continue
                        especi = ln[39:49].strip()
                        if not especi.startswith(ASSETS_META[sym]["especi_prefix"]):
                            continue
                        qty = int(ln[152:170])
                        px_close = int(ln[108:121]) / 100.0
                        if px_close <= 0 or qty < 100:
                            continue
                        opt_buckets[sym].append(
                            {
                                "date": _fmt_yyyymmdd(ln[2:10]),
                                "ticker": cod,
                                "typ": "CE" if tp == "070" else "PE",
                                "close": px_close,
                                "premed": int(ln[95:108]) / 100.0,
                                "totneg": int(ln[147:152]),
                                "qty": qty,
                                "vol": int(ln[170:188]) / 100.0,
                                "strike": int(ln[188:201]) / 100.0,
                                "expiry": _fmt_yyyymmdd(ln[202:210]),
                            }
                        )

    splits_summary = {}
    for sym in ASSETS_META:
        df_sp = pd.DataFrame(spot_buckets[sym])
        df_sp, sp_dates = detect_splits_and_build_adj_closes(df_sp)
        splits_summary[sym] = sp_dates
        df_sp.to_pickle(os.path.join(BATTERY_DIR, f"{sym}_spot_4y.pkl"))

        df_op = pd.DataFrame(opt_buckets[sym]).sort_values(["date", "expiry", "strike"]).reset_index(drop=True)
        df_op.to_pickle(os.path.join(BATTERY_DIR, f"{sym}_opts_4y.pkl"))
        print(
            f"[DATA] {sym:6s}: spot={len(df_sp):4d} pregoes | opts={len(df_op):7d} linhas | splits={sp_dates}",
            flush=True,
        )

    import json
    with open(splits_json, "w", encoding="utf-8") as f:
        json.dump(splits_summary, f, indent=2)

    # OI 2026 dos CSVs Posi*.csv
    print("[DATA] Extraindo OI 2026 para os 10 ativos...", flush=True)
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

    ativos = {cfg["oi_ativo"] for cfg in ASSETS_META.values()}
    usecols = [
        "Instrumento financeiro",
        "Ativo",
        "Segmento",
        "Quantidade coberta",
        "Quantidade descoberta",
        "Total de posições",
    ]
    oi_frames = []
    for d_iso, fpath in files:
        try:
            df = pd.read_csv(fpath, sep=";", skiprows=2, encoding="latin1", usecols=usecols, low_memory=False)
        except Exception:
            continue
        sub = df[df["Ativo"].isin(ativos) & df["Segmento"].isin(["EQUITY CALL", "EQUITY PUT"])].copy()
        if sub.empty:
            continue
        sub["date"] = d_iso
        sub["ativo"] = sub["Ativo"].astype(str).str.strip().str.upper()
        sub["typ"] = sub["Segmento"].map({"EQUITY CALL": "CE", "EQUITY PUT": "PE"})
        sub["ticker"] = sub["Instrumento financeiro"].astype(str).str.strip().str.upper()
        sub["oi"] = pd.to_numeric(sub["Total de posições"], errors="coerce").fillna(0.0)
        sub["cov"] = pd.to_numeric(sub["Quantidade coberta"], errors="coerce").fillna(0.0)
        sub["uncov"] = pd.to_numeric(sub["Quantidade descoberta"], errors="coerce").fillna(0.0)
        oi_frames.append(sub[["date", "ativo", "typ", "ticker", "oi", "cov", "uncov"]])

    df_oi = pd.concat(oi_frames, ignore_index=True) if oi_frames else pd.DataFrame()
    df_oi.to_pickle(oi_pkl)
    print(f"[DATA] OI 2026 consolidado: {len(df_oi)} linhas ({len(files)} arquivos)", flush=True)
    return splits_summary


if __name__ == "__main__":
    prepare_4y_caches(force=False)
