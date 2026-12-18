# -*- coding: utf-8 -*-
"""Walls do WIN de 2026 recalculadas localmente das posições em aberto da B3 (gex/data/Posições em aberto-*.csv).

Mesmo cálculo de gex/engine/b3_history_calculator.backfill_b3_gex_history (metodologia do Miqueias: OI de D-1,
IV fixa de 20%, Selic do dia, fator teórico WIN/IBOV), com os preços de entrada que o próprio backfill gravou em
gex/data/b3_gex_history_2026.csv (s_ibov, f_win). Não abre o MT5: o módulo MetaTrader5 é trocado por um vazio.

Serve para estender o backtest da Estratégia 1 para antes de 11/05/2026, onde o histórico jumba não existe.
Saída: JSON {data_do_pregão: [walls]} (fora do git).

Uso: python3 research/walls_backfill_b3_local.py 2026-01-02 2026-06-30 ~/.cache/mw-dataset/walls/walls_b3_backfill.json
"""
import contextlib
import csv
import datetime
import glob
import io
import json
import os
import re
import sys
import types

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
sys.modules.setdefault("MetaTrader5", types.ModuleType("MetaTrader5"))  # só para importar; nada aqui chama o MT5

import numpy as np  # noqa: E402

from gex.engine import b3_history_calculator as H  # noqa: E402
from gex.engine.mt5_prices import get_b3_expected_win_contract  # noqa: E402
from gex.engine.walls_calculator import calculate_gex_profile  # noqa: E402


def main() -> int:
    a, b, out = sys.argv[1], sys.argv[2], os.path.expanduser(sys.argv[3])
    hist = {r["date"]: r for r in csv.DictReader(open(os.path.join(REPO, "gex/data/b3_gex_history_2026.csv")), delimiter=";")}
    files = []
    for f in glob.glob(os.path.join(REPO, "gex", "data", "Posições em aberto-*.csv")):
        m = re.search(r"Posições em aberto-(\d{2})-(\d{2})-(\d{4})\.csv", f)
        if m:
            d, mo, y = m.groups()
            files.append((f"{y}-{mo}-{d}", datetime.date(int(y), int(mo), int(d)), f))
    files.sort()
    res, check = {}, []
    for idx, (session, _sobj, fpath) in enumerate(files):
        if not (a <= session <= b):
            continue
        ref_str, ref_obj, ref_path = files[idx - 1] if idx > 0 else (session, _sobj, fpath)
        h = hist.get(session)
        if not h:
            print(f"{session}: sem linha em b3_gex_history_2026.csv, pulado")
            continue
        s_ibov, f_win = float(h["s_ibov"]), float(h["f_win"])
        r_selic = H.get_selic_for_date(session)
        df_ib, _ = H.parse_b3_file_fast(ref_path, ref_obj)
        if df_ib.empty:
            print(f"{session}: sem opções de IBOV no arquivo de {ref_str}, pulado")
            continue
        fut = df_ib[df_ib["expiry"].str[:10] > session].copy()
        use = fut if not fut.empty else df_ib[df_ib["expiry"].str[:10] >= ref_str].copy()
        exp_days = 20
        if not use.empty:
            front = sorted(use["expiry"].unique())[0]
            exp_days = max(1, int(np.busday_count(ref_str, front[:10])))
        with contextlib.redirect_stdout(io.StringIO()):
            walls = calculate_gex_profile(options_df=use, current_win=f_win, current_ibov=s_ibov, iv=0.20,
                                          expiry_days=exp_days, r=r_selic, use_anchored_factor=True, ref_date=ref_obj)
        res[session] = [{"type": w.get("type"), "price": float(w["price"]), "width": int(w.get("width") or 1),
                         "source": "b3_backfill_local"} for w in walls if w.get("price") is not None]
        flip, _, _ = H.extract_special_metrics(walls)
        check.append((session, h.get("source"), h.get("win_flip"), flip))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    json.dump(res, open(out, "w", encoding="utf-8"))
    ok = sum(1 for _, src, a_, b_ in check if src == "BACKFILLED_B3" and a_ and b_ and abs(float(a_) - float(b_)) < 1)
    nb = sum(1 for _, src, *_ in check if src == "BACKFILLED_B3")
    print(f"{len(res)} pregões gravados em {out}; GammaFlip igual ao do b3_gex_history_2026.csv em {ok}/{nb} pregões recalculados")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
