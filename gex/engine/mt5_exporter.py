import os
import sqlite3
import datetime
import json


def get_mt5_common_files_dir():
    appdata = os.environ.get("APPDATA", r"C:\Users\ryzen\AppData\Roaming")
    common_files = os.path.join(appdata, "MetaQuotes", "Terminal", "Common", "Files")
    os.makedirs(common_files, exist_ok=True)
    return common_files


def _norm_wall_type(raw_t):
    t = str(raw_t).strip().lower()
    if t in ("wall",):
        return "Wall"
    if t in ("mid_wall", "midwall"):
        return "MidWall"
    if t in ("gamma_flip", "gammaflip"):
        return "GammaFlip"
    if t in ("max_gamma", "maxgamma"):
        return "MaxGamma"
    if t in ("min_gamma", "mingamma"):
        return "MinGamma"
    return str(raw_t)


def export_to_mt5_common(walls, ref_date=None, session_date=None, current_win=None, engine=None):
    """
    Exporta os níveis GEX Magic Walls do WIN para a pasta universal Common\\Files do MetaTrader 5:
      1. magicwalls_gex_win_daily.csv   -> Níveis ativos para o pregão de hoje (Operação ao Vivo / Demo)
      2. magicwalls_gex_win_history.csv -> Histórico completo sincronizado com irai_live.db + pregão atual
                                           (Permite rodar Backtest no Strategy Tester do MT5 e plotar histórico)
      3. magicwalls_gex_win_daily.json  -> Espelho JSON local do nó Firebase (/daily_levels/win_gex)

    Com `engine` ("v1", "v2"...) grava os mesmos arquivos com o sufixo do motor (magicwalls_gex_win_daily_v2.csv). O
    histórico do motor começa vazio: o histórico sem sufixo pode misturar motores e não serve de ponto de partida.
    """
    sfx = f"_{engine}" if engine else ""
    common_dir = get_mt5_common_files_dir()
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    local_mt5_dir = os.path.join(project_root, "mt5", "Files")
    os.makedirs(local_mt5_dir, exist_ok=True)

    if ref_date is None:
        ref_date_str = datetime.date.today().isoformat()
    elif isinstance(ref_date, (datetime.date, datetime.datetime)):
        ref_date_str = ref_date.strftime("%Y-%m-%d")
    else:
        ref_date_str = str(ref_date)[:10]

    if session_date is None:
        session_date_str = datetime.date.today().isoformat()
    elif isinstance(session_date, (datetime.date, datetime.datetime)):
        session_date_str = session_date.strftime("%Y-%m-%d")
    else:
        session_date_str = str(session_date)[:10]

    # 1. Gravar magicwalls_gex_win_daily.csv (ANSI/ASCII, separador ';')
    daily_lines = ["session_date;ref_oi_date;type;price;width;strike_ibov"]
    for w in walls:
        w_type = _norm_wall_type(w.get("type", "Wall"))
        w_price = float(w.get("price", 0.0))
        w_width = int(w.get("width", 1))
        w_strike = w.get("strike_ibov") or 0
        daily_lines.append(f"{session_date_str};{ref_date_str};{w_type};{w_price:.2f};{w_width};{w_strike}")

    daily_content = "\n".join(daily_lines) + "\n"
    for target_dir in (common_dir, local_mt5_dir):
        daily_path = os.path.join(target_dir, f"magicwalls_gex_win_daily{sfx}.csv")
        with open(daily_path, "w", encoding="ascii", errors="ignore") as f:
            f.write(daily_content)

    # 2. Gravar espelho JSON local
    json_payload = {
        "session_date": session_date_str,
        "ref_oi_date": ref_date_str,
        "current_win": current_win,
        "last_update": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "walls": walls,
    }
    for target_dir in (common_dir, local_mt5_dir):
        json_path = os.path.join(target_dir, f"magicwalls_gex_win_daily{sfx}.json")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(json_payload, f, indent=2)

    # 3. Sincronizar magicwalls_gex_win_history.csv preservando datas anteriores + irai_live.db + walls atuais
    db_path = r"C:\Users\ryzen\Downloads\Antigravity\rastro_irado\data\irai_live.db"
    hist_map = {}  # session_date -> list of (type, price, width)

    existing_hist = os.path.join(local_mt5_dir, f"magicwalls_gex_win_history{sfx}.csv")
    if not engine and not os.path.exists(existing_hist):
        existing_hist = os.path.join(local_mt5_dir, "jumba_gex_win_history.csv")
    if os.path.exists(existing_hist):
        with open(existing_hist, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if "session_date" in line or len(line.strip()) < 5:
                    continue
                parts = line.strip().split(";")
                if len(parts) >= 4:
                    d = parts[0]
                    hist_map.setdefault(d, []).append((parts[1], float(parts[2]), int(parts[3])))

    if not engine and os.path.exists(db_path):
        try:
            conn = sqlite3.connect(db_path)
            cur = conn.cursor()
            cur.execute("""
                SELECT session_date, run_name, levels_json
                FROM gex_levels
                WHERE target = 'WIN$N'
                ORDER BY session_date ASC, run_name ASC
            """)
            for s_date, r_name, l_json in cur.fetchall():
                if s_date not in hist_map:
                    lvls = json.loads(l_json)
                    day_entries = []
                    for x in lvls:
                        day_entries.append((
                            _norm_wall_type(x.get("type", "Wall")),
                            float(x.get("price", 0.0)),
                            int(x.get("width", 1))
                        ))
                    hist_map[s_date] = day_entries
            conn.close()
        except Exception as e:
            print(f"      [MT5 Exporter] Aviso ao ler irai_live.db: {e}")

    # Atualiza/insere apenas o pregão atual (session_date_str) no histórico
    if walls:
        hist_map[session_date_str] = [
            (_norm_wall_type(w.get("type", "Wall")), float(w.get("price", 0.0)), int(w.get("width", 1)))
            for w in walls
        ]

    hist_lines = ["session_date;type;price;width"]
    for d in sorted(hist_map.keys()):
        for ltype, pr, wd in hist_map[d]:
            hist_lines.append(f"{d};{ltype};{pr:.2f};{wd}")

    hist_content = "\n".join(hist_lines) + "\n"
    for target_dir in (common_dir, local_mt5_dir):
        hist_path = os.path.join(target_dir, f"magicwalls_gex_win_history{sfx}.csv")
        with open(hist_path, "w", encoding="ascii", errors="ignore") as f:
            f.write(hist_content)

    print(f"      [MT5 Exporter] Arquivos Magic Walls atualizados em Common\\Files ({len(walls)} niveis hoje | {len(hist_map)} dias no historico)")
    return common_dir


def export_wdo_to_mt5_common(walls, ref_date=None, session_date=None, current_wdo=None, engine=None):
    """
    Exporta os níveis GEX Magic Walls do WDO/DOL para Common\\Files e mt5\\Files:
      1. magicwalls_gex_wdo_daily.csv   -> Níveis ativos para o pregão atual
      2. magicwalls_gex_wdo_history.csv -> Histórico completo acumulado + pregão atual
      3. magicwalls_gex_wdo_daily.json  -> Espelho JSON local

    `engine`: mesmos arquivos com o sufixo do motor, como em export_to_mt5_common.
    """
    sfx = f"_{engine}" if engine else ""
    common_dir = get_mt5_common_files_dir()
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    local_mt5_dir = os.path.join(project_root, "mt5", "Files")
    os.makedirs(local_mt5_dir, exist_ok=True)

    if session_date is None:
        session_date_str = datetime.date.today().isoformat()
    elif isinstance(session_date, (datetime.date, datetime.datetime)):
        session_date_str = session_date.strftime("%Y-%m-%d")
    else:
        session_date_str = str(session_date)[:10]

    daily_lines = ["session_date;type;price;width;gex"]
    for w in walls:
        w_type = _norm_wall_type(w.get("type", "Wall"))
        w_price = float(w.get("price", 0.0))
        w_width = int(w.get("width", 1))
        w_gex = float(w.get("gex", 0.0) or 0.0)
        daily_lines.append(f"{session_date_str};{w_type};{w_price:.2f};{w_width};{w_gex:.2f}")

    daily_content = "\n".join(daily_lines) + "\n"
    for target_dir in (common_dir, local_mt5_dir):
        with open(os.path.join(target_dir, f"magicwalls_gex_wdo_daily{sfx}.csv"), "w", encoding="ascii", errors="ignore") as f:
            f.write(daily_content)

    # Atualiza magicwalls_gex_wdo_history.csv preservando datas anteriores
    hist_map = {}
    existing_hist = os.path.join(local_mt5_dir, f"magicwalls_gex_wdo_history{sfx}.csv")
    if not engine and not os.path.exists(existing_hist):
        existing_hist = os.path.join(local_mt5_dir, "jumba_gex_wdo_history.csv")
    if os.path.exists(existing_hist):
        with open(existing_hist, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if "session_date" in line or len(line.strip()) < 5:
                    continue
                parts = line.strip().split(";")
                if len(parts) >= 4:
                    d = parts[0]
                    g_val = float(parts[4]) if len(parts) >= 5 else 0.0
                    hist_map.setdefault(d, []).append((parts[1], float(parts[2]), int(parts[3]), g_val))

    if walls:
        hist_map[session_date_str] = [
            (_norm_wall_type(w.get("type", "Wall")), float(w.get("price", 0.0)), int(w.get("width", 1)), float(w.get("gex", 0.0) or 0.0))
            for w in walls
        ]

    hist_lines = ["session_date;type;price;width;gex"]
    for d in sorted(hist_map.keys()):
        for item in hist_map[d]:
            ltype, pr, wd = item[0], item[1], item[2]
            gv = float(item[3]) if len(item) >= 4 else 0.0
            hist_lines.append(f"{d};{ltype};{pr:.2f};{wd};{gv:.2f}")

    hist_content = "\n".join(hist_lines) + "\n"
    for target_dir in (common_dir, local_mt5_dir):
        with open(os.path.join(target_dir, f"magicwalls_gex_wdo_history{sfx}.csv"), "w", encoding="ascii", errors="ignore") as f:
            f.write(hist_content)

    try:
        import json
        gex_data_dir = os.path.join(project_root, "gex", "data")
        os.makedirs(gex_data_dir, exist_ok=True)
        with open(os.path.join(gex_data_dir, f"magicwalls_gex_wdo_daily{sfx}.json"), "w", encoding="utf-8") as jf:
            json.dump({"session_date": session_date_str, "current_wdo": current_wdo, "walls": walls}, jf, indent=2)
    except Exception:
        pass
    print(f"      [MT5 WDO Exporter] Arquivos Magic Walls WDO atualizados em Common\\Files ({len(walls)} niveis hoje | {len(hist_map)} dias no historico)")
    return common_dir


def export_adaptive_win_to_mt5_common(daily_row: dict, history_rows: list) -> str:
    """
    Exporta parâmetros adaptativos (Range 20d, Threshold, HighVol, ExtShift, Placar 20t) do WIN
    para Common\\Files e mt5\\Files:
      1. magicwalls_adaptive_win_daily.csv   -> Parametros para o pregao atual (Live / Demo)
      2. magicwalls_adaptive_win_history.csv -> Serie historica causal 2026+ (Strategy Tester)
    """
    common_dir = get_mt5_common_files_dir()
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    local_mt5_dir = os.path.join(project_root, "mt5", "Files")
    os.makedirs(local_mt5_dir, exist_ok=True)

    header = "session_date;range_20d_pts;adapt_thr_pts;half_width_pts;high_vol_mode;ext_shift_pts;w23_20t_pct;w1_20t_pct"

    def _fmt(row: dict) -> str:
        hv = 1 if bool(row.get("high_vol_mode", False)) else 0
        return (
            f"{str(row.get('session_date', ''))[:10]};"
            f"{float(row.get('range_20d_pts', 2600.0)):.1f};"
            f"{float(row.get('adapt_thr_pts', 310.0)):.1f};"
            f"{float(row.get('half_width_pts', 260.0)):.1f};"
            f"{hv};"
            f"{float(row.get('ext_shift_pts', 180.0)):.1f};"
            f"{float(row.get('w23_20t_pct', 60.0)):.1f};"
            f"{float(row.get('w1_20t_pct', 60.0)):.1f}"
        )

    daily_content = "\n".join([header, _fmt(daily_row)]) + "\n"
    sorted_hist = sorted(history_rows, key=lambda r: str(r.get("session_date", "")))
    hist_lines = [header] + [_fmt(r) for r in sorted_hist]
    hist_content = "\n".join(hist_lines) + "\n"

    for target_dir in (common_dir, local_mt5_dir):
        with open(os.path.join(target_dir, "magicwalls_adaptive_win_daily.csv"), "w", encoding="ascii", errors="ignore") as f:
            f.write(daily_content)
        with open(os.path.join(target_dir, "magicwalls_adaptive_win_history.csv"), "w", encoding="ascii", errors="ignore") as f:
            f.write(hist_content)

    print(
        f"      [MT5 Adaptive WIN Exporter] magicwalls_adaptive_win_*.csv gravados "
        f"({daily_row.get('session_date')} | Thr={float(daily_row.get('adapt_thr_pts', 0)):.0f} | "
        f"HV={1 if daily_row.get('high_vol_mode') else 0} | {len(sorted_hist)} dias no historico)"
    )
    return common_dir


