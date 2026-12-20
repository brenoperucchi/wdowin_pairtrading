# -*- coding: utf-8 -*-
"""Gravador diário dos negócios da XP (WIN e WDO), SOMENTE LEITURA (B-2).

- Conecta só no terminal de teste "milhao - Copia" (conta 92004051). Aborta em qualquer outro.
- Nunca envia ordens: usa apenas copy_ticks_range / symbol_select / symbol_info.
- Para cada dia útil B3 dos últimos N dias corridos (padrão 14) ainda não salvo, grava:
    ticks/{CONTRATO}_{AAAA-MM-DD}.npz   negócios crus: time_msc, preço, volume, flags
    m5/{ATIVO}_{AAAA-MM-DD}_{CONTRATO}.csv         barras M5 com e sem leilão
- Contrato: testa o vigente e o próximo (nunca WIN$N/WDO$N). Grava todos que tiverem negócios.
- Leilão (regra da Pesquisa, 19/12): abertura = negócios no 1º milissegundo do dia (WIN e WDO);
  fechamento = WIN a partir de 18:25.
- O dia de hoje só é salvo depois das 18:45 (pregão fechado).
Horários: os do servidor (horário da B3), como nos scripts da Pesquisa.
"""

import argparse
import datetime as dt
import json
import os
import sys

import MetaTrader5 as mt5
import numpy as np

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

try:
    from gex.engine.mt5_prices import _is_b3_business_day
except Exception:

    def _is_b3_business_day(d):
        return d.weekday() < 5


COPIA = r"C:\Program Files\MetaTrader 5 Terminal - milhao - Copia\terminal64.exe"
LOGIN = 92004051
DEFAULT_OUT_DIR = os.getenv(
    "MW_XP_TICKS_DIR",
    r"C:\Users\ryzen\OpenBot\Shared\projetos\wdo_win_pair_trading\dados_fluxo_xp",
)
UTC = dt.timezone.utc
CODES = "FGHJKMNQUVXZ"


def log_msg(log_path: str, msg: str) -> None:
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line)
    with open(log_path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def candidates(asset: str, day: dt.date) -> list[str]:
    """Contratos vigente e próximo para a data. WIN: meses pares; WDO: todos."""
    out: list[str] = []
    for k in range(0, 4):
        m = (day.month - 1 + k) % 12 + 1
        y = day.year + (day.month - 1 + k) // 12
        if asset == "WIN" and m % 2:
            continue
        out.append(f"{asset}{CODES[m - 1]}{y % 100:02d}")
    return out[:3]


def connect() -> None:
    if not mt5.initialize(path=COPIA, timeout=90000):
        raise SystemExit(f"ERRO initialize: {mt5.last_error()}")
    ti, ai = mt5.terminal_info(), mt5.account_info()
    if ti is None or "milhao - Copia" not in ti.path or ai is None or ai.login != LOGIN:
        mt5.shutdown()
        raise SystemExit(f"ERRO terminal/conta inesperados: {ti and ti.path} {ai and ai.login}")


def aggregate(asset: str, tk) -> tuple[list[tuple], float, float]:
    B, S = int(mt5.TICK_FLAG_BUY), int(mt5.TICK_FLAG_SELL)
    f = tk["flags"].astype(np.int64)
    v = tk["volume_real"].astype(float)
    v = np.where(v > 0, v, tk["volume"].astype(float))
    ms = tk["time_msc"].astype(np.int64)
    b, s = (f & B) != 0, (f & S) != 0
    bo, so, both = b & ~s, s & ~b, b & s
    sec = (ms // 1000) % 86400
    hhmm = (sec // 3600) * 100 + (sec % 3600) // 60
    auction = ms == ms.min()
    if asset == "WIN":
        auction |= hhmm >= 1825
    bar = (sec // 300) * 300
    rows = []
    for k in np.unique(bar):
        m = bar == k
        mc = m & ~auction
        rows.append(
            (
                int(k),
                v[m & bo].sum(),
                v[m & so].sum(),
                v[m & both].sum(),
                v[m].sum(),
                v[mc & bo].sum(),
                v[mc & so].sum(),
                v[mc].sum(),
            )
        )
    return rows, float(v[auction].sum()), float(v.sum())


def save_day(asset: str, sym: str, day: dt.date, tk, ticks_dir: str, m5_dir: str) -> tuple[int, float, float]:
    np.savez_compressed(
        os.path.join(ticks_dir, f"{sym}_{day}.npz"),
        time_msc=tk["time_msc"],
        last=tk["last"],
        volume_real=tk["volume_real"],
        volume=tk["volume"],
        flags=tk["flags"],
    )
    rows, auc, tot = aggregate(asset, tk)
    with open(os.path.join(m5_dir, f"{asset}_{day}_{sym}.csv"), "w", encoding="ascii", newline="") as fh:
        fh.write("date;time;buy_com;sell_com;both_com;vol_com;buy_sem;sell_sem;vol_sem\n")
        for k, bc, sc, bb, vc, bs, ss, vs in rows:
            fh.write(
                f"{day};{k // 3600:02d}:{(k % 3600) // 60:02d};{bc:.0f};{sc:.0f};{bb:.0f};{vc:.0f};{bs:.0f};{ss:.0f};{vs:.0f}\n"
            )
    return len(tk), tot, auc


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Gravador diário somente leitura dos ticks XP (WIN/WDO vigente)."
    )
    parser.add_argument(
        "--window",
        type=int,
        default=14,
        help="Janela retroativa em dias corridos para verificar/gravar (padrão: 14).",
    )
    parser.add_argument(
        "--out-dir",
        default=DEFAULT_OUT_DIR,
        help=f"Diretório base de saída com ticks/ e m5/ (padrão: {DEFAULT_OUT_DIR}).",
    )
    args = parser.parse_args()

    out_dir = os.path.abspath(args.out_dir)
    ticks_dir = os.path.join(out_dir, "ticks")
    m5_dir = os.path.join(out_dir, "m5")
    log_path = os.path.join(out_dir, "gravacao_log.txt")
    os.makedirs(ticks_dir, exist_ok=True)
    os.makedirs(m5_dir, exist_ok=True)

    connect()
    now = dt.datetime.now()
    saved, missing = [], []
    try:
        window = max(0, int(args.window))
        for back in range(window, -1, -1):
            day = (now - dt.timedelta(days=back)).date()
            if not _is_b3_business_day(day):
                continue
            if day == now.date() and now.hour * 100 + now.minute < 1845:
                continue
            for asset in ("WIN", "WDO"):
                if any(n.startswith(f"{asset}_{day}_") for n in os.listdir(m5_dir)):
                    continue
                got = False
                for sym in candidates(asset, day):
                    if not mt5.symbol_select(sym, True):
                        continue
                    t0 = dt.datetime(day.year, day.month, day.day, 8, 0, tzinfo=UTC)
                    tk = mt5.copy_ticks_range(sym, t0, t0 + dt.timedelta(hours=11), mt5.COPY_TICKS_TRADE)
                    if tk is None or len(tk) < 1000:
                        continue
                    n, tot, auc = save_day(asset, sym, day, tk, ticks_dir, m5_dir)
                    auc_pct = (100.0 * auc / tot) if tot > 0 else 0.0
                    saved.append(f"{asset} {sym} {day}: {n} negócios, volume {tot:,.0f}, leilão {auc_pct:.2f}%")
                    got = True
                if not got:
                    missing.append(f"{asset} {day}")
    finally:
        mt5.shutdown()

    for s in saved:
        log_msg(log_path, "SALVO " + s)
    if missing:
        log_msg(log_path, "SEM_DADOS " + ", ".join(missing))
    print(json.dumps({"salvos": len(saved), "sem_dados": missing}, ensure_ascii=False))


if __name__ == "__main__":
    main()
