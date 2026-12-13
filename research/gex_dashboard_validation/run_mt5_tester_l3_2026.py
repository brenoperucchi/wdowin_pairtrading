# -*- coding: utf-8 -*-
"""
Compila MagicWalls_L3_AdaptiveLimit_WIN.mq5 (0 erros), sincroniza no terminal
de Strategy Tester (5DAC0E7DCAAAECC3D89822F8044C30A4), executa o Backtest real
no MetaTrader 5 (WIN$N, M1, Model=1: 1 Minute OHLC, 2026.01.02..2026.12.04),
faz o parse dos deals fechados do .htm e compara com o BT Python L3.
"""
from __future__ import annotations

import datetime
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
OUT_DIR = Path(__file__).resolve().parent / "mt5_tester_l3_2026"

APPDATA = Path(os.environ.get("APPDATA", r"C:\Users\ryzen\AppData\Roaming"))
TERM_BASE = APPDATA / "MetaQuotes" / "Terminal"
SRC_TERM = TERM_BASE / "D0E8209F77C8CF37AD8BF550E51FF075"
DST_TERM = TERM_BASE / "5DAC0E7DCAAAECC3D89822F8044C30A4"
COMMON_FILES = TERM_BASE / "Common" / "Files"

TESTER_EXE = Path(r"C:\Program Files\MetaTrader 5 Terminal - milhao - Copia\terminal64.exe")
METAEDITOR_CANDIDATES = [
    Path(r"C:\Program Files\MetaTrader 5\metaeditor64.exe"),
    Path(r"C:\Program Files\MetaTrader 5 Terminal\metaeditor64.exe"),
    Path(r"C:\Program Files\MetaTrader 5btg\metaeditor64.exe"),
]


def find_metaeditor() -> Path:
    for p in METAEDITOR_CANDIDATES:
        if p.is_file():
            return p
    raise FileNotFoundError("metaeditor64.exe não encontrado.")


def read_text_auto(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-16", "utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


def compile_l3_ea() -> Path:
    metaeditor = find_metaeditor()
    repo_sub = ROOT_DIR / "mt5" / "Experts" / "MagicWalls" / "MagicWalls_L3_AdaptiveLimit_WIN.mq5"
    repo_root_exp = ROOT_DIR / "mt5" / "Experts" / "MagicWalls_L3_AdaptiveLimit_WIN.mq5"
    shutil.copy2(repo_sub, repo_root_exp)

    # Sincroniza headers no terminal primário de compilação
    inc_src = ROOT_DIR / "mt5" / "Include"
    prim_mql5 = SRC_TERM / "MQL5"
    (prim_mql5 / "Include").mkdir(parents=True, exist_ok=True)
    for mqh in inc_src.glob("MagicWalls_*.mqh"):
        shutil.copy2(mqh, prim_mql5 / "Include" / mqh.name)

    dst_exp = prim_mql5 / "Experts" / "MagicWalls"
    dst_exp.mkdir(parents=True, exist_ok=True)
    dst_mq5 = dst_exp / repo_sub.name
    shutil.copy2(repo_sub, dst_mq5)

    log_fp = dst_exp / f"{repo_sub.name}.log"
    if log_fp.exists():
        log_fp.unlink()

    subprocess.run([str(metaeditor), f"/compile:{dst_mq5}", f"/log:{log_fp}"], check=False)
    log_txt = read_text_auto(log_fp) if log_fp.exists() else ""
    m = re.search(r"Result:\s*(\d+)\s+errors?,\s*(\d+)\s+warnings?", log_txt, flags=re.IGNORECASE)
    if not m:
        m = re.search(r"(\d+)\s+error\(s\),\s*(\d+)\s+warning\(s\)", log_txt, flags=re.IGNORECASE)
    if not m or int(m.group(1)) > 0:
        raise RuntimeError(f"Erro ao compilar {repo_sub.name}:\n{log_txt}")

    ex5_fp = dst_mq5.with_suffix(".ex5")
    if not ex5_fp.is_file():
        raise RuntimeError(f".ex5 não encontrado após compilação: {ex5_fp}")

    shutil.copy2(ex5_fp, ROOT_DIR / "mt5" / "Experts" / "MagicWalls" / ex5_fp.name)
    shutil.copy2(ex5_fp, ROOT_DIR / "mt5" / "Experts" / ex5_fp.name)
    print(f"[1/4] Compilado com sucesso (0 erros, {m.group(2)} warning(s)): {ex5_fp.name}")
    return ex5_fp


def safe_copy_bytes(src: Path, dst: Path) -> None:
    try:
        dst.write_bytes(src.read_bytes())
    except Exception:
        pass


def prepare_tester_terminal(ex5_fp: Path) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if not TESTER_EXE.is_file():
        raise FileNotFoundError(f"Terminal MT5 Tester não encontrado: {TESTER_EXE}")

    lu = DST_TERM / "liveupdate"
    if lu.exists():
        shutil.rmtree(lu, ignore_errors=True)

    # Perfil mínimo para arranque rápido no Tester
    min_prf = DST_TERM / "MQL5" / "Profiles" / "Charts" / "TesterMinimal"
    min_prf.mkdir(parents=True, exist_ok=True)
    for f in min_prf.iterdir():
        if f.is_file():
            f.unlink()
    (min_prf / "order.wnd").write_text("", encoding="utf-16")

    for cf in ("accounts.dat", "servers.dat", "common.ini"):
        sp = SRC_TERM / "config" / cf
        dp = DST_TERM / "config" / cf
        if sp.is_file():
            safe_copy_bytes(sp, dp)

    ini_p = DST_TERM / "config" / "common.ini"
    if ini_p.is_file():
        txt = ini_p.read_text(encoding="cp1252", errors="ignore")
        txt = re.sub(r"ProfileLast=.*", "ProfileLast=TesterMinimal", txt)
        ini_p.write_text(txt, encoding="cp1252")

    # Copia histórico WIN$N do terminal principal
    src_base = SRC_TERM / "bases" / "XPMT5-DEMO"
    dst_base = DST_TERM / "bases" / "XPMT5-DEMO"
    for sub in ("symbols", os.path.join("history", "WIN$N")):
        sd = src_base / sub
        dd = dst_base / sub
        if sd.is_dir():
            dd.mkdir(parents=True, exist_ok=True)
            for f in sd.iterdir():
                if f.is_file() and f.suffix.lower() in (".hcc", ".dat", ".sel"):
                    safe_copy_bytes(f, dd / f.name)

    # Instala headers + EA no terminal de Tester
    dst_inc = DST_TERM / "MQL5" / "Include"
    dst_exp_sub = DST_TERM / "MQL5" / "Experts" / "MagicWalls"
    dst_exp = DST_TERM / "MQL5" / "Experts"
    dst_inc.mkdir(parents=True, exist_ok=True)
    dst_exp_sub.mkdir(parents=True, exist_ok=True)

    for mqh in (ROOT_DIR / "mt5" / "Include").glob("MagicWalls_*.mqh"):
        shutil.copy2(mqh, dst_inc / mqh.name)

    mq5_repo = ROOT_DIR / "mt5" / "Experts" / "MagicWalls" / "MagicWalls_L3_AdaptiveLimit_WIN.mq5"
    shutil.copy2(mq5_repo, dst_exp_sub / mq5_repo.name)
    shutil.copy2(mq5_repo, dst_exp / mq5_repo.name)
    shutil.copy2(ex5_fp, dst_exp_sub / ex5_fp.name)
    shutil.copy2(ex5_fp, dst_exp / ex5_fp.name)

    # Confirma CSVs em Common\Files
    for fn in ("magicwalls_gex_win_history.csv", "magicwalls_adaptive_win_history.csv", "magicwalls_gex_win_daily.csv", "magicwalls_adaptive_win_daily.csv"):
        src_csv = ROOT_DIR / "mt5" / "Files" / fn
        if src_csv.is_file():
            shutil.copy2(src_csv, COMMON_FILES / fn)

    (DST_TERM / "magicwalls_bt").mkdir(parents=True, exist_ok=True)
    print(f"[2/4] Terminal Tester preparado: {DST_TERM.name}")


def run_mt5_backtest(from_date: str = "2026.01.02", to_date: str = "2026.12.04") -> Path:
    rep_rel = "magicwalls_bt\\L3_WIN_2026"
    rep_htm = DST_TERM / "magicwalls_bt" / "L3_WIN_2026.htm"
    if rep_htm.exists():
        rep_htm.unlink()

    set_path = DST_TERM / "magicwalls_bt" / "L3_WIN_2026.set"
    set_txt = "\n".join([
        "InpMagicNumber=88017",
        "InpBaseLots=1.0",
        "InpHighVolLotMode=0",
        "InpApproachBufPts=100.0",
        "InpMaxHoldMinutes=60",
        "InpMaxSlNormal=2",
        "InpMaxSlHighVol=1",
        "InpMaxDailyLoss=600.0",
        "InpEntryStartHHMM=09:15",
        "InpEntryEndHHMM=16:30",
        "InpFlatHHMM=17:20",
        "InpDrawLevels=false",
        "InpShowHud=false",
    ]) + "\n"
    set_path.write_text(set_txt, encoding="utf-16")

    ini_txt = "\n".join([
        "[Common]",
        "Login=92004051",
        "Server=XPMT5-DEMO",
        "[Tester]",
        r"Expert=MagicWalls\MagicWalls_L3_AdaptiveLimit_WIN.ex5",
        "ExpertParameters=magicwalls_bt\\L3_WIN_2026.set",
        "Symbol=WIN$N",
        "Period=M1",
        "Optimization=0",
        "Model=1",
        f"FromDate={from_date}",
        f"ToDate={to_date}",
        "ForwardMode=0",
        "Deposit=100000",
        "Currency=BRL",
        "Leverage=1",
        "ExecutionMode=0",
        "Visual=0",
        f"Report={rep_rel}",
        "ReplaceReport=1",
        "ShutdownTerminal=1",
        "",
    ])
    ini_path = DST_TERM / "run_l3_win_2026.ini"
    ini_path.write_text(ini_txt, encoding="cp1252")

    # Note: ExpertParameters looks inside MQL5\Profiles\Tester; copy .set there too just in case
    tester_prof = DST_TERM / "MQL5" / "Profiles" / "Tester"
    tester_prof.mkdir(parents=True, exist_ok=True)
    shutil.copy2(set_path, tester_prof / "L3_WIN_2026.set")
    ini_txt = ini_txt.replace("ExpertParameters=magicwalls_bt\\L3_WIN_2026.set", "ExpertParameters=L3_WIN_2026.set")
    ini_path.write_text(ini_txt, encoding="cp1252")

    print(f"[3/4] Executando MT5 Strategy Tester ({from_date}..{to_date}, WIN$N M1, Model=1)...")
    t0 = time.time()
    subprocess.run([str(TESTER_EXE), "/skipupdate", f"/config:{ini_path}"], check=False, timeout=180)
    dt = time.time() - t0

    if not rep_htm.is_file():
        # Copia logs do tester para diagnóstico
        log_dir = DST_TERM / "Tester" / "logs"
        logs = sorted(log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True) if log_dir.is_dir() else []
        tail_txt = read_text_auto(logs[0])[-2500:] if logs else "Sem logs"
        raise RuntimeError(f"Strategy Tester não gerou {rep_htm} ({dt:.1f}s).\nÚltimo log:\n{tail_txt}")

    dst_htm = OUT_DIR / "L3_WIN_2026.htm"
    shutil.copy2(rep_htm, dst_htm)
    print(f"      Relatório gerado em {dt:.1f}s -> {dst_htm} ({dst_htm.stat().st_size:,} bytes)")
    return dst_htm


def _cells(row_html: str) -> List[str]:
    return [html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row_html, re.S)]


def _parse_num(s: str) -> Optional[float]:
    s = s.replace("\xa0", "").replace(" ", "")
    m = re.match(r"-?[\d.,]+", s)
    if not m:
        return None
    t = m.group(0)
    if "," in t and "." in t:
        t = t.replace(",", "") if t.rfind(".") > t.rfind(",") else t.replace(".", "").replace(",", ".")
    elif "," in t:
        t = t.replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def parse_htm_positions(htm_path: Path) -> Tuple[pd.DataFrame, dict]:
    txt = read_text_auto(htm_path)
    deals = []
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", txt, re.S):
        x = _cells(r)
        # Tabela de Transações (Deals) do MT5
        if len(x) >= 13 and re.match(r"\d{4}\.\d{2}\.\d{2}", x[0]) and x[4].lower() in ("in", "out", "in/out"):
            dt_s = x[0]
            typ = x[3].lower()
            direction = x[4].lower()
            vol = _parse_num(x[5]) or 0.0
            px = _parse_num(x[6]) or 0.0
            comm = _parse_num(x[8]) or 0.0
            swap = _parse_num(x[9]) or 0.0
            prof = _parse_num(x[10]) or 0.0
            cm = x[12]
            deals.append((dt_s, typ, direction, vol, px, comm, swap, prof, cm))

    positions = []
    net = 0.0
    cur = None
    for dt_s, typ, direction, vol, px, comm, swap, prof, cm in deals:
        sgn = 1.0 if typ == "buy" else -1.0
        if direction == "in":
            if abs(net) < 1e-9:
                cur = {
                    "t_in": pd.Timestamp(dt_s.replace(".", "-")),
                    "date": dt_s[:10].replace(".", "-"),
                    "side": "BUY" if sgn > 0 else "SELL",
                    "px_in": px,
                    "lots": vol,
                    "comm_brl": comm + swap,
                    "gross_pnl_brl": prof,
                    "t_out": None,
                    "px_out": None,
                    "comment_in": cm,
                    "comment_out": "",
                }
            net += sgn * vol
        else:
            if cur is None:
                continue
            net += sgn * vol
            cur["comm_brl"] += comm + swap
            cur["gross_pnl_brl"] += prof
            cur["px_out"] = px
            cur["comment_out"] = cm
            if abs(net) < 1e-9:
                cur["t_out"] = pd.Timestamp(dt_s.replace(".", "-"))
                # Se MT5 não cobrou comissão (0), computa também coluna líquida c/ custo B3 R$2/1c
                cur["mt5_net_brl"] = round(cur["gross_pnl_brl"] + cur["comm_brl"], 2)
                b3_cost = 2.0 * cur["lots"] if abs(cur["comm_brl"]) < 0.01 else 0.0
                cur["net_b3_brl"] = round(cur["mt5_net_brl"] - b3_cost, 2)
                positions.append(cur)
                cur = None

    df_pos = pd.DataFrame(positions)
    summary_raw = {}
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", txt, re.S):
        x = _cells(r)
        if len(x) >= 2 and x[0] and len(x[0]) < 45:
            k = x[0].rstrip(":")
            if any(w in k for w in ("Lucro Líquido Total", "Total Net Profit", "Fator de Lucro", "Profit Factor", "Rebaixamento", "Drawdown", "Total de Negociações", "Total Trades")):
                summary_raw[k] = " | ".join(x[1:3]).strip()
    return df_pos, summary_raw


def compute_metrics(df: pd.DataFrame, col: str, total_days: int) -> dict:
    if df.empty:
        return {"trades": 0, "wr": 0.0, "pf": 0.0, "net_brl": 0.0, "dd_trade": 0.0, "dd_day": 0.0, "loss_streak": 0, "sharpe": 0.0, "pos_months": 0, "tot_months": 0}
    pnl = df[col].to_numpy(dtype=np.float64)
    wins = float(np.sum(pnl[pnl > 0]))
    losses = float(abs(np.sum(pnl[pnl < 0])))
    pf = wins / losses if losses > 0 else 99.0
    wr = float(np.mean(pnl > 0) * 100.0)
    tot = float(np.sum(pnl))

    eq = np.cumsum(pnl)
    eq0 = np.insert(eq, 0, 0.0)
    dd_tr = float(np.max(np.maximum.accumulate(eq0) - eq0))

    daily = df.groupby("date")[col].sum().to_numpy(dtype=np.float64)
    if total_days > len(daily):
        daily_full = np.concatenate([daily, np.zeros(total_days - len(daily))])
    else:
        daily_full = daily
    deq = np.cumsum(daily)
    deq0 = np.insert(deq, 0, 0.0)
    dd_day = float(np.max(np.maximum.accumulate(deq0) - deq0))
    std_d = float(np.std(daily_full, ddof=1)) if len(daily_full) > 1 else 0.0
    sharpe = float((np.mean(daily_full) / std_d) * math.sqrt(252.0)) if std_d > 1e-9 else 0.0

    streak = 0
    max_streak = 0
    for v in pnl:
        if v < 0:
            streak += 1
            if streak > max_streak:
                max_streak = streak
        elif v > 0:
            streak = 0

    df_m = df.copy()
    df_m["month"] = df_m["date"].str.slice(0, 7)
    sm = df_m.groupby("month")[col].sum()
    return {
        "trades": int(len(pnl)),
        "wr": round(wr, 1),
        "pf": round(pf, 2),
        "net_brl": round(tot, 1),
        "dd_trade": round(dd_tr, 1),
        "dd_day": round(dd_day, 1),
        "loss_streak": int(max_streak),
        "sharpe": round(sharpe, 2),
        "pos_months": int((sm > 0).sum()),
        "tot_months": int(len(sm)),
    }


def main() -> None:
    ex5_fp = compile_l3_ea()
    prepare_tester_terminal(ex5_fp)
    htm_path = run_mt5_backtest("2026.01.02", "2026.12.04")

    print("[4/4] Analisando deals do MT5 Strategy Tester e comparando com BT Python...")
    df_pos, raw_sum = parse_htm_positions(htm_path)
    df_pos.to_csv(OUT_DIR / "l3_mt5_trades_2026.csv", index=False)

    # Conta dias de pregão válidos no CSV adaptativo no intervalo
    df_ad = pd.read_csv(ROOT_DIR / "mt5" / "Files" / "magicwalls_adaptive_win_history.csv", sep=";")
    days_full = int(((df_ad["session_date"] >= "2026-01-02") & (df_ad["session_date"] <= "2026-12-03")).sum())
    days_is = int(((df_ad["session_date"] >= "2026-01-02") & (df_ad["session_date"] <= "2026-06-30")).sum())
    days_oos = int(((df_ad["session_date"] >= "2026-07-01") & (df_ad["session_date"] <= "2026-12-03")).sum())

    m_raw_full = compute_metrics(df_pos, "mt5_net_brl", days_full)
    m_b3_full = compute_metrics(df_pos, "net_b3_brl", days_full)
    m_b3_is = compute_metrics(df_pos[df_pos["date"] <= "2026-06-30"], "net_b3_brl", days_is) if not df_pos.empty else {}
    m_b3_oos = compute_metrics(df_pos[df_pos["date"] >= "2026-07-01"], "net_b3_brl", days_oos) if not df_pos.empty else {}

    # Carrega BT Python para comparação
    py_tr = pd.read_csv(ROOT_DIR / "research" / "gex_dashboard_validation" / "bt_mt5_limit_hybrid_trades_2026.csv")
    py_l3 = py_tr[(py_tr["asset"] == "WIN") & (py_tr["variant"] == "L3_LIMIT_DEEP_HV_W23")].copy()
    py_l3["brl_1c"] = py_l3["brl_1c"].astype(float)
    m_py_1c = compute_metrics(py_l3, "brl_1c", days_full)

    res = {
        "generated_at": datetime.datetime.now().isoformat(),
        "period": "2026-01-02..2026-12-03",
        "mt5_summary_raw": raw_sum,
        "mt5_raw_no_extra_cost": m_raw_full,
        "mt5_net_with_b3_cost": {"FULL": m_b3_full, "IS_H1": m_b3_is, "OOS_H2": m_b3_oos},
        "python_l3_1c_reference": m_py_1c,
    }
    (OUT_DIR / "l3_mt5_summary_2026.json").write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")

    md = [
        "# Backtest Real no MetaTrader 5 Strategy Tester — `L3_WIN` (2026)\n",
        f"EA: `MagicWalls_L3_AdaptiveLimit_WIN.mq5` (`Magic=88017`, `WIN$N`, `M1`, `Model=1: 1 Minute OHLC`, `InpBaseLots=1.0`, `2026.01.02..2026.12.04`)\n",
        "| Fonte / Métrica | Trades | WR % | PF | PnL Líquido (R$) | DD Trade (R$) | DD Diário (R$) | Loss Streak | Sharpe | Meses Pos |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :---: |",
        f"| **MT5 Tester (Bruto c/ Spread)** | {m_raw_full['trades']} | {m_raw_full['wr']}% | {m_raw_full['pf']} | {m_raw_full['net_brl']:+.1f} | {m_raw_full['dd_trade']:.1f} | {m_raw_full['dd_day']:.1f} | {m_raw_full['loss_streak']} | {m_raw_full['sharpe']} | {m_raw_full['pos_months']}/{m_raw_full['tot_months']} |",
        f"| **MT5 Tester (-Custo B3 R$2/1c)** | {m_b3_full['trades']} | {m_b3_full['wr']}% | {m_b3_full['pf']} | {m_b3_full['net_brl']:+.1f} | {m_b3_full['dd_trade']:.1f} | {m_b3_full['dd_day']:.1f} | {m_b3_full['loss_streak']} | {m_b3_full['sharpe']} | {m_b3_full['pos_months']}/{m_b3_full['tot_months']} |",
        f"| **MT5 Tester IS (Jan–Jun, c/ B3)** | {m_b3_is.get('trades',0)} | {m_b3_is.get('wr',0)}% | {m_b3_is.get('pf',0)} | {m_b3_is.get('net_brl',0):+.1f} | {m_b3_is.get('dd_trade',0):.1f} | {m_b3_is.get('dd_day',0):.1f} | {m_b3_is.get('loss_streak',0)} | {m_b3_is.get('sharpe',0)} | {m_b3_is.get('pos_months',0)}/{m_b3_is.get('tot_months',0)} |",
        f"| **MT5 Tester OOS (Jul–Dez, c/ B3)** | {m_b3_oos.get('trades',0)} | {m_b3_oos.get('wr',0)}% | {m_b3_oos.get('pf',0)} | {m_b3_oos.get('net_brl',0):+.1f} | {m_b3_oos.get('dd_trade',0):.1f} | {m_b3_oos.get('dd_day',0):.1f} | {m_b3_oos.get('loss_streak',0)} | {m_b3_oos.get('sharpe',0)} | {m_b3_oos.get('pos_months',0)}/{m_b3_oos.get('tot_months',0)} |",
        f"| **Python BT `L3` (1c uniforme)** | {m_py_1c['trades']} | {m_py_1c['wr']}% | {m_py_1c['pf']} | {m_py_1c['net_brl']:+.1f} | {m_py_1c['dd_trade']:.1f} | {m_py_1c['dd_day']:.1f} | {m_py_1c['loss_streak']} | {m_py_1c['sharpe']} | {m_py_1c['pos_months']}/{m_py_1c['tot_months']} |",
        "",
    ]
    (OUT_DIR / "L3_MT5_REPORT_2026.md").write_text("\n".join(md), encoding="utf-8")
    print("\n" + "\n".join(md))


if __name__ == "__main__":
    main()
