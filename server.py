# server.py — WIN×WDO Regime Monitor (Thin Controller)
"""
FastAPI server for WIN×WDO pair trading regime monitoring.
All computation logic lives in core/ modules.
"""
import time
import sqlite3
import hashlib
import json
import threading
import urllib.request
import numpy as np
import MetaTrader5 as mt5
from datetime import datetime
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
import math
try:
    import orjson
except ImportError:  # pragma: no cover
    orjson = None
from statsmodels.tsa.stattools import coint
from statsmodels.tsa.vector_ar.vecm import coint_johansen

import os
import hmac
import asyncio
import firebase_admin
from firebase_admin import credentials, db as fdb

# ─── Firebase Init ───────────────────────────────────────────────────────────
firebase_initialized = False
try:
    if os.path.exists("serviceAccountKey.json"):
        cred = credentials.Certificate("serviceAccountKey.json")
        if not firebase_admin._apps:
            firebase_admin.initialize_app(cred, {
                'databaseURL': 'https://wdo-win-dashboard-default-rtdb.firebaseio.com'
            })
        firebase_initialized = True
        print("[OK] Firebase Admin SDK inicializado.")
except Exception as e:
    print(f"[ERRO] Erro ao inicializar Firebase: {e}")

from core.config import (
    SYMBOL_A, SYMBOL_B, TIMEFRAME, WINDOW, BARS, KALMAN_BURN_IN,
    BETA_INITIAL, BETA_REF_BARS, BETA_REF_5D_BARS,
    BETA_ALERT_PCT, MT5_PATH,
    TIME_OFFSET, CACHE_TTL,
    DI_SYMBOL, DI_KALMAN_Q, DI_KALMAN_R, DI_KALMAN_W,
    DI_BARS, DI_BETA_INITIAL,
    DI_BETA_REF_BARS, DI_Z_ENTRY, DI_Z_ANOMALY, DI_Z_ATTENTION,
    JOH_WINDOW, JOH_RECHECK_BARS,
    NWE_BANDWIDTH, NWE_LOOKBACK, NWE_MULT_MAE,
    WDO_KALMAN_Q, WDO_KALMAN_R, WDO_KALMAN_W,
)
from core.mt5_client import (
    connect_mt5, fetch_bars, align_series_by_time, beta_state, save_beta_ultimo, load_beta_ultimo,
)
from core.profit_statarb_engine import (
    fetch_profit_m5_series,
    align_profit_series_with_ffill,
    get_profit_day_flow_bundle,
    format_iaf_for_frontend,
    get_b3_rollover_carry_events,
    build_rollover_adjusted_closes,
)
from core.signals import (
    calc_beta_ols, calc_half_life, calc_zscore,
    get_signal, get_rho_status, get_beta_status,
    calc_nwe_with_bands,
    _coint_cache,
)
from core.kalman_filter import KalmanBetaFilter
from core.trade_engine import TradeEngine, calc_wall_tp_sl

# HMM background thread disabled; keep static contract value for response payloads/DB
_HMM_REGIME_PLACEHOLDER = "CALCULANDO"



# ─── B3 Order Flow / RTD Broker State ────────────────────────────────────────
import random

_broker_list = ["XP", "UBS", "BTG", "IDEAL", "GENIAL", "JPMORGAN", "TULLETT", "MERRILL", "GOLDMAN", "MORGAN", "CITI", "ITAU", "BRADESCO"]
_broker_flow = {
    "WIN": {b: {"id": str(idx), "net": 0, "avg": 0.0, "vol": 0, "buy": 0, "sell": 0} for idx, b in enumerate(_broker_list)}
}
_flow_history_bars = []
_last_flow_update = {"WIN": 0.0}

def _get_current_flow_data():
    return {
        "WIN": {b: {"net": _broker_flow["WIN"][b]["net"], "buy": _broker_flow["WIN"][b]["buy"], "sell": _broker_flow["WIN"][b]["sell"]} for b in _broker_list}
    }

def _seed_flow_history():
    """Pre-generate a full day of realistic broker flow data for chart visualization."""
    import math
    global _flow_history_bars
    
    # Only seed if we have no history yet
    if _flow_history_bars:
        return
    
    SESSION_START = 9 * 60   # 09:00
    SESSION_END = 18 * 60 + 20  # 18:20
    
    # Define broker personalities (bias, volatility, trend_strength)
    profiles = {
        # Smart Money — tend to build directional positions gradually
        "UBS":      {"bias": 0.6, "vol": 400, "trend": 0.85},
        "BTG":      {"bias": 0.5, "vol": 350, "trend": 0.80},
        "JPMORGAN": {"bias": 0.4, "vol": 300, "trend": 0.75},
        "TULLETT":  {"bias": 0.3, "vol": 250, "trend": 0.70},
        "MERRILL":  {"bias": -0.2, "vol": 200, "trend": 0.65},
        "GOLDMAN":  {"bias": 0.5, "vol": 350, "trend": 0.80},
        "MORGAN":   {"bias": 0.45, "vol": 320, "trend": 0.78},
        "CITI":     {"bias": 0.35, "vol": 280, "trend": 0.72},
        # Retail / Intermediaries — noisier, tend to follow price (opposite of smart money)
        "XP":       {"bias": -0.5, "vol": 500, "trend": 0.50},
        "GENIAL":   {"bias": -0.4, "vol": 400, "trend": 0.45},
        "IDEAL":    {"bias": 0.1, "vol": 300, "trend": 0.55},
        "ITAU":     {"bias": -0.1, "vol": 350, "trend": 0.60},
        "BRADESCO": {"bias": -0.3, "vol": 300, "trend": 0.50},
    }
    
    # Cumulative state per broker
    state = {
        "WIN": {b: 0.0 for b in _broker_list}
    }
    
    bars = []
    total_bars = (SESSION_END - SESSION_START) // 5 + 1  # 5-minute bars
    
    for idx in range(total_bars):
        t_min = SESSION_START + idx * 5
        h = t_min // 60
        m = t_min % 60
        time_str = f"{h:02d}:{m:02d}"
        
        # Intraday time factor (0=open, 1=close) for trend shaping
        progress = idx / max(1, total_bars - 1)
        
        # Market phase effects
        morning_boost = max(0, 1.0 - abs(progress - 0.15) * 5)  # peak at ~10:15
        lunch_dip = max(0, 1.0 - abs(progress - 0.45) * 4)       # low at ~13:00
        afternoon_push = max(0, 1.0 - abs(progress - 0.75) * 4)  # peak at ~16:00
        
        activity = 1.0 + morning_boost * 0.8 - lunch_dip * 0.6 + afternoon_push * 0.5
        
        # Macro trend
        macro_trend = math.sin(progress * math.pi * 1.2) * 0.5
        
        sym = "WIN"
        sym_flip = 1.0
        
        for b in _broker_list:
            p = profiles[b]
            drift = (p["bias"] + macro_trend) * sym_flip * activity * 80
            noise = random.gauss(0, p["vol"] * activity)
            change = drift + noise
            state[sym][b] = state[sym][b] * p["trend"] + change
        
        win_brokers = {}
        for b in _broker_list:
            net_win = int(state["WIN"][b])
            agg_win = int(net_win * 0.7 + math.sin(progress * math.pi) * 1000)
            vol_win = int(abs(agg_win) * 1.3 + idx * 150)
            buy_win = max(0, (vol_win + agg_win) // 2)
            sell_win = max(0, (vol_win - agg_win) // 2)
            win_brokers[b] = {"net": net_win, "buy": buy_win, "sell": sell_win}

        snapshot = {
            "time": time_str,
            "timestamp": int(time.time()) - (total_bars - idx) * 300,
            "WIN": win_brokers,
        }
        bars.append(snapshot)
    
    _flow_history_bars.extend(bars)
    # Also set _broker_flow to the last snapshot values
    for b in _broker_list:
        _broker_flow["WIN"][b]["net"] = bars[-1]["WIN"][b]["net"]
        _broker_flow["WIN"][b]["buy"] = bars[-1]["WIN"][b]["buy"]
        _broker_flow["WIN"][b]["sell"] = bars[-1]["WIN"][b]["sell"]
    
    print(f"[INFO] Flow history seeded: {len(bars)} barras de {bars[0]['time']} a {bars[-1]['time']}")


async def flow_snapshot_loop():
    print("[INFO] Real WIN Broker Flow Snapshot Loop iniciado.")
    # Inicializa todas as corretoras com saldo zero (sem simulação)
    for b in _broker_list:
        _broker_flow["WIN"][b]["net"] = 0
        _broker_flow["WIN"][b]["buy"] = 0
        _broker_flow["WIN"][b]["sell"] = 0
        _broker_flow["WIN"][b]["vol"] = 0
        _broker_flow["WIN"][b]["avg"] = 0.0

    last_date = datetime.now().date()

    while True:
        try:
            current_time = time.time()
            now_dt = datetime.now()
            today = now_dt.date()
            
            # Reset diário se a data mudou
            if today != last_date:
                print(f"[INFO] Mudança de dia detectada ({last_date} -> {today}). Reiniciando fluxo do dashboard...")
                for b in _broker_list:
                    _broker_flow["WIN"][b]["net"] = 0
                    _broker_flow["WIN"][b]["buy"] = 0
                    _broker_flow["WIN"][b]["sell"] = 0
                    _broker_flow["WIN"][b]["vol"] = 0
                    _broker_flow["WIN"][b]["avg"] = 0.0
                _flow_history_bars.clear()
                last_date = today

            time_str = now_dt.strftime("%H:%M")
            
            # Cria o snapshot a partir do estado atual real
            current_flow = _get_current_flow_data()
            snapshot = {
                "time": time_str,
                "timestamp": int(current_time),
                "WIN": current_flow["WIN"]
            }
            if not _flow_history_bars or _flow_history_bars[-1]["time"] != time_str:
                _flow_history_bars.append(snapshot)
            else:
                _flow_history_bars[-1] = snapshot
                
            if len(_flow_history_bars) > 600:
                _flow_history_bars.pop(0)
                
        except Exception as e:
            print(f"[AVISO] Erro no loop de snapshot de fluxo: {e}")
        await asyncio.sleep(5.0)

# ─── App setup ───────────────────────────────────────────────────────────────
import contextlib
import concurrent.futures

_single_mt5_executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="mt5_single")
_firebase_executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="firebase_io")

def _is_b3_session_now() -> bool:
    dt = datetime.now()
    if dt.weekday() >= 5:
        return False
    hm = dt.hour * 60 + dt.minute
    return (8 * 60 + 50) <= hm <= (18 * 60 + 25)


def _refresh_compass_live_sync() -> None:
    from core.profit_mt5_flow_engine import flow_engine_singleton
    # Só este laço renova a cada ciclo; os outros chamadores continuam com a validade de 3 s.
    with _compass_live_lock:
        flow_engine_singleton.update(max_age_sec=0.5)


async def _compass_bg_refresh_loop() -> None:
    """Atualiza o snapshot do Compass em background para servir HTTP direto da RAM."""
    try:
        await asyncio.sleep(0.5)
        while True:
            _t0 = time.monotonic()
            try:
                await asyncio.to_thread(_refresh_compass_live_sync)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[AVISO] Erro no background refresh do Compass: {e}")
            # S-4: alvo de 1 s no pregão; a pausa nunca é menor que o tempo gasto (no máximo 50% de ocupação).
            _spent = time.monotonic() - _t0
            globals()["_compass_refresh_last_ms"] = round(_spent * 1000.0, 1)
            _target = max(0.5, float(os.environ.get("MW_COMPASS_REFRESH_SEC", "1.0")))
            await asyncio.sleep(max(_target - _spent, min(_spent, 5.0), 0.2) if _is_b3_session_now() else 15.0)
    except asyncio.CancelledError:
        return


def _run_options_radar_journal_cycle_sync(last_sync_ts: float, sync_interval_sec: float) -> float:
    """Rotina periódica de MTM/TP/SL/prazo e sync AUTO_RADAR em background (O-7)."""
    from core.b3_options_strategy_radar import is_b3_live_hours, b3_options_strategy_radar_singleton
    from core.b3_options_journal import b3_options_journal_singleton, is_auto_radar_enabled

    if not is_b3_live_hours():
        return last_sync_ts

    state = b3_options_journal_singleton.get_state()
    if state.get("open"):
        b3_options_journal_singleton.refresh_open_positions(
            b3_options_strategy_radar_singleton,
            mt5_lock=_mt5_lock,
        )

    now_ts = time.time()
    if is_auto_radar_enabled() and (now_ts - last_sync_ts) >= sync_interval_sec:
        res = b3_options_strategy_radar_singleton.run_screener(
            force=False,
            mt5_lock=_mt5_lock,
        )
        b3_options_journal_singleton.sync_auto_recommendations(res)
        return now_ts

    return last_sync_ts


async def _options_radar_journal_bg_loop() -> None:
    """Executa MTM e sync agendado do Radar de Opções fora dos GETs públicos."""
    if os.environ.get("MW_ENABLE_RADAR_JOURNAL_BG_LOOP", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    try:
        await asyncio.sleep(20.0)
        last_sync_ts = 0.0
        while True:
            try:
                sync_interval = max(60.0, float(os.environ.get("MW_RADAR_AUTO_SYNC_SEC", "300")))
                last_sync_ts = await asyncio.to_thread(
                    _run_options_radar_journal_cycle_sync,
                    last_sync_ts,
                    sync_interval,
                )
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[AVISO] Erro no background loop do Radar/Diário B3: {e}")

            if _is_b3_session_now():
                sleep_sec = max(30.0, float(os.environ.get("MW_RADAR_JOURNAL_REFRESH_SEC", "180")))
            else:
                sleep_sec = 600.0
            await asyncio.sleep(sleep_sec)
    except asyncio.CancelledError:
        return


_HEARTBEAT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logs", "server_8080.heartbeat")
_server_start_ts = time.time()
_heartbeat_ts = _server_start_ts
_heartbeat_started = False


def _write_heartbeat_file() -> None:
    global _heartbeat_ts
    now_t = time.time()
    _heartbeat_ts = now_t
    try:
        os.makedirs(os.path.dirname(_HEARTBEAT_PATH), exist_ok=True)
        with open(_HEARTBEAT_PATH, "w", encoding="utf-8") as hf:
            hf.write(f"{now_t:.3f} {os.getpid()}")
    except Exception:
        pass


def _start_heartbeat_thread() -> None:
    global _heartbeat_started
    if _heartbeat_started:
        return
    _heartbeat_started = True
    _write_heartbeat_file()

    def _hb_loop():
        while True:
            time.sleep(2.0)
            _write_heartbeat_file()

    t = threading.Thread(target=_hb_loop, name="server_heartbeat", daemon=True)
    t.start()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    # Keep default asyncio/anyio threadpool open for non-MT5 endpoints; MT5 IPC runs serialized on _mt5_lock / _single_mt5_executor
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] [INFO] Lifespan startup (PID {os.getpid()}).", flush=True)
    _start_heartbeat_thread()
    try:
        import anyio.to_thread
        anyio.to_thread.current_default_thread_limiter().total_tokens = 16
    except Exception:
        pass

    # Startup
    if firebase_initialized and os.environ.get("MW_ENABLE_LEGACY_FIREBASE_LOOP", "0") == "1":
        asyncio.create_task(firebase_push_loop())
    
    # _seed_flow_history()  # Pre-populate flow chart with full-day simulated data
    asyncio.create_task(flow_snapshot_loop())
    health_task = asyncio.create_task(_health_mt5_refresh_loop())
    compass_task = asyncio.create_task(_compass_bg_refresh_loop())
    radar_journal_task = asyncio.create_task(_options_radar_journal_bg_loop())
    
    # Run backfill on the single MT5 worker thread
    asyncio.create_task(asyncio.to_thread(do_backfill_if_empty))
    
    yield
    # Shutdown
    print(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] [INFO] Lifespan shutdown.", flush=True)
    for task in (health_task, compass_task, radar_journal_task):
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

app = FastAPI(title="WIN×WDO Regime Monitor", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

def _sync_firebase_dash(r_v2, r_di, perf, compass_snap=None):
    ref = fdb.reference('dashboard')
    payload = {
        'regime': r_v2,
        'di_regime': r_di,
        'performance': perf,
    }
    if compass_snap is not None:
        payload['compass'] = compass_snap
    ref.set(payload)

def _sync_firebase_hist(hist_list):
    ref_hist = fdb.reference('history_30d')
    ref_hist.set(hist_list)

async def firebase_push_loop():
    print("[INFO] Firebase Sync Loop iniciado.")
    last_hist_update = 0
    last_dash_update = 0
    while True:
        try:
            if firebase_initialized:
                r_v2 = await asyncio.to_thread(regime_v2)
                r_di = await asyncio.to_thread(di_regime)
                perf = await asyncio.to_thread(get_performance)
                
                current_time = time.time()
                
                # Check for immediate push condition
                action_v2 = r_v2.get("trade_engine", {}).get("action", "WAIT")
                push_immediate = action_v2 not in ("WAIT", "HOLDING", "ANOMALY")
                
                # Push para RTDB (dashboard live) a cada 15 segundos ou imediatamente se houver trade
                if push_immediate or current_time - last_dash_update >= 15:
                    compass_snap = await asyncio.to_thread(_build_compass_etapa1_dict, None, True, False)
                    loop = asyncio.get_running_loop()
                    await loop.run_in_executor(_firebase_executor, _sync_firebase_dash, r_v2, r_di, perf, compass_snap)
                    last_dash_update = current_time

                # Push history_30d a cada 5 minutos (300 segundos) para economizar banda
                if current_time - last_hist_update > 300:
                    hist = await asyncio.to_thread(history_endpoint, 30)
                    loop = asyncio.get_running_loop()
                    await loop.run_in_executor(_firebase_executor, _sync_firebase_hist, hist.get("history", []))
                    last_hist_update = current_time

        except Exception as e:
            print(f"[AVISO] Erro no sync do Firebase: {e}")
        await asyncio.sleep(2.5)  # Envia live a cada 2.5s

import threading
_trade_engine = TradeEngine(db_path="trades.db")
_cache: dict = {}
_cache_ts: float = 0.0
_v2_cache: dict = {}
_v2_cache_ts: float = 0.0
from core.mt5_client import mt5_lock as _mt5_lock
_v2_lock = threading.RLock()
_di_lock = threading.RLock()
_hist_lock = threading.RLock()
_compass_live_lock = threading.RLock()
_compass_hist_lock = threading.RLock()
_flow_api_cache: dict = {}
_flow_api_cache_ts: float = 0.0

# DI pair trading state
_di_cache: dict = {}
_di_cache_ts: float = 0.0
_di_beta_state = {
    "current_beta": DI_BETA_INITIAL,
    "previous_beta": DI_BETA_INITIAL,
    "last_calc_date": None,
    "last_calc_hour": None,
    "unstable": False,
}
_di_coint_cache = {"date": None, "is_coint": False, "pvalue": 1.0}

# DI Kalman filter (persistent across requests)
_di_kalman = KalmanBetaFilter(
    initial_beta=DI_BETA_INITIAL,
    trans_cov=DI_KALMAN_Q,
    obs_cov=DI_KALMAN_R,
)
_di_kalman_spreads = []
_di_kalman_initialized = False

# Johansen gate state (periodic recheck)
_joh_wdo_state = {
    "gate_open": False, "trace_ratio": 0.0, "joh_beta": None,
    "last_check_i": -999, "last_check_ts": 0, "conviction": "N/A",
}
_joh_di_state = {
    "gate_open": False, "trace_ratio": 0.0, "joh_beta": None,
    "last_check_i": -999, "last_check_ts": 0, "conviction": "N/A",
}


def _compute_johansen_gate(closes_a, closes_b, state, bar_count, last_bar_ts=None):
    """Recompute Johansen cointegration gate if enough bars/time elapsed.
    Modifies state in-place. Returns (gate_open, trace_ratio, conviction, joh_beta).
    """
    should_recheck = False
    if last_bar_ts is not None and last_bar_ts > 0:
        if last_bar_ts - state.get("last_check_ts", 0) >= JOH_RECHECK_BARS * 300:
            should_recheck = True
    elif bar_count - state["last_check_i"] >= JOH_RECHECK_BARS:
        should_recheck = True

    if should_recheck and len(closes_a) >= JOH_WINDOW:
        try:
            y = np.column_stack([
                closes_a[-JOH_WINDOW:],
                closes_b[-JOH_WINDOW:],
            ])
            result = coint_johansen(y, det_order=0, k_ar_diff=1)
            trace_stat = float(result.lr1[0])       # r=0 trace statistic
            crit_95 = float(result.cvt[0, 1])       # 95% critical value
            state["gate_open"] = bool(trace_stat > crit_95)
            state["trace_ratio"] = round(trace_stat / crit_95, 3) if crit_95 > 0 else 0.0
            vec = result.evec[:, 0]
            vec = vec / vec[0]
            state["joh_beta"] = float(vec[1])
            # Conviction label
            r = state["trace_ratio"]
            if r >= 1.5:
                state["conviction"] = "FORTE"
            elif r >= 1.0:
                state["conviction"] = "MODERADA"
            else:
                state["conviction"] = "FRACA"
            state["last_check_i"] = bar_count
            if last_bar_ts is not None:
                state["last_check_ts"] = int(last_bar_ts)
        except Exception:
            pass
    return (
        state["gate_open"],
        state["trace_ratio"],
        state["conviction"],
        state["joh_beta"],
    )


# ─── DB init ─────────────────────────────────────────────────────────────────
def init_db():
    conn = sqlite3.connect("trades.db", timeout=10.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    c = conn.cursor()
    c.execute('''
        CREATE TABLE IF NOT EXISTS operations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp_in DATETIME,
            status TEXT,
            z_in REAL,
            rho_in REAL,
            beta_in REAL,
            qty_wdo INTEGER,
            qty_win INTEGER,
            price_wdo_in REAL,
            price_win_in REAL,
            timestamp_out DATETIME,
            exit_reason TEXT,
            price_wdo_out REAL,
            price_win_out REAL,
            pnl_brl REAL,
            max_pts_favor REAL DEFAULT 0.0,
            be_active INTEGER DEFAULT 0
        )
    ''')
    c.execute('''
        CREATE TABLE IF NOT EXISTS bar_history (
            timestamp INTEGER PRIMARY KEY,
            date_str TEXT,
            bar_time TEXT,
            win_price REAL,
            wdo_price REAL,
            di_price REAL,
            spread_wdo REAL,
            spread_di REAL,
            z_wdo REAL,
            z_di REAL,
            nwe_center REAL,
            nwe_upper REAL,
            nwe_lower REAL,
            nwe_is_up INTEGER,
            flow_json TEXT
        )
    ''')
    c.execute("CREATE INDEX IF NOT EXISTS idx_bar_history_date ON bar_history(date_str, timestamp)")
    try:
        c.execute("ALTER TABLE operations ADD COLUMN max_pts_favor REAL DEFAULT 0.0")
        c.execute("ALTER TABLE operations ADD COLUMN be_active INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    conn.commit()
    conn.close()

init_db()


# ─── Helpers ─────────────────────────────────────────────────────────────────
SESSION_START = 8 * 60 + 50     # 08:50
SESSION_END   = 18 * 60 + 20    # 18:20

TF_NAMES = {
    mt5.TIMEFRAME_M1: "M1", mt5.TIMEFRAME_M5: "M5",
    mt5.TIMEFRAME_M15: "M15", mt5.TIMEFRAME_M30: "M30",
    mt5.TIMEFRAME_H1: "H1", mt5.TIMEFRAME_H4: "H4",
}


def save_bar_history(timestamp, date_str, bar_time, win_price, wdo_price, di_price, spread_wdo, spread_di, z_wdo, z_di, nwe_center, nwe_upper, nwe_lower, nwe_is_up, flow_json=None):
    try:
        conn = sqlite3.connect("trades.db", timeout=10.0)
        c = conn.cursor()
        c.execute('''
            INSERT OR IGNORE INTO bar_history 
            (timestamp, date_str, bar_time, win_price, wdo_price, di_price, spread_wdo, spread_di, z_wdo, z_di, nwe_center, nwe_upper, nwe_lower, nwe_is_up, flow_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (int(timestamp), date_str, bar_time, win_price, wdo_price, di_price, spread_wdo, spread_di, z_wdo, z_di, nwe_center, nwe_upper, nwe_lower, int(nwe_is_up), flow_json))
        # Always update flow_json if provided (handles bars inserted before flow was available)
        if flow_json:
            c.execute('''
                UPDATE bar_history SET flow_json = ? WHERE timestamp = ?
            ''', (flow_json, int(timestamp)))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[ERRO DB] falha ao salvar bar_history: {e}")

ANCHOR_2026_TS = int(datetime(2026, 1, 2, 0, 0).timestamp()) - TIME_OFFSET


def _evaluate_bar_setups(
    orig_z_wdo: float,
    orig_z_di: float,
    win_val: float | None,
    nv: float | None,
    nu: float | None,
    nl: float | None,
    n_is_up: bool | None,
    t_min: int,
    active_walls: list | None = None,
    is_closed_bar: bool = True,
) -> dict:
    """
    Canonical evaluation of the 3 Stat-Arb setups (WDO_NWE, DI_NWE, CONSENSO WDO+DI)
    on a single M5 bar. Marks signals ONLY when the full setup triggers an entry
    on a closed bar (Z-score + NWE contra-trend & band proximity + GEX Wall RR/SL).
    """
    npu = npl = npu_10 = npl_10 = None
    bw = 0.0
    if nv is not None and nu is not None and nl is not None and nu > nl:
        bw = float(nu - nl)
        npu = float(nu - bw * 0.15)
        npl = float(nl + bw * 0.15)
        npu_10 = float(nu - bw * 0.10)
        npl_10 = float(nl + bw * 0.10)

    sig_wdo = 0
    sig_di = 0
    sig_cons = 0
    wall_tp = None
    wall_sl = None
    wall_tp_pts = None
    wall_sl_pts = None

    in_entry_window = (545 <= t_min <= 1005)  # 09:05 .. 16:45
    no_anomaly = (abs(orig_z_wdo) < 4.0 and abs(orig_z_di) < 4.0)

    if is_closed_bar and in_entry_window and no_anomaly and win_val is not None and n_is_up is not None and bw > 0:
        buy_nwe_15 = (not n_is_up) and (win_val <= npl)
        sell_nwe_15 = bool(n_is_up) and (win_val >= npu)
        buy_nwe_10 = (not n_is_up) and (win_val <= npl_10)
        sell_nwe_10 = bool(n_is_up) and (win_val >= npu_10)

        if orig_z_wdo <= -1.4 and buy_nwe_15:
            sig_wdo = -1
        elif orig_z_wdo >= 1.4 and sell_nwe_15:
            sig_wdo = 1

        if orig_z_di <= -2.2 and buy_nwe_10:
            sig_di = -1
        elif orig_z_di >= 2.2 and sell_nwe_10:
            sig_di = 1

        cons_buy = ((orig_z_wdo <= -1.8 and orig_z_di <= -1.2) or (orig_z_di <= -2.2 and orig_z_wdo <= -1.2)) and buy_nwe_15
        cons_sell = ((orig_z_wdo >= 1.8 and orig_z_di >= 1.2) or (orig_z_di >= 2.2 and orig_z_wdo >= 1.2)) and sell_nwe_15
        if cons_buy:
            sig_cons = -1
        elif cons_sell:
            sig_cons = 1

        if (sig_wdo != 0 or sig_di != 0 or sig_cons != 0) and active_walls is not None:
            sig_val = sig_cons if sig_cons != 0 else (sig_wdo if sig_wdo != 0 else sig_di)
            dir_str = "BUY" if sig_val < 0 else "SELL"
            tp_w, sl_w, tp_d, sl_d = calc_wall_tp_sl(dir_str, float(win_val), active_walls)
            if sl_d <= 300.0 and (tp_d / max(sl_d, 1.0)) >= 1.4:
                wall_tp = tp_w
                wall_sl = sl_w
                wall_tp_pts = tp_d
                wall_sl_pts = sl_d
            else:
                sig_wdo = 0
                sig_di = 0
                sig_cons = 0

    return {
        "nweProxUpper": round(npu, 2) if npu is not None else None,
        "nweProxLower": round(npl, 2) if npl is not None else None,
        "z_raw_wdo": orig_z_wdo if sig_wdo != 0 else 0.0,
        "z_raw_di": orig_z_di if sig_di != 0 else 0.0,
        "sig_wdo": sig_wdo,
        "sig_di": sig_di,
        "sig_cons": sig_cons,
        "cons_wdo_sig": sig_cons,
        "cons_di_sig": sig_cons,
        "wall_tp": wall_tp,
        "wall_sl": wall_sl,
        "wall_tp_pts": wall_tp_pts,
        "wall_sl_pts": wall_sl_pts,
    }


def simulate_day_statarb_trades(day_bars: list, active_walls: list | None = None) -> list:
    """
    Simulate the 3 Stat-Arb strategies (CONS, WDO_NWE, DI_NWE) on a single session's M5 bars
    using the exact audited 2026 rules. Returns both closed trades and currently open live trades.
    """
    if not day_bars:
        return []
    if active_walls is None:
        active_walls = get_gex_walls()

    now_epoch = int(time.time())
    strat_configs = [
        {"id": "CONS", "sig_key": "sig_cons", "be_act": 150.0, "wait_bars": 4},
        {"id": "WDO_NWE", "sig_key": "sig_wdo", "be_act": 150.0, "wait_bars": 4},
        {"id": "DI_NWE", "sig_key": "sig_di", "be_act": 200.0, "wait_bars": 4},
    ]

    all_trades = []
    for cfg in strat_configs:
        strat_id = cfg["id"]
        sig_key = cfg["sig_key"]
        be_act = cfg["be_act"]
        wait_bars = cfg["wait_bars"]
        pos = None
        cooldown_until = -1

        for i, b in enumerate(day_bars):
            bt = b.get("bar_time", "")
            d_str = b.get("date", "")
            tm = int(b.get("t_min", 0))
            px = float(b.get("win_price") or 0.0)
            hi = float(b.get("win_high") or px)
            lo = float(b.get("win_low") or px)
            zw = float(b.get("z") or 0.0)
            zd = float(b.get("z_di") or 0.0)
            raw_ts = int(b.get("timestamp") or 0)
            local_ts = raw_ts + TIME_OFFSET
            is_closed = (i < len(day_bars) - 1) or (raw_ts == 0) or (now_epoch >= (local_ts + 300))

            if pos is not None:
                d = pos["dir"]
                closed = False
                pnl_pts = 0.0
                exit_px = px
                exit_reason = ""
                if d == 1:
                    if lo <= pos["sl_px"]:
                        pnl_pts = pos["sl_px"] - pos["entry_px"]
                        exit_px = pos["sl_px"]
                        exit_reason = "STOP BE (+15p)" if pos["be_triggered"] else "STOP WALL"
                        closed = True
                    elif hi >= pos["tp_px"]:
                        pnl_pts = pos["tp_px"] - pos["entry_px"]
                        exit_px = pos["tp_px"]
                        exit_reason = "ALVO WALL"
                        closed = True
                    elif is_closed and ((strat_id == "WDO_NWE" and zw >= 0.2) or (strat_id == "DI_NWE" and zd >= 0.2) or (strat_id == "CONS" and zw >= 0.0 and zd >= 0.0)) and (px - pos["entry_px"]) >= 200.0:
                        pnl_pts = px - pos["entry_px"]
                        exit_px = px
                        exit_reason = "ALVO Z-REV"
                        closed = True
                    elif be_act > 0 and (hi - pos["entry_px"]) >= be_act and pos["sl_px"] < pos["entry_px"]:
                        pos["sl_px"] = pos["entry_px"] + 15.0
                        pos["be_triggered"] = True
                        pos["be_time"] = bt
                        pos["be_stop_px"] = pos["sl_px"]
                        pos["be_trig_px"] = pos["entry_px"] + be_act
                else:
                    if hi >= pos["sl_px"]:
                        pnl_pts = pos["entry_px"] - pos["sl_px"]
                        exit_px = pos["sl_px"]
                        exit_reason = "STOP BE (+15p)" if pos["be_triggered"] else "STOP WALL"
                        closed = True
                    elif lo <= pos["tp_px"]:
                        pnl_pts = pos["entry_px"] - pos["tp_px"]
                        exit_px = pos["tp_px"]
                        exit_reason = "ALVO WALL"
                        closed = True
                    elif is_closed and ((strat_id == "WDO_NWE" and zw <= -0.2) or (strat_id == "DI_NWE" and zd <= -0.2) or (strat_id == "CONS" and zw <= 0.0 and zd <= 0.0)) and (pos["entry_px"] - px) >= 200.0:
                        pnl_pts = pos["entry_px"] - px
                        exit_px = px
                        exit_reason = "ALVO Z-REV"
                        closed = True
                    elif be_act > 0 and (pos["entry_px"] - lo) >= be_act and pos["sl_px"] > pos["entry_px"]:
                        pos["sl_px"] = pos["entry_px"] - 15.0
                        pos["be_triggered"] = True
                        pos["be_time"] = bt
                        pos["be_stop_px"] = pos["sl_px"]
                        pos["be_trig_px"] = pos["entry_px"] - be_act

                if not closed and is_closed and tm >= 17 * 60 + 40:
                    pnl_pts = (px - pos["entry_px"]) * d
                    exit_px = px
                    exit_reason = "FECHAMENTO 17:40"
                    closed = True

                if closed:
                    all_trades.append({
                        "id": f"{d_str}_{pos['entry_time']}_{strat_id}",
                        "date": d_str,
                        "strat": strat_id,
                        "strategy_id": strat_id,
                        "dir": "BUY" if d == 1 else "SELL",
                        "direction": "COMPRA" if d == 1 else "VENDA",
                        "dir_num": d,
                        "entry_time": pos["entry_time"],
                        "exit_time": bt,
                        "entry_price": round(pos["entry_px"]),
                        "exit_price": round(exit_px),
                        "tp_price": round(pos["tp_px"]),
                        "sl_price": round(pos["sl_px"]),
                        "initial_sl_price": round(pos["init_sl_px"]),
                        "stop_price": round(pos["init_sl_px"]),
                        "tp_dist": round(abs(pos["tp_px"] - pos["entry_px"])),
                        "sl_dist": round(abs(pos["entry_px"] - pos["init_sl_px"])),
                        "be_triggered": pos["be_triggered"],
                        "be_time": pos["be_time"],
                        "be_stop_price": round(pos["be_stop_px"]) if pos["be_triggered"] else None,
                        "be_trigger_price": round(pos["be_trig_px"]) if pos["be_triggered"] else None,
                        "pnl_pts": round(pnl_pts),
                        "pts": round(pnl_pts),
                        "pnl_brl": round(pnl_pts * 0.4),
                        "brl_2c": round(pnl_pts * 0.4),
                        "reason": exit_reason,
                        "exit_reason": exit_reason,
                        "status": "FECHADA",
                    })
                    pos = None
                    cooldown_until = i + wait_bars
                continue

            if not is_closed or i <= cooldown_until or not (545 <= tm <= 930):
                continue

            sig_val = int(b.get(sig_key) or 0)
            if sig_val != 0 and px > 0:
                dir_num = 1 if sig_val < 0 else -1
                dir_str = "BUY" if dir_num == 1 else "SELL"
                tp_w, sl_w, tp_d, sl_d = calc_wall_tp_sl(dir_str, px, active_walls)
                if sl_d <= 300.0 and (tp_d / max(sl_d, 1.0)) >= 1.4:
                    pos = {
                        "dir": dir_num,
                        "entry_px": px,
                        "tp_px": tp_w,
                        "sl_px": sl_w,
                        "init_sl_px": sl_w,
                        "entry_time": bt,
                        "be_triggered": False,
                        "be_time": None,
                        "be_stop_px": None,
                        "be_trig_px": None,
                    }

        if pos is not None and day_bars:
            last_b = day_bars[-1]
            last_px = float(last_b.get("win_price") or pos["entry_px"])
            d = pos["dir"]
            live_pts = (last_px - pos["entry_px"]) * d
            all_trades.append({
                "id": f"{last_b.get('date', '')}_{pos['entry_time']}_{strat_id}",
                "date": last_b.get("date", ""),
                "strat": strat_id,
                "strategy_id": strat_id,
                "dir": "BUY" if d == 1 else "SELL",
                "direction": "COMPRA" if d == 1 else "VENDA",
                "dir_num": d,
                "entry_time": pos["entry_time"],
                "exit_time": last_b.get("bar_time", pos["entry_time"]),
                "entry_price": round(pos["entry_px"]),
                "exit_price": round(last_px),
                "tp_price": round(pos["tp_px"]),
                "sl_price": round(pos["sl_px"]),
                "initial_sl_price": round(pos["init_sl_px"]),
                "stop_price": round(pos["init_sl_px"]),
                "tp_dist": round(abs(pos["tp_px"] - pos["entry_px"])),
                "sl_dist": round(abs(pos["entry_px"] - pos["init_sl_px"])),
                "be_triggered": pos["be_triggered"],
                "be_time": pos["be_time"],
                "be_stop_price": round(pos["be_stop_px"]) if pos["be_triggered"] else None,
                "be_trigger_price": round(pos["be_trig_px"]) if pos["be_triggered"] else None,
                "pnl_pts": round(live_pts),
                "pts": round(live_pts),
                "pnl_brl": round(live_pts * 0.4),
                "brl_2c": round(live_pts * 0.4),
                "reason": "⏳ EM ABERTO (AO VIVO)",
                "exit_reason": "⏳ EM ABERTO (AO VIVO)",
                "status": "ABERTA",
            })

    return sorted(all_trades, key=lambda x: (x["entry_time"], x["strat"]))


def load_bar_history(days=30, active_walls=None):
    try:
        conn = sqlite3.connect("trades.db", timeout=10.0)
        conn.row_factory = sqlite3.Row
        c = conn.cursor()
        ts_limit = int(time.time()) - days * 86400
        c.execute("SELECT * FROM bar_history WHERE timestamp >= ? ORDER BY timestamp ASC", (ts_limit,))
        rows = c.fetchall()
        conn.close()
        
        import json
        from datetime import datetime
        if active_walls is None:
            active_walls = get_gex_walls()
        history = []
        for i, r in enumerate(rows):
            dt_time = datetime.strptime(r["bar_time"], "%H:%M")
            t_min = dt_time.hour * 60 + dt_time.minute
            orig_z_wdo = round(float(r["z_wdo"] or 0.0), 3)
            orig_z_di = round(float(r["z_di"] or 0.0), 3)
            win_price = r["win_price"]
            
            nv = r["nwe_center"]
            nu = r["nwe_upper"]
            nl = r["nwe_lower"]
            n_up = bool(r["nwe_is_up"]) if "nwe_is_up" in r.keys() else None
            
            setup_eval = _evaluate_bar_setups(
                orig_z_wdo, orig_z_di, win_price, nv, nu, nl, n_up, t_min,
                active_walls=active_walls, is_closed_bar=True
            )
            
            flow_data = None
            if "flow_json" in r.keys() and r["flow_json"]:
                try:
                    flow_data = json.loads(r["flow_json"])
                except Exception:
                    pass
            
            item = {
                "i": i,
                "timestamp": int(r["timestamp"]),
                "z": orig_z_wdo,
                "z_di": orig_z_di,
                "spread": r["spread_wdo"],
                "bar_time": r["bar_time"],
                "date": r["date_str"],
                "t_min": t_min,
                "win_price": win_price,
                
                "nwe": round(float(nv), 2) if nv is not None else None,
                "nweUpper": round(float(nu), 2) if nu is not None else None,
                "nweLower": round(float(nl), 2) if nl is not None else None,
                "isUp": n_up,
                "is_up": n_up,
                
                "z_unfiltered_wdo": orig_z_wdo,
                "z_unfiltered_di": orig_z_di,
                "flow": flow_data,
            }
            item.update(setup_eval)
            history.append(item)
        return history
    except Exception as e:
        print(f"[ERRO DB] falha ao carregar bar_history: {e}")
        return []

def do_backfill_if_empty():
    try:
        conn = sqlite3.connect("trades.db", timeout=10.0)
        c = conn.cursor()
        c.execute("SELECT COUNT(*) FROM bar_history")
        count = c.fetchone()[0]
        conn.close()
        if count > 0:
            print(f"[OK] bar_history possui {count} registros.")
            return
            
        print("[INFO] bar_history vazio. Iniciando backfill de 30 dias...")
        time.sleep(2.0)
        history_endpoint(days=30)
        print("[OK] Backfill concluido diretamente via history_endpoint.")
    except Exception as e:
        print(f"[ERRO] Falha no backfill: {e}")

def _build_history(bar_times, z_arr, spread_arr, z_v1_arr=None, win_prices=None, nwe_data=None, di_map=None, active_walls=None):
    """Build filtered session history from bar data, including NWE and DI."""
    n = len(z_arr)
    v1_len = len(z_v1_arr) if z_v1_arr is not None else 0
    win_len = len(win_prices) if win_prices is not None else 0
    
    nwe_line, nwe_upper, nwe_lower, nwe_is_up = nwe_data if nwe_data else (None, None, None, None)
    nwe_len = len(nwe_line) if nwe_line is not None else 0
    bar_info = []
    now_epoch = int(time.time())
    for i in range(n):
        raw_ts = int(bar_times[i])
        local_ts = raw_ts + TIME_OFFSET
        dt = datetime.fromtimestamp(local_ts)
        t_min = dt.hour * 60 + dt.minute
        entry = {
            "timestamp": raw_ts,
            "z": round(float(z_arr[i]), 3),
            "spread": round(float(spread_arr[i]), 2),
            "bar_time": dt.strftime("%H:%M"),
            "date": dt.strftime("%Y-%m-%d"),
            "t_min": t_min,
        }
        if z_v1_arr is not None:
            v1_idx = i - (n - v1_len)
            entry["z_v1"] = round(float(z_v1_arr[v1_idx]), 3) if 0 <= v1_idx < v1_len else 0.0
            
        win_val = None
        if win_prices is not None:
            win_idx = i - (n - win_len)
            win_val = float(win_prices[win_idx]) if 0 <= win_idx < win_len else 0.0
            entry["win_price"] = win_val
            
        dt_key = entry["date"] + " " + entry["bar_time"]
        z_di_val = None
        if di_map:
            z_di_val = di_map.get(dt_key)
            if z_di_val is None:
                z_di_val = di_map.get(raw_ts)
            if z_di_val is None:
                z_di_val = di_map.get(local_ts)
        if z_di_val is None:
            z_di_val = bar_info[-1]["z_unfiltered_di"] if bar_info else 0.0
        entry["z_di"] = round(float(z_di_val), 3)
        
        orig_z_wdo = round(float(z_arr[i]), 3)
        orig_z_di_val = round(float(z_di_val), 3)
        
        nv = nu = nl = n_is_up = None
        if nwe_line is not None:
            nwe_idx = i - (n - nwe_len)
            if 0 <= nwe_idx < nwe_len:
                nv = float(nwe_line[nwe_idx])
                nu = float(nwe_upper[nwe_idx])
                nl = float(nwe_lower[nwe_idx])
                n_is_up = bool(nwe_is_up[nwe_idx])
                entry["nwe"] = round(nv, 2)
                entry["nweUpper"] = round(nu, 2)
                entry["nweLower"] = round(nl, 2)
                entry["isUp"] = n_is_up
                entry["is_up"] = n_is_up

        # A bar is closed if it is not the last bar OR its 5-minute window has already elapsed
        is_closed = (i < n - 1) or (now_epoch >= (local_ts + 300))
        setup_eval = _evaluate_bar_setups(
            orig_z_wdo, orig_z_di_val, win_val, nv, nu, nl, n_is_up, t_min,
            active_walls=active_walls, is_closed_bar=is_closed
        )
        entry["z_unfiltered_wdo"] = orig_z_wdo
        entry["z_unfiltered_di"] = orig_z_di_val
        entry.update(setup_eval)

        bar_info.append(entry)

    today = datetime.now().date()
    today_str = today.strftime("%Y-%m-%d")

    session_bars = [b for b in bar_info if SESSION_START <= b["t_min"] <= SESSION_END]
    target_date = today_str
    if not any(b["date"] == today_str for b in session_bars) and session_bars:
        target_date = session_bars[-1]["date"]

    history = []
    for b in session_bars:
        if b["date"] == target_date:
            entry = {k: v for k, v in b.items()}
            entry["i"] = len(history)
            history.append(entry)

    return history


def _update_beta_state(closes_a, closes_b):
    """Hourly beta state machine update. Returns (beta_ols, beta_ref_20d, delta_pct, change_pct, unstable)."""
    today = datetime.now().date()
    now_hour = datetime.now().hour
    now_min = datetime.now().minute

    ref_window = min(BETA_REF_BARS, len(closes_a))
    beta_ref_20d = calc_beta_ols(closes_a[-ref_window:], closes_b[-ref_window:], window=ref_window)

    beta_ols = beta_state["current_beta"]

    is_calc_time = False
    if beta_state["last_calc_date"] != today or beta_state["last_calc_hour"] != now_hour:
        if now_min >= 30 and now_hour in [9, 10, 11, 12, 13, 14, 15, 16, 17]:
            if not (now_hour == 17 and now_min >= 55):
                is_calc_time = True

    if is_calc_time:
        new_b = calc_beta_ols(closes_a, closes_b, window=WINDOW)

        if beta_state["last_calc_hour"] is not None and beta_state["last_calc_date"] == today:
            delta_b = abs(new_b - beta_ols) / abs(beta_ols) * 100 if beta_ols != 0 else 0
            beta_state["unstable"] = bool(delta_b > 15.0)
        else:
            beta_state["unstable"] = False

        beta_state["previous_beta"] = beta_ols
        beta_state["current_beta"] = new_b
        beta_state["last_calc_date"] = today
        beta_state["last_calc_hour"] = now_hour
        beta_ols = new_b

        if now_hour == 17:
            save_beta_ultimo(beta_ols)

    beta_delta_pct = (abs(beta_ols - beta_ref_20d) / abs(beta_ref_20d)) * 100 if beta_ref_20d != 0 else 0.0
    beta_change_pct = ((beta_ols - beta_state["previous_beta"]) / abs(beta_state["previous_beta"])) * 100 if beta_state["previous_beta"] != 0 else 0.0

    # Run daily cointegration test (once per calc time)
    if is_calc_time and len(closes_a) >= BETA_REF_BARS:
        try:
            _, pval, _ = coint(closes_a[-BETA_REF_BARS:], closes_b[-BETA_REF_BARS:])
            _coint_cache["date"] = today
            _coint_cache["is_coint"] = bool(pval < 0.05)
            _coint_cache["pvalue"] = pval
        except Exception:
            pass

    return beta_ols, beta_ref_20d, beta_delta_pct, beta_change_pct, beta_state["unstable"]


def _build_response(current_z, current_rho, half_life, strength,
                     beta_ols, beta_ref_20d, beta_delta_pct, beta_change_pct, beta_unstable,
                     rho_status, beta_status, safe_to_trade,
                     trade_result, history, version="v1"):
    """Build the common response dict for both V1 and V2 endpoints."""
    now = datetime.now()
    return {
        "current_z":       round(current_z, 3),
        "current_rho":     round(current_rho, 3),
        "half_life":       round(half_life, 2) if half_life != float("inf") else 0.0,
        "signal":          get_signal(current_z, hmm_state=_HMM_REGIME_PLACEHOLDER),
        "strength":        round(strength, 1),
        "beta_ols":        round(beta_ols, 4),
        "beta_ref_5d":     round(beta_ols, 4),
        "beta_drift_5d":   0.0,
        "beta_ref_20d":    round(beta_ref_20d, 4),
        "beta_delta_pct":  round(beta_delta_pct, 2),
        "beta_prev":       round(beta_state["previous_beta"], 4),
        "beta_change_pct": round(beta_change_pct, 2),
        "beta_unstable":   beta_unstable,
        "coint_eg": {
            "is_coint": _coint_cache["is_coint"],
            "pvalue":   round(_coint_cache["pvalue"], 4)
        },
        "regime_health": {
            "rho": {
                "value":  round(current_rho, 3),
                "status": rho_status["label"],
                "action": rho_status["action"],
                "color":  rho_status["color"],
                "level":  rho_status["level"],
            },
            "beta": {
                "current":    round(beta_ols, 4),
                "ref_20d":    round(beta_ref_20d, 4),
                "delta_pct":  round(beta_delta_pct, 2),
                "status":     beta_status["label"],
                "action":     beta_status["action"],
                "color":      beta_status["color"],
                "level":      beta_status["level"],
            },
            "safe_to_trade": safe_to_trade,
        },
        "history": history,
        "last_update":     now.strftime("%H:%M:%S"),
        "last_update_iso": now.isoformat(timespec="seconds"),
        "meta": {
            "version":    version,
            "symbol_a":   "WINFUT",
            "symbol_b":   "WDOFUT",
            "di_symbol":  "DIFUT",
            "source":     "PROFIT",
            "beta":       round(beta_ols, 4),
            "window":     WINDOW if version == "v1" else "KALMAN",
            "timeframe":  TF_NAMES.get(TIMEFRAME, str(TIMEFRAME)),
            "hmm_regime": _HMM_REGIME_PLACEHOLDER,
        },
        "trade_engine": {
            "action": trade_result["action"],
            "exit_reason": trade_result.get("exit_reason"),
            "pnl": trade_result.get("pnl"),
            "holding": trade_result.get("holding", False),
            "strategies": trade_result.get("strategies", {}),
        },
        "error": None,
    }


# ─── Endpoints ───────────────────────────────────────────────────────────────

@app.get("/api/regime")
def regime():
    """V1 endpoint — OLS-based regime monitoring (WINFUT x WDOFUT via Profit)."""
    with _mt5_lock:
        return _regime_v1_impl()

def _regime_v1_impl():
    global _cache, _cache_ts

    if time.time() - _cache_ts < CACHE_TTL and _cache:
        return _cache

    needed = max(BARS, BETA_REF_BARS) + WINDOW + 10
    closes_a, times_a, _ = fetch_profit_m5_series("WINFUT", needed)
    closes_b, times_b, _ = fetch_profit_m5_series("WDOFUT", needed)

    if closes_a is None or closes_b is None:
        return {"error": "Sem dados para 'WINFUT'/'WDOFUT' no Profit.", "current_z": 0, "signal": get_signal(0, hmm_state=_HMM_REGIME_PLACEHOLDER), "history": []}

    closes_a, closes_b, times_a = align_profit_series_with_ffill(closes_a, times_a, closes_b, times_b)
    closes_a_stat = build_rollover_adjusted_closes(closes_a, times_a, "WINFUT", anchor_to_latest=False)
    closes_b_stat = build_rollover_adjusted_closes(closes_b, times_a, "WDOFUT", anchor_to_latest=False)

    # Beta state machine
    beta_ols, beta_ref_20d, beta_delta_pct, beta_change_pct, beta_unstable = _update_beta_state(closes_a_stat, closes_b_stat)

    # Z-score + regime health
    spread_arr, z_arr, rho_arr = calc_zscore(closes_a_stat, closes_b_stat, beta=beta_ols)
    half_life = calc_half_life(spread_arr)
    current_spread_sd = np.std(spread_arr[-WINDOW:]) if len(spread_arr) >= WINDOW else 1.0
    current_z = float(z_arr[-1])
    current_rho = float(rho_arr[-1])
    strength = min(100.0, abs(current_z) / 4.0 * 100.0)

    rho_status = get_rho_status(current_rho)
    beta_status_d = get_beta_status(beta_delta_pct)
    safe_to_trade = bool(rho_status["level"] < 2 and beta_status_d["level"] < 2 and _coint_cache["pvalue"] < 0.10 and not beta_unstable)

    # Legacy V1 endpoint is read-only: do NOT trigger _trade_engine.evaluate() with unfiltered V1 OLS z-score
    open_trades = _trade_engine._get_open_trades()
    any_holding = any(t is not None for t in open_trades.values())
    trade_result = {
        "action": "HOLDING" if any_holding else "WAIT",
        "holding": any_holding,
        "exit_reason": None,
        "pnl": None,
        "strategies": {},
    }

    history = _build_history(times_a[-BARS:], z_arr, spread_arr, win_prices=closes_a[-BARS:])

    _cache = _build_response(
        current_z, current_rho, half_life, strength,
        beta_ols, beta_ref_20d, beta_delta_pct, beta_change_pct, beta_unstable,
        rho_status, beta_status_d, safe_to_trade,
        trade_result, history, version="v1_ols",
    )
    _cache_ts = time.time()
    return _cache


@app.get("/api/v2/regime")
def regime_v2():
    """V2 endpoint — Kalman-based regime monitoring + Johansen gate (WINFUT x WDOFUT x DIFUT via Profit)."""
    with _v2_lock:
        return _regime_v2_impl()

def _regime_v2_impl():
    global _v2_cache, _v2_cache_ts

    if time.time() - _v2_cache_ts < CACHE_TTL and _v2_cache:
        return _v2_cache

    closes_a, times_a, win_meta = fetch_profit_m5_series("WINFUT", 50000)
    closes_b, times_b, _ = fetch_profit_m5_series("WDOFUT", 50000)
    win_bars_by_ts = win_meta.get("bars_ByTs", {}) if isinstance(win_meta, dict) else {}

    if closes_a is None or closes_b is None:
        return {"error": "Sem dados do Profit.", "current_z": 0, "signal": get_signal(0, hmm_state=_HMM_REGIME_PLACEHOLDER), "history": []}

    ac_full, bc_full, tc_full = align_profit_series_with_ffill(closes_a, times_a, closes_b, times_b)
    idx_anchor = int(np.searchsorted(tc_full, ANCHOR_2026_TS))
    if 0 < idx_anchor < len(tc_full) - 600:
        ac_full = ac_full[idx_anchor:]
        bc_full = bc_full[idx_anchor:]
        tc_full = tc_full[idx_anchor:]

    ac_stat = build_rollover_adjusted_closes(ac_full, tc_full, "WINFUT", anchor_to_latest=False)
    bc_stat = build_rollover_adjusted_closes(bc_full, tc_full, "WDOFUT", anchor_to_latest=False)

    # Always keep _di_cache synchronized to the current poll cycle
    try:
        di_regime()
    except Exception:
        pass

    # Kalman filter anchored to 2026-01-02 (first 500 bars of 2026) — zero sliding-window drift (with prefix cache)
    import copy as _copy
    prefix_key = (len(tc_full) - 1, int(tc_full[-2]) if len(tc_full) >= 2 else 0, float(ac_stat[-2]) if len(ac_stat) >= 2 else 0.0)
    if getattr(_regime_v2_impl, "_kf_prefix_key", None) == prefix_key and len(ac_stat) >= 2:
        kf = _copy.deepcopy(_regime_v2_impl._kf_prefix_obj)
        spreads = list(_regime_v2_impl._kf_prefix_spreads)
        kf_betas = list(_regime_v2_impl._kf_prefix_betas)
        beta_current, spread_last, _ = kf.update(float(ac_stat[-1]), float(bc_stat[-1]))
        spreads.append(spread_last)
        kf_betas.append(beta_current)
    else:
        init_win_len = min(500, len(ac_stat))
        if init_win_len > 50 and np.std(bc_stat[:init_win_len]) > 1e-6:
            init_b_wdo, init_a_wdo = np.polyfit(bc_stat[:init_win_len], ac_stat[:init_win_len], 1)
            if init_b_wdo >= 0:
                init_b_wdo = BETA_INITIAL
                init_a_wdo = float(ac_stat[0] - init_b_wdo * bc_stat[0])
        else:
            init_b_wdo = BETA_INITIAL
            init_a_wdo = float(ac_stat[0] - init_b_wdo * bc_stat[0]) if len(ac_stat) > 0 else 0.0

        kf = KalmanBetaFilter(initial_beta=float(init_b_wdo), initial_alpha=float(init_a_wdo), trans_cov=WDO_KALMAN_Q, obs_cov=WDO_KALMAN_R)
        spreads, kf_betas = [], []
        beta_current = float(init_b_wdo)
        for idx_k, (y, x) in enumerate(zip(ac_stat, bc_stat)):
            if idx_k == len(ac_stat) - 1 and len(ac_stat) >= 2:
                _regime_v2_impl._kf_prefix_key = prefix_key
                _regime_v2_impl._kf_prefix_obj = _copy.deepcopy(kf)
                _regime_v2_impl._kf_prefix_spreads = list(spreads)
                _regime_v2_impl._kf_prefix_betas = list(kf_betas)
            beta, spread, var = kf.update(float(y), float(x))
            spreads.append(spread)
            kf_betas.append(beta)
            beta_current = beta

    tail_len = max(BARS + WDO_KALMAN_W + 10, 400)
    z_tail = KalmanBetaFilter.rolling_zscore(spreads[-tail_len:], window=WDO_KALMAN_W)
    z_scores_full = ([0.0] * max(0, len(spreads) - len(z_tail))) + list(z_tail)
    ref_20d_win = min(BETA_REF_BARS, len(kf_betas))
    beta_ref_20d = float(np.mean(kf_betas[-ref_20d_win:]) if ref_20d_win > 0 else beta_current)

    # Johansen gate evaluated on full aligned series with bar timestamp tracking
    joh_open, joh_ratio, joh_conv, joh_beta = _compute_johansen_gate(
        ac_stat, bc_stat, _joh_wdo_state, len(ac_stat), last_bar_ts=int(tc_full[-1])
    )
    
    # ── NWE computation BEFORE slicing (ancorada no contrato vigente para D-1 sem salto) ──
    nwe_lookback_bars = min(len(ac_full), BARS + 200)
    ac_nwe = build_rollover_adjusted_closes(
        ac_full[-nwe_lookback_bars:], tc_full[-nwe_lookback_bars:], "WINFUT", anchor_to_latest=True
    )
    nwe_line_full, nwe_upper_full, nwe_lower_full, nwe_is_up_full = calc_nwe_with_bands(
        ac_nwe, bandwidth=NWE_BANDWIDTH, lookback=NWE_LOOKBACK, mult_mae=NWE_MULT_MAE
    )

    # ── Slice after burn-in to keep payload and NWE/OLS fast ────────────
    if len(ac_full) > BARS:
        ac, bc, tc = ac_full[-BARS:], bc_full[-BARS:], tc_full[-BARS:]
        ac_tail_stat, bc_tail_stat = ac_stat[-BARS:], bc_stat[-BARS:]
        spreads = spreads[-BARS:]
        kf_betas = kf_betas[-BARS:]
        z_scores = z_scores_full[-BARS:]
        nwe_line = nwe_line_full[-BARS:]
        nwe_upper = nwe_upper_full[-BARS:]
        nwe_lower = nwe_lower_full[-BARS:]
        nwe_is_up_arr = nwe_is_up_full[-BARS:]
    else:
        ac, bc, tc = ac_full, bc_full, tc_full
        ac_tail_stat, bc_tail_stat = ac_stat, bc_stat
        z_scores = z_scores_full
        nwe_line = nwe_line_full
        nwe_upper = nwe_upper_full
        nwe_lower = nwe_lower_full
        nwe_is_up_arr = nwe_is_up_full

    current_z = float(z_scores[-1])
    current_spread_sd = np.std(spreads[-40:]) if len(spreads) >= 40 else 1.0

    # V1 OLS z-scores + rho (keep for trade engine, not for display)
    beta_ols_real = beta_state["current_beta"]
    spread_v1, z_v1_arr, rho_arr = calc_zscore(ac_tail_stat, bc_tail_stat, beta=beta_ols_real)
    current_rho = float(rho_arr[-1])
    rho_status = get_rho_status(current_rho)

    # Beta health
    beta_delta_pct = (abs(beta_current - beta_ref_20d) / abs(beta_ref_20d) * 100) if beta_ref_20d != 0 else 0
    beta_status_d = get_beta_status(beta_delta_pct)
    safe_to_trade = bool(rho_status["level"] < 2 and beta_status_d["level"] < 2)
    nwe_is_up_now = bool(nwe_is_up_arr[-1])
    nwe_upper_now = float(nwe_upper[-1])
    nwe_lower_now = float(nwe_lower[-1])

    # Trade engine (Consenso WDO + DI + NWE filters)
    now_dt = datetime.now()
    z_di = _di_cache.get("current_z", 0.0) if _di_cache else 0.0
    
    # ── Bar-close gate: entries only on confirmed bar close ──────────
    last_bar_ts = int(tc[-1])
    bar_close_confirmed = False
    if not hasattr(_regime_v2_impl, "_last_bar_ts"):
        _regime_v2_impl._last_bar_ts = last_bar_ts
    elif _regime_v2_impl._last_bar_ts != last_bar_ts:
        bar_close_confirmed = True
        _regime_v2_impl._last_bar_ts = last_bar_ts
        di_regime()

    # Re-fetch DI cache after forced update
    z_di = _di_cache.get("current_z", 0.0) if _di_cache else 0.0

    # On confirmed bar close, evaluate entry criteria using the just-closed bar [-2] to avoid newborn tick noise
    eval_z_wdo = float(z_scores[-2]) if (bar_close_confirmed and len(z_scores) > 1) else current_z
    eval_z_di = float(_di_cache["history"][-2]["z"]) if (bar_close_confirmed and _di_cache and len(_di_cache.get("history", [])) > 1) else float(z_di)
    eval_win_px = float(ac[-2]) if (bar_close_confirmed and len(ac) > 1) else float(ac[-1])
    eval_wdo_px = float(bc[-2]) if (bar_close_confirmed and len(bc) > 1) else float(bc[-1])
    eval_nwe_up = bool(nwe_is_up_arr[-2]) if (bar_close_confirmed and len(nwe_is_up_arr) > 1) else nwe_is_up_now
    eval_nwe_upper = float(nwe_upper[-2]) if (bar_close_confirmed and len(nwe_upper) > 1) else nwe_upper_now
    eval_nwe_lower = float(nwe_lower[-2]) if (bar_close_confirmed and len(nwe_lower) > 1) else nwe_lower_now

    active_walls = get_gex_walls()
    trade_result = _trade_engine.evaluate(
        z_wdo=eval_z_wdo, z_di=eval_z_di,
        win_price=eval_win_px, wdo_price=eval_wdo_px,
        rho=current_rho, beta_safe=safe_to_trade, hmm_state=_HMM_REGIME_PLACEHOLDER,
        hour=now_dt.hour, minute=now_dt.minute, beta_value=beta_current,
        nwe_is_up=eval_nwe_up, nwe_upper=eval_nwe_upper, nwe_lower=eval_nwe_lower,
        bar_close_confirmed=bar_close_confirmed,
        walls=active_walls,
    )

    di_map = {}
    if _di_cache and "history" in _di_cache:
        for dh in _di_cache["history"]:
            dt_str = dh.get("date", "") + " " + dh.get("bar_time", "")
            di_map[dt_str] = dh.get("z", 0.0)
            if dh.get("timestamp") is not None:
                di_map[int(dh["timestamp"])] = dh.get("z", 0.0)
            try:
                local_dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M")
                di_map[int(local_dt.timestamp())] = dh.get("z", 0.0)
            except Exception:
                pass

    live_history = _build_history(
        tc, z_scores, spreads, win_prices=ac,
        nwe_data=(nwe_line, nwe_upper, nwe_lower, nwe_is_up_arr),
        di_map=di_map,
        active_walls=active_walls,
    )
    active_date_str = live_history[-1]["date"] if live_history else datetime.now().strftime("%Y-%m-%d")

    # Persist all closed bars of active_date_str into bar_history so closed bars are permanently frozen
    if getattr(_regime_v2_impl, "_db_hist_date", None) != active_date_str or not hasattr(_regime_v2_impl, "_db_hist_cache"):
        db_hist_all = load_bar_history(days=5, active_walls=active_walls)
        _regime_v2_impl._db_hist_cache = [h for h in db_hist_all if h.get("date") == active_date_str]
        _regime_v2_impl._db_hist_date = active_date_str
    db_hist = _regime_v2_impl._db_hist_cache
    db_keys = {h["date"] + " " + h["bar_time"] for h in db_hist}

    wdo_by_ts = {int(t): float(b_px) for t, b_px in zip(tc, bc)}
    now_epoch = int(time.time())
    newly_saved = False
    for idx_lh, lh in enumerate(live_history):
        ts_key = lh["date"] + " " + lh["bar_time"]
        raw_ts = int(lh.get("timestamp", 0))
        local_ts = raw_ts + TIME_OFFSET
        is_closed = (idx_lh < len(live_history) - 1) or (now_epoch >= (local_ts + 300))
        if is_closed and ts_key not in db_keys and raw_ts > 0:
            save_bar_history(
                timestamp=raw_ts,
                date_str=lh["date"],
                bar_time=lh["bar_time"],
                win_price=float(lh.get("win_price") or 0.0),
                wdo_price=float(wdo_by_ts.get(raw_ts, 0.0)),
                di_price=0.0,
                spread_wdo=float(lh.get("spread") or 0.0),
                spread_di=0.0,
                z_wdo=float(lh.get("z") or 0.0),
                z_di=float(lh.get("z_di") or 0.0),
                nwe_center=lh.get("nwe"),
                nwe_upper=lh.get("nweUpper"),
                nwe_lower=lh.get("nweLower"),
                nwe_is_up=bool(lh.get("isUp")),
                flow_json=None,
            )
            newly_saved = True

    if newly_saved:
        db_hist_all = load_bar_history(days=5, active_walls=active_walls)
        db_hist = [h for h in db_hist_all if h.get("date") == active_date_str]
        _regime_v2_impl._db_hist_cache = db_hist
        _regime_v2_impl._db_hist_date = active_date_str

    merged_map = {}
    for lh in live_history:
        ts_str = lh["date"] + " " + lh["bar_time"]
        merged_map[ts_str] = lh

    live_last_key = (live_history[-1]["date"] + " " + live_history[-1]["bar_time"]) if live_history else None
    live_last_closed = False
    if live_history:
        live_last_closed = now_epoch >= (int(live_history[-1].get("timestamp", 0)) + TIME_OFFSET + 300)

    for db_h in db_hist:
        ts_str = db_h["date"] + " " + db_h["bar_time"]
        # Freeze all closed bars from DB; keep the currently forming open bar live
        if ts_str != live_last_key or live_last_closed:
            merged_map[ts_str] = db_h

    history = []
    for k in sorted(merged_map.keys()):
        item = dict(merged_map[k])
        item["i"] = len(history)
        history.append(item)

    # Attach real Profit broker flow data and M5 OHLC to bars
    profit_flow_bundle = get_profit_day_flow_bundle(active_date_str)
    snap_by_bt = {s["time"]: {"WIN": s["WIN"], "WDO": s["WDO"]} for s in profit_flow_bundle.get("history", [])}
    current_flow = profit_flow_bundle.get("current", _get_current_flow_data())
    for h in history:
        bt = h.get("bar_time", "")
        h["flow"] = snap_by_bt.get(bt, current_flow)
        raw_ts_h = int(h.get("timestamp") or 0)
        b_ohlc = win_bars_by_ts.get(raw_ts_h, {})
        px_h = float(h.get("win_price") or 0.0)
        h["win_open"] = float(b_ohlc.get("open", px_h))
        h["win_high"] = float(b_ohlc.get("high", px_h))
        h["win_low"] = float(b_ohlc.get("low", px_h))

    day_trades = simulate_day_statarb_trades(history, active_walls)

    sig_data = get_signal(current_z, current_spread_sd, beta_current, hmm_state=_HMM_REGIME_PLACEHOLDER)

    res = _build_response(
        current_z, current_rho, 0, min(100.0, abs(current_z) / 4.0 * 100.0),
        beta_current, beta_ref_20d, beta_delta_pct, 0.0, beta_status_d["level"] >= 2,
        rho_status, beta_status_d, safe_to_trade,
        trade_result, history, version="v2_kalman",
    )
    res["day_trades"] = day_trades
    res["beta_kalman"] = round(float(beta_current), 4)
    res["beta_ols_real"] = round(float(beta_ols_real), 4)
    res["johansen_gate"] = {
        "open": joh_open,
        "trace_ratio": joh_ratio,
        "conviction": joh_conv,
        "joh_beta": round(joh_beta, 4) if joh_beta is not None else None,
    }
    # NWE state for dashboard
    res["nwe"] = {
        "is_up": nwe_is_up_now,
        "upper": round(nwe_upper_now, 2),
        "lower": round(nwe_lower_now, 2),
        "center": round(float(nwe_line[-1]), 2),
    }
    _v2_cache = res
    _v2_cache_ts = time.time()
    return res


# ─── DI Pair Trading Endpoint ────────────────────────────────────────────────

def _get_di_signal(z, z_entry=DI_Z_ENTRY, z_anomaly=DI_Z_ANOMALY):
    """Signal logic for WIN×DI pair (inverse relationship).
    
    DI sobe → WIN cai (juros altos = bolsa cai)
    z > 0 means WIN is high relative to DI → expect WIN to fall
    z < 0 means WIN is low relative to DI → expect WIN to rise
    """
    az = abs(z)
    if az >= z_anomaly:
        return {"id": "anomalia", "label": "ANOMALIA", "sub": "Nao operar — relacao WIN×DI fora do padrao",
                "win": None, "di": None, "color": "#ff3860"}
    if z >= z_entry:
        return {"id": "vendeWin", "label": "VENDE WIN · COMPRA DI",
                "sub": "WIN sobrevalorizado vs DI — spread revertendo",
                "win": "VENDER", "di": "COMPRAR", "color": "#ff6b6b"}
    if z <= -z_entry:
        return {"id": "compraWin", "label": "COMPRA WIN · VENDE DI",
                "sub": "WIN subvalorizado vs DI — spread revertendo",
                "win": "COMPRAR", "di": "VENDER", "color": "#51cf66"}
    if az >= DI_Z_ATTENTION:
        return {"id": "atencao", "label": "ZONA DE DIVERGENCIA",
                "sub": f"Aguardar Z atingir +/-{z_entry} para entrar",
                "win": None, "di": None, "color": "#f5a623"}
    return {"id": "neutro", "label": "AGUARDAR",
            "sub": "Spread WIN×DI em equilibrio",
            "win": None, "di": None, "color": "#445560"}


@app.get("/api/di-regime")
def di_regime():
    """WIN×DI pair trading — Johansen z-score + gate (WINFUT x DIFUT via Profit)."""
    with _di_lock:
        return _di_regime_impl()

def _di_regime_impl():
    global _di_cache, _di_cache_ts, _di_beta_state, _di_coint_cache

    if time.time() - _di_cache_ts < CACHE_TTL and _di_cache:
        return _di_cache

    closes_win, times_win, _ = fetch_profit_m5_series("WINFUT", 50000)
    closes_di, times_di, di_meta = fetch_profit_m5_series("DIFUT", 50000)

    if closes_win is None or closes_di is None:
        return {"error": "Sem dados para 'WINFUT'/'DIFUT' no Profit.",
                "current_z": 0, "signal": _get_di_signal(0), "history": []}

    closes_win, closes_di, times_win = align_profit_series_with_ffill(closes_win, times_win, closes_di, times_di)
    idx_anchor = int(np.searchsorted(times_win, ANCHOR_2026_TS))
    if 0 < idx_anchor < len(times_win) - 600:
        closes_win = closes_win[idx_anchor:]
        closes_di = closes_di[idx_anchor:]
        times_win = times_win[idx_anchor:]

    closes_win_stat = build_rollover_adjusted_closes(closes_win, times_win, "WINFUT", anchor_to_latest=False)
    today = datetime.now().date()

    # ── Johansen gate + beta ──────────────────────────────────────────
    joh_open, joh_ratio, joh_conv, joh_beta = _compute_johansen_gate(
        closes_win_stat, closes_di, _joh_di_state, len(closes_win_stat), last_bar_ts=int(times_win[-1])
    )

    # ── DI Kalman z-score anchored to 2026-01-02 (first 500 bars of 2026, with prefix cache) ──
    import copy as _copy
    di_prefix_key = (len(times_win) - 1, int(times_win[-2]) if len(times_win) >= 2 else 0, float(closes_win_stat[-2]) if len(closes_win_stat) >= 2 else 0.0)
    if getattr(_di_regime_impl, "_kf_prefix_key", None) == di_prefix_key and len(closes_win_stat) >= 2:
        kf_di = _copy.deepcopy(_di_regime_impl._kf_prefix_obj)
        spreads = list(_di_regime_impl._kf_prefix_spreads)
        kf_betas = list(_di_regime_impl._kf_prefix_betas)
        beta_last, spread_last, _ = kf_di.update(float(closes_win_stat[-1]), float(closes_di[-1]))
        spreads.append(spread_last)
        kf_betas.append(beta_last)
    else:
        init_win_len = min(500, len(closes_win_stat))
        if init_win_len > 50 and np.std(closes_di[:init_win_len]) > 1e-6:
            b, a = np.polyfit(closes_di[:init_win_len], closes_win_stat[:init_win_len], 1)
            if b >= 0:
                init_beta = DI_BETA_INITIAL
                init_alpha = float(closes_win_stat[0] - init_beta * closes_di[0])
            else:
                init_beta, init_alpha = b, a
        else:
            init_beta = DI_BETA_INITIAL
            init_alpha = float(closes_win_stat[0] - init_beta * closes_di[0]) if len(closes_win_stat) > 0 else 260000.0

        kf_di = KalmanBetaFilter(initial_beta=init_beta, initial_alpha=init_alpha, trans_cov=DI_KALMAN_Q, obs_cov=DI_KALMAN_R)
        spreads = []
        kf_betas = []
        for idx_k, (y, x) in enumerate(zip(closes_win_stat, closes_di)):
            if idx_k == len(closes_win_stat) - 1 and len(closes_win_stat) >= 2:
                _di_regime_impl._kf_prefix_key = di_prefix_key
                _di_regime_impl._kf_prefix_obj = _copy.deepcopy(kf_di)
                _di_regime_impl._kf_prefix_spreads = list(spreads)
                _di_regime_impl._kf_prefix_betas = list(kf_betas)
            beta, spread, _ = kf_di.update(float(y), float(x))
            spreads.append(spread)
            kf_betas.append(beta)
        
    beta_current = kf_betas[-1]
    
    tail_di_len = max(DI_BARS + DI_KALMAN_W + 10, 400)
    spread_arr = np.array(spreads[-tail_di_len:])
    z_tail = KalmanBetaFilter.rolling_zscore(spreads[-tail_di_len:], window=DI_KALMAN_W)
    z_arr = np.array(z_tail)
    di_bars_by_ts = di_meta.get("bars_ByTs", {})
    for idx_t, ts_val in enumerate(times_win[-len(z_arr):]):
        exact_z = di_bars_by_ts.get(int(ts_val), {}).get("z_di_exact")
        if exact_z is not None and idx_t < len(z_arr):
            z_arr[idx_t] = float(exact_z)
    current_z = float(z_arr[-1]) if len(z_arr) > 0 else 0.0

    # NaN protection
    if math.isnan(beta_current) or math.isnan(current_z):
        return {"error": "OLS NaN", "current_z": 0, "signal": _get_di_signal(0), "history": []}

    method_label = "kalman"

    # Rho (correlation) — use Kalman beta on tail
    _, _, rho_arr = calc_zscore(closes_win_stat[-tail_di_len:], closes_di[-tail_di_len:], beta=beta_current)
    current_rho = float(rho_arr[-1]) if len(rho_arr) > 0 and not math.isnan(float(rho_arr[-1])) else 0.0

    half_life = calc_half_life(spread_arr)
    strength = min(100.0, abs(current_z) / 4.0 * 100.0)

    # ── Beta tracking ─────────────────────────────────────────────────
    ref_window = min(DI_BETA_REF_BARS, len(closes_win_stat))
    beta_ref_20d = calc_beta_ols(closes_win_stat[-ref_window:], closes_di[-ref_window:], window=ref_window)

    prev_beta = _di_beta_state["current_beta"]
    if prev_beta == DI_BETA_INITIAL:
        prev_beta = beta_current
    _di_beta_state["previous_beta"] = prev_beta
    _di_beta_state["current_beta"] = beta_current
    _di_beta_state["last_calc_date"] = today

    beta_delta_pct = (abs(beta_current - beta_ref_20d) / abs(beta_ref_20d)) * 100 if beta_ref_20d != 0 else 0.0
    beta_change_pct = ((beta_current - prev_beta) / abs(prev_beta)) * 100 if prev_beta != 0 else 0.0
    _di_beta_state["unstable"] = bool(abs(beta_change_pct) > 15.0)

    # ── Cointegration test Engle-Granger (legacy, once per day) ───────
    if _di_coint_cache["date"] != today and len(closes_win_stat) >= DI_BETA_REF_BARS:
        try:
            _, pval, _ = coint(closes_win_stat[-DI_BETA_REF_BARS:], closes_di[-DI_BETA_REF_BARS:])
            _di_coint_cache["date"] = today
            _di_coint_cache["is_coint"] = bool(pval < 0.05)
            _di_coint_cache["pvalue"] = pval
        except Exception:
            pass

    rho_status = get_rho_status(current_rho)
    beta_status_d = get_beta_status(beta_delta_pct)
    safe_to_trade = bool(rho_status["level"] < 2 and beta_status_d["level"] < 2)

    # ── History ───────────────────────────────────────────────────────
    n_z = len(z_arr)
    history = _build_history(times_win[-n_z:], z_arr, spread_arr[-n_z:])

    # Force signal from Kalman Z
    signal = _get_di_signal(current_z)

    now = datetime.now()
    _di_cache = {
        "current_z": round(current_z, 3),
        "current_rho": round(current_rho, 3),
        "half_life": round(half_life, 2) if half_life != float("inf") else 0.0,
        "signal": signal,
        "strength": round(strength, 1),
        "beta_ols": round(float(beta_current), 4),
        "beta_ref_20d": round(float(beta_ref_20d), 4),
        "beta_delta_pct": round(beta_delta_pct, 2),
        "beta_prev": round(float(_di_beta_state["previous_beta"]), 4),
        "beta_change_pct": round(beta_change_pct, 2),
        "beta_unstable": _di_beta_state["unstable"],
        "coint_eg": {
            "is_coint": _di_coint_cache["is_coint"],
            "pvalue": round(_di_coint_cache["pvalue"], 4),
        },
        "johansen_gate": {
            "open": joh_open,
            "trace_ratio": joh_ratio,
            "conviction": joh_conv,
            "joh_beta": round(float(joh_beta), 4) if joh_beta is not None else None,
        },
        "regime_health": {
            "rho": {
                "value": round(current_rho, 3),
                "status": rho_status["label"],
                "action": rho_status["action"],
                "color": rho_status["color"],
                "level": rho_status["level"],
            },
            "beta": {
                "current": round(float(beta_current), 4),
                "ref_20d": round(float(beta_ref_20d), 4),
                "delta_pct": round(beta_delta_pct, 2),
                "status": beta_status_d["label"],
                "action": beta_status_d["action"],
                "color": beta_status_d["color"],
                "level": beta_status_d["level"],
            },
            "safe_to_trade": safe_to_trade,
        },
        "history": history,
        "last_update": now.strftime("%H:%M:%S"),
        "last_update_iso": now.isoformat(timespec="seconds"),
        "meta": {
            "version": f"di_{method_label}",
            "symbol_a": "WINFUT",
            "symbol_b": "DIFUT",
            "source": "PROFIT",
            "beta": round(float(beta_current), 4),
            "kalman_q": DI_KALMAN_Q,
            "kalman_r": DI_KALMAN_R,
            "kalman_w": DI_KALMAN_W,
            "timeframe": TF_NAMES.get(TIMEFRAME, str(TIMEFRAME)),
        },
        "error": None,
    }
    _di_cache_ts = time.time()
    return _di_cache


_last_health_mt5 = {
    "mt5_connected": False,
    "terminal_name": "Profit Native DB + RTD",
    "terminal_path": "Nelogica/Scalper & Profit",
}


def _probe_mt5_health_nonblocking() -> None:
    """Atualiza status do MT5 em background sem bloquear se _mt5_lock estiver ocupado."""
    global _last_health_mt5
    acquired = _mt5_lock.acquire(blocking=False)
    if not acquired:
        return
    try:
        connected = connect_mt5()
        info = mt5.terminal_info() if connected else None
        _last_health_mt5 = {
            "mt5_connected": connected,
            "terminal_name": info.name if info else "Profit Native DB + RTD",
            "terminal_path": info.path if info else "Nelogica/Scalper & Profit",
        }
    except Exception:
        pass
    finally:
        _mt5_lock.release()


async def _health_mt5_refresh_loop() -> None:
    """Atualiza _last_health_mt5 periodicamente em background sem bloquear /health."""
    try:
        await asyncio.sleep(1.0)
        loop = asyncio.get_running_loop()
        while True:
            try:
                await loop.run_in_executor(_single_mt5_executor, _probe_mt5_health_nonblocking)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[AVISO] Erro no loop de health MT5: {e}")
            await asyncio.sleep(20.0)
    except asyncio.CancelledError:
        return


@app.get("/health")
async def health():
    now_t = time.time()
    return {
        **_last_health_mt5,
        "profit_connected": True,
        "configured_path": MT5_PATH or "(automatico)",
        "symbol_a": "WINFUT",
        "symbol_b": "WDOFUT",
        "di_symbol": "DIFUT",
        "pid": os.getpid(),
        "uptime_sec": round(max(0.0, now_t - _server_start_ts), 1),
        "heartbeat_ts": round(_heartbeat_ts, 3),
        "heartbeat_age_sec": round(max(0.0, now_t - _heartbeat_ts), 2),
    }


@app.get("/api/performance")
def get_performance():
    try:
        return _trade_engine.get_performance(limit=50)
    except Exception as e:
        return {"error": str(e)}


@app.get("/api/gex-walls")
def get_gex_walls():
    import json
    try:
        for cand in [
            os.path.join("gex", "data", "win_walls_cache.json"),
            os.path.join("gex", "data", "magicwalls_gex_win_daily.json"),
            os.path.join("gex", "data", "magicwalls_gex_win_history.json"),
            os.path.join("gex", "data", "jumba_gex_win_daily.json"),
            os.path.join("gex", "data", "jumba_gex_win_history.json"),
        ]:
            if os.path.exists(cand):
                with open(cand, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict) and "walls" in data:
                        return data["walls"]
                    elif isinstance(data, dict) and data:
                        latest_key = sorted(data.keys())[-1]
                        entry = data[latest_key]
                        if isinstance(entry, dict) and "walls" in entry:
                            return entry["walls"]
    except Exception as e:
        print(f"Erro ao ler walls localmente: {e}")
    return []


def _read_text_safe(path: str) -> str:
    if not os.path.exists(path):
        return ""
    for enc in ("utf-8", "latin-1"):
        try:
            with open(path, "r", encoding=enc) as f:
                return f.read()
        except Exception:
            continue
    return ""


def _read_json_safe(path: str) -> dict:
    import json
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _to_float_safe(val, default=None):
    if val is None:
        return default
    try:
        return float(str(val).replace(",", ".").strip())
    except Exception:
        return default


def _parse_win_report(text: str) -> dict:
    import re
    out = {}
    if not text:
        return out
    m_date = re.search(r"Data:\s*(\d{2}/\d{2}/\d{4})", text)
    if m_date:
        out["report_date"] = m_date.group(1)
    m_flip = re.search(r"Gamma Flip Point:\s*([0-9]+(?:[.,][0-9]+)?)", text)
    if m_flip:
        out["gamma_flip"] = _to_float_safe(m_flip.group(1))
    m_status = re.search(r"Status Atual:\s*(.+)", text)
    if m_status:
        out["status"] = m_status.group(1).strip()
    m_bias = re.search(r"Vi[eé]s do Dia:\s*(.+)", text)
    if m_bias:
        out["bias"] = m_bias.group(1).strip()
    m_great = re.search(r"A Grande Muralha.*?:\s*\r?\n\s*-\s*([0-9]+(?:[.,][0-9]+)?)(?:\s*\(([^)]+)\))?", text, re.S)
    if m_great:
        out["great_wall"] = {
            "price": _to_float_safe(m_great.group(1)),
            "note": (m_great.group(2) or "").strip(),
        }
    m_res = re.search(r"Resist[eê]ncia Imediata:\s*([0-9]+(?:[.,][0-9]+)?)", text)
    if m_res:
        out["immediate_resistance"] = _to_float_safe(m_res.group(1))
    m_sup = re.search(r"Suporte Imediato:\s*([0-9]+(?:[.,][0-9]+)?)", text)
    if m_sup:
        out["immediate_support"] = _to_float_safe(m_sup.group(1))
    m_conc = re.search(r"CONCLUS[AÃ]O PARA O PREG[AÃ]O:\s*\r?\n(.+?)(?:\r?\n=+\s*$|\Z)", text, re.S)
    if m_conc:
        out["conclusion"] = " ".join(line.strip() for line in m_conc.group(1).splitlines() if line.strip())
    return out


def _parse_wdo_report(text: str) -> dict:
    import re
    out = {}
    if not text:
        return out
    m_ref = re.search(r"Vencimento de Referencia:\s*(\S+)\s*\|\s*Data Ref:\s*(\d{2}/\d{2}/\d{4})", text)
    if m_ref:
        out["expiry"] = m_ref.group(1).strip()
        out["report_date"] = m_ref.group(2).strip()
    m_cur = re.search(r"D[oó]lar Futuro Atual:\s*([0-9]+(?:[.,][0-9]+)?)\s*(?:\(([^)]+)\))?", text)
    if m_cur:
        out["current_price"] = _to_float_safe(m_cur.group(1))
        if m_cur.group(2):
            out["contract"] = m_cur.group(2).strip()
    m_flip = re.search(r"Gamma Flip Point:\s*([0-9]+(?:[.,][0-9]+)?)", text)
    if m_flip:
        out["gamma_flip"] = _to_float_safe(m_flip.group(1))
    m_reg = re.search(r"Regime de Gamma:\s*(.+)", text)
    if m_reg:
        out["status"] = m_reg.group(1).strip()
    m_bias = re.search(r"Vies do Dia:\s*(.+)", text)
    if m_bias:
        out["bias"] = m_bias.group(1).strip()
    m_min = re.search(r"MIN GAMMA[^:]*:\s*(?:DOL\s*)?([0-9]+(?:[.,][0-9]+)?)", text)
    if m_min:
        out["min_gamma"] = _to_float_safe(m_min.group(1))
    m_max = re.search(r"MAX GAMMA[^:]*:\s*(?:DOL\s*)?([0-9]+(?:[.,][0-9]+)?)", text)
    if m_max:
        out["max_gamma"] = _to_float_safe(m_max.group(1))
    return out


def _parse_economic_calendar(text: str) -> dict:
    import re
    if not text:
        return {"date": "", "events": []}
    cal_date = ""
    m_date = re.search(r"CALENDARIO ECONOMICO.*?-\s*(\d{2}/\d{2}/\d{4})", text)
    if m_date:
        cal_date = m_date.group(1)

    impact_rank = {"ALTO": 0, "MEDIO": 1, "BAIXO": 2}
    current_impact = "MEDIO"
    parsed = []

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        upper = line.upper()
        if "ALTO IMPACTO" in upper:
            current_impact = "ALTO"
            continue
        if "MEDIO IMPACTO" in upper or "MÉDIO IMPACTO" in upper:
            current_impact = "MEDIO"
            continue
        if "BAIXO IMPACTO" in upper:
            current_impact = "BAIXO"
            continue

        m_ev = re.match(r"^-\s*\[(\d{2}:\d{2})\]\s*\[([A-Z]{2,4})\]\s*(.+)$", line)
        if not m_ev:
            continue
        ev_time, ev_curr, rest = m_ev.group(1), m_ev.group(2), m_ev.group(3).strip()
        detail = ""
        title = rest
        m_det = re.search(r"\s*(\[(?:Prev|Proj|Atual)[^\]]*\])$", rest)
        if m_det:
            detail = m_det.group(1).strip("[] ")
            title = rest[:m_det.start()].strip()
        parsed.append({
            "time": ev_time,
            "currency": ev_curr,
            "title": title,
            "impact": current_impact,
            "detail": detail,
        })

    has_high_or_med = any(e["impact"] in ("ALTO", "MEDIO") for e in parsed)
    filtered = []
    for ev in parsed:
        is_cftc = "CFTC" in ev["title"].upper() or "ESPECULADORES" in ev["title"].upper()
        if has_high_or_med and ev["impact"] == "BAIXO" and is_cftc:
            continue
        filtered.append(ev)

    if not filtered:
        filtered = parsed

    filtered.sort(key=lambda e: (impact_rank.get(e["impact"], 9), e["time"]))
    return {"date": cal_date, "events": filtered[:8]}


def _parse_morning_brief_files() -> dict:
    win_cache = _read_json_safe(os.path.join("gex", "data", "win_walls_cache.json"))
    wdo_cache = _read_json_safe(os.path.join("gex", "data", "usd_brl_walls_cache.json"))

    win_report = _parse_win_report(_read_text_safe(os.path.join("gex", "docs", "DAILY_REPORT.txt")))
    wdo_report = _parse_wdo_report(_read_text_safe(os.path.join("gex", "docs", "DAILY_REPORT_DOL.txt")))
    calendar = _parse_economic_calendar(_read_text_safe(os.path.join("gex", "docs", "DAILY_ECONOMIC_CALENDAR.txt")))

    global_assets = []
    global_files = [
        ("SP500_ES", os.path.join("gex", "data", "sp500_es_walls_cache.json")),
        ("NASDAQ_NQ", os.path.join("gex", "data", "nasdaq_nq_walls_cache.json")),
        ("GOLD_XAU", os.path.join("gex", "data", "gold_xau_walls_cache.json")),
        ("BTC_USD", os.path.join("gex", "data", "btc_usd_walls_cache.json")),
    ]
    for fallback_ticker, fpath in global_files:
        gdata = _read_json_safe(fpath)
        if not gdata:
            continue
        cur = _to_float_safe(gdata.get("current_price"))
        walls = gdata.get("walls") if isinstance(gdata.get("walls"), list) else []
        gflip = None
        for w in walls:
            if isinstance(w, dict) and w.get("type") == "GammaFlip":
                gflip = _to_float_safe(w.get("price"))
                break
        regime = None
        if cur is not None and gflip is not None:
            regime = "POSITIVE" if cur >= gflip else "NEGATIVE"
        global_assets.append({
            "ticker": gdata.get("ticker") or fallback_ticker,
            "current_price": cur,
            "gamma_flip": gflip,
            "regime": regime,
            "ref_date": gdata.get("ref_date") or "",
        })

    ref_date = (
        wdo_report.get("report_date")
        or win_report.get("report_date")
        or calendar.get("date")
        or wdo_cache.get("ref_date")
        or win_cache.get("ref_date")
        or datetime.now().strftime("%d/%m/%Y")
    )

    eod_audit = {}
    try:
        from core.eod_walls_audit import get_eod_walls_audit
        eod_audit = get_eod_walls_audit()
    except Exception:
        eod_audit = {}

    return {
        "ok": True,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ref_date": ref_date,
        "win": {**win_cache, "report": win_report},
        "wdo": {**wdo_cache, "report": wdo_report},
        "calendar": calendar,
        "global_assets": global_assets,
        "eod_walls_audit": eod_audit,
    }


@app.get("/api/morning-brief")
def get_morning_brief():
    try:
        return _parse_morning_brief_files()
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/eod-walls-audit")
def get_eod_walls_audit_endpoint():
    """Auditoria EOD causal das Walls (placar dos últimos 20 toques e largura adaptativa)."""
    try:
        from core.eod_walls_audit import get_eod_walls_audit
        return get_eod_walls_audit()
    except Exception as e:
        return {"ok": False, "error": str(e), "assets": {}}


@app.get("/api/live-calendar")
def get_live_calendar(account: str = ""):
    """Calendário do Live Trading: trades fechados das EAs Magic Walls no MT5 (via CSV do Live Monitor)."""
    try:
        from core.live_calendar import load_live_calendar, LIVE_ACCOUNT
        return load_live_calendar(account or LIVE_ACCOUNT)
    except Exception as e:
        return {"ok": False, "error": str(e), "trades": [], "open_positions": []}


# ─── Multi-day History Endpoint ──────────────────────────────────────────────

_hist_cache: dict = {}
_hist_cache_ts: float = 0.0
_hist_cache_days: int = 0

@app.get("/api/history")
def history_endpoint(days: int = 30):
    with _mt5_lock:
        return _history_endpoint_impl(days)

def _history_endpoint_impl(days: int = 30):
    """Multi-day z-score history (Kalman + OLS + DI).
    
    Returns session-filtered bars for the last N trading days.
    Each bar has: date, bar_time, z (Kalman), z_v1 (OLS), z_di (DI).
    """
    global _hist_cache, _hist_cache_ts, _hist_cache_days

    # Cache for 30s (heavier computation)
    if time.time() - _hist_cache_ts < 30 and _hist_cache and _hist_cache_days == days:
        return _hist_cache

    try:
        # M5 bars: ~108 bars/session day (9:20-18:20), fetch extra for window warmup
        bars_per_day = 108
        bars_needed = max(days * bars_per_day + WINDOW + 50, KALMAN_BURN_IN)
        tail_bars = max(days * 135 + 120, 800)

        # Fetch WINFUT, WDOFUT, DIFUT via Profit
        closes_a, times_a, win_meta = fetch_profit_m5_series("WINFUT", 50000)
        closes_b, times_b, _ = fetch_profit_m5_series("WDOFUT", 50000)
        closes_di, times_di, di_meta = fetch_profit_m5_series("DIFUT", 50000)
        win_bars_by_ts = win_meta.get("bars_ByTs", {}) if isinstance(win_meta, dict) else {}

        if closes_a is None or closes_b is None:
            return {"error": "Sem dados WINFUT/WDOFUT no Profit.", "history": [], "days": days}

        ac, bc, tc = align_profit_series_with_ffill(closes_a, times_a, closes_b, times_b)
        idx_anchor = int(np.searchsorted(tc, ANCHOR_2026_TS))
        if 0 < idx_anchor < len(tc) - 600:
            ac = ac[idx_anchor:]
            bc = bc[idx_anchor:]
            tc = tc[idx_anchor:]

        ac_stat = build_rollover_adjusted_closes(ac, tc, "WINFUT", anchor_to_latest=False)
        bc_stat = build_rollover_adjusted_closes(bc, tc, "WDOFUT", anchor_to_latest=False)

        min_len = len(ac)
        slice_len = min(min_len, tail_bars)

        # --- Kalman z-scores anchored to 2026-01-02 ---
        init_win_len = min(500, len(ac_stat))
        if init_win_len > 50 and np.std(bc_stat[:init_win_len]) > 1e-6:
            init_b_wdo, init_a_wdo = np.polyfit(bc_stat[:init_win_len], ac_stat[:init_win_len], 1)
            if init_b_wdo >= 0:
                init_b_wdo = BETA_INITIAL
                init_a_wdo = float(ac_stat[0] - init_b_wdo * bc_stat[0])
        else:
            init_b_wdo = BETA_INITIAL
            init_a_wdo = float(ac_stat[0] - init_b_wdo * bc_stat[0]) if len(ac_stat) > 0 else 0.0
        kf = KalmanBetaFilter(initial_beta=float(init_b_wdo), initial_alpha=float(init_a_wdo), trans_cov=WDO_KALMAN_Q, obs_cov=WDO_KALMAN_R)
        kf_spreads = []
        for y, x in zip(ac_stat, bc_stat):
            _, spread_t, _ = kf.update(float(y), float(x))
            kf_spreads.append(spread_t)
        z_kalman = KalmanBetaFilter.rolling_zscore(kf_spreads, window=WDO_KALMAN_W)[-slice_len:]

        # --- OLS z-scores ---
        beta_ols_val = beta_state["current_beta"]
        _, z_ols, _ = calc_zscore(ac_stat, bc_stat, beta=beta_ols_val, max_bars=slice_len)

        # --- DI z-scores (Kalman anchored to 2026-01-02 + Profit/DB exact) ---
        z_di_map = {}
        if closes_di is not None:
            win_for_di, di_c, di_t = align_profit_series_with_ffill(closes_a, times_a, closes_di, times_di)
            idx_di_anchor = int(np.searchsorted(di_t, ANCHOR_2026_TS))
            if 0 < idx_di_anchor < len(di_t) - 600:
                win_for_di = win_for_di[idx_di_anchor:]
                di_c = di_c[idx_di_anchor:]
                di_t = di_t[idx_di_anchor:]

            win_for_di_stat = build_rollover_adjusted_closes(win_for_di, di_t, "WINFUT", anchor_to_latest=False)
            init_di_len = min(500, len(win_for_di_stat))
            if init_di_len > 50 and np.std(di_c[:init_di_len]) > 1e-6:
                init_b_di, init_a_di = np.polyfit(di_c[:init_di_len], win_for_di_stat[:init_di_len], 1)
                if init_b_di >= 0:
                    init_b_di = DI_BETA_INITIAL
                    init_a_di = float(win_for_di_stat[0] - init_b_di * di_c[0])
            else:
                init_b_di = DI_BETA_INITIAL
                init_a_di = float(win_for_di_stat[0] - init_b_di * di_c[0]) if len(win_for_di_stat) > 0 else 260000.0

            # DI Kalman filter
            kf_di = KalmanBetaFilter(
                initial_beta=float(init_b_di),
                initial_alpha=float(init_a_di),
                trans_cov=DI_KALMAN_Q,
                obs_cov=DI_KALMAN_R,
            )
            di_spreads = []
            for y, x in zip(win_for_di_stat, di_c):
                _, spread_t, _ = kf_di.update(float(y), float(x))
                di_spreads.append(spread_t)
            z_di_arr = KalmanBetaFilter.rolling_zscore(di_spreads, window=DI_KALMAN_W)
            di_bars_by_ts = di_meta.get("bars_ByTs", {})

            start_di_idx = max(0, len(di_t) - slice_len)
            for i in range(start_di_idx, len(di_t)):
                t = di_t[i]
                exact_z = di_bars_by_ts.get(int(t), {}).get("z_di_exact")
                val = round(float(exact_z if exact_z is not None else (z_di_arr[i] if i < len(z_di_arr) else 0.0)), 3)
                local_ts = int(t) + TIME_OFFSET
                dt_key = datetime.fromtimestamp(local_ts).strftime("%Y-%m-%d %H:%M")
                z_di_map[local_ts] = val
                z_di_map[dt_key] = val

        # Slice ac and tc to slice_len (with 100-bar warmup for NWE)
        nwe_slice = min(len(ac), slice_len + 100)
        ac_nwe = ac[-nwe_slice:]
        tc_nwe = tc[-nwe_slice:]
        ac = ac[-slice_len:]
        tc = tc[-slice_len:]

        # --- NWE for history (preserva nominal pré-rolagem e ajusta pós-rolagem sem salto) ---
        nwe_line, nwe_u, nwe_l, nwe_is_up = calc_nwe_with_bands(
            ac_nwe, bandwidth=NWE_BANDWIDTH, lookback=NWE_LOOKBACK, mult_mae=NWE_MULT_MAE
        )
        nwe_line = np.array(nwe_line[-slice_len:], dtype=float)
        nwe_u = np.array(nwe_u[-slice_len:], dtype=float)
        nwe_l = np.array(nwe_l[-slice_len:], dtype=float)
        nwe_is_up = np.array(nwe_is_up[-slice_len:], dtype=bool)
        events_win = get_b3_rollover_carry_events("WINFUT")
        if events_win and len(tc_nwe) > 0:
            last_nwe_ts = int(tc_nwe[-1])
            applicable = [(rts, gp) for rts, gp in events_win if last_nwe_ts >= int(rts)]
            for idx_ev, (rts, _) in enumerate(applicable):
                next_rts = int(applicable[idx_ev + 1][0]) if idx_ev + 1 < len(applicable) else (last_nwe_ts + 1)
                seg_mask_nwe = tc_nwe < next_rts
                if not np.any(seg_mask_nwe):
                    continue
                ac_seg = build_rollover_adjusted_closes(
                    ac_nwe[seg_mask_nwe], tc_nwe[seg_mask_nwe], "WINFUT", anchor_to_latest=True, events=applicable[: idx_ev + 1]
                )
                nl_p, nu_p, nlo_p, nis_p = calc_nwe_with_bands(
                    ac_seg, bandwidth=NWE_BANDWIDTH, lookback=NWE_LOOKBACK, mult_mae=NWE_MULT_MAE
                )
                seg_tail_nwe = tc_nwe[seg_mask_nwe]
                nl_map = {int(t_v): (nl_p[j], nu_p[j], nlo_p[j], bool(nis_p[j])) for j, t_v in enumerate(seg_tail_nwe)}
                for j_t, t_v in enumerate(tc):
                    t_int = int(t_v)
                    if int(rts) <= t_int < next_rts and t_int in nl_map:
                        nwe_line[j_t], nwe_u[j_t], nwe_l[j_t], nwe_is_up[j_t] = nl_map[t_int]

        # --- Build history with session filter ---
        n = len(z_kalman)
        ols_offset = len(z_ols) - n  # align arrays
        nwe_offset = len(nwe_line) - n
        active_walls = get_gex_walls()
        now_epoch = int(time.time())

        entries = []
        last_valid_z_di = 0.0
        for i in range(n):
            raw_ts = int(tc[i + (len(tc) - n)])
            local_ts = raw_ts + TIME_OFFSET
            dt = datetime.fromtimestamp(local_ts)
            t_min = dt.hour * 60 + dt.minute

            if not (SESSION_START <= t_min <= SESSION_END):
                continue

            ols_idx = i + ols_offset
            z_ols_val = round(float(z_ols[ols_idx]), 3) if 0 <= ols_idx < len(z_ols) else 0.0
            dt_key = dt.strftime("%Y-%m-%d %H:%M")
            z_di_val = z_di_map.get(dt_key) if z_di_map else None
            if z_di_val is None and z_di_map:
                z_di_val = z_di_map.get(local_ts, None)
            if z_di_val is None:
                z_di_val = last_valid_z_di
            else:
                last_valid_z_di = float(z_di_val)

            win_idx = i + (len(tc) - n)
            win_val = float(ac[win_idx]) if 0 <= win_idx < len(ac) else 0.0
            orig_z_wdo = round(float(z_kalman[i]), 3)
            orig_z_di = round(float(z_di_val), 3)

            b_ohlc = win_bars_by_ts.get(raw_ts, {})
            entry = {
                "timestamp": raw_ts,
                "date": dt.strftime("%Y-%m-%d"),
                "bar_time": dt.strftime("%H:%M"),
                "datetime": dt.strftime("%Y-%m-%d %H:%M"),
                "z": orig_z_wdo,
                "z_v1": z_ols_val,
                "z_di": orig_z_di,
                "win_price": win_val,
                "win_open": float(b_ohlc.get("open", win_val)),
                "win_high": float(b_ohlc.get("high", win_val)),
                "win_low": float(b_ohlc.get("low", win_val)),
            }
            
            nv = nu = nl = n_up = None
            nwe_idx = i + nwe_offset
            if 0 <= nwe_idx < len(nwe_line):
                nv = float(nwe_line[nwe_idx])
                nu = float(nwe_u[nwe_idx])
                nl = float(nwe_l[nwe_idx])
                n_up = bool(nwe_is_up[nwe_idx])
                entry["nwe"] = round(nv, 2)
                entry["nweUpper"] = round(nu, 2)
                entry["nweLower"] = round(nl, 2)
                entry["isUp"] = n_up
                entry["is_up"] = n_up

            is_closed = (i < n - 1) or (now_epoch >= (local_ts + 300))
            setup_eval = _evaluate_bar_setups(
                orig_z_wdo, orig_z_di, win_val, nv, nu, nl, n_up, t_min,
                active_walls=active_walls, is_closed_bar=is_closed
            )
            entry["z_unfiltered_wdo"] = orig_z_wdo
            entry["z_unfiltered_di"] = orig_z_di
            entry.update(setup_eval)

            entries.append(entry)

        # Get unique trading days
        trading_days = sorted(set(e["date"] for e in entries))

        result = {
            "history": entries,
            "days_requested": days,
            "days_available": len(trading_days),
            "trading_days": trading_days,
            "total_bars": len(entries),
        }

        _hist_cache = result
        _hist_cache_ts = time.time()
        _hist_cache_days = days

        return result

    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"error": str(e), "history": [], "days": days}


# ─── B3 Order Flow / RTD Endpoints ───────────────────────────────────────────
from fastapi import Query

def calculate_directional_efficiency(lookback_bars: int = None, bars_list=None):
    """Calculate the Daily Directional Efficiency (Player Price Influence) for WIN.
    
    Formula: (sum(dPrice * dNet) / sum(|dPrice * dNet|)) * 100
    """
    if bars_list is None:
        today_str = datetime.now().strftime("%Y-%m-%d")
        try:
            conn = sqlite3.connect("trades.db", timeout=5.0)
            conn.row_factory = sqlite3.Row
            c = conn.cursor()
            c.execute("""
                SELECT win_price, flow_json 
                FROM bar_history 
                WHERE date_str = ? 
                ORDER BY timestamp ASC
            """, (today_str,))
            rows = c.fetchall()
            conn.close()
        except Exception as e:
            print(f"[ERROR calculate_directional_efficiency] {e}")
            return {"WIN": {}}
    else:
        rows = bars_list

    if lookback_bars is not None:
        rows = rows[-lookback_bars:]

    if len(rows) < 2:
        return {"WIN": {}}

    # Initialize calculations
    efficiency = {"WIN": {}}
    
    # We will compute changes: dPrice = Price_t - Price_{t-1} and dNet = Net_t - Net_{t-1}
    prev_prices = {"WIN": None}
    prev_nets = {
        "WIN": {b: None for b in _broker_list}
    }
    
    # Cumulative numerator and denominator per broker per symbol
    stats = {
        "WIN": {b: {"num": 0.0, "den": 0.0} for b in _broker_list}
    }

    import json
    for r in rows:
        win_price = r["win_price"]
        flow_json = r["flow_json"]
        
        if not flow_json or win_price is None:
            continue
            
        try:
            flow_data = json.loads(flow_json)
        except Exception:
            continue
            
        sym = "WIN"
        price = win_price
        
        # Check if we have previous price
        if prev_prices[sym] is not None:
            dPrice = price - prev_prices[sym]
        else:
            dPrice = 0.0
            
        # Process brokers
        sym_flow = flow_data.get(sym, {})
        for b in _broker_list:
            b_metrics = sym_flow.get(b, {})
            if isinstance(b_metrics, dict):
                net = b_metrics.get("net", None)
            elif isinstance(b_metrics, (int, float)):
                net = b_metrics
            else:
                net = None
                
            if net is None:
                continue
                
            prev_net = prev_nets[sym][b]
            if prev_net is not None:
                dNet = net - prev_net
            else:
                dNet = 0.0
                
            # If both changes are valid, accumulate
            if prev_prices[sym] is not None and prev_net is not None:
                product = dPrice * dNet
                stats[sym][b]["num"] += product
                stats[sym][b]["den"] += abs(product)
                
            # Update prev net
            prev_nets[sym][b] = net
            
        # Update prev price
        prev_prices[sym] = price

    # Compute final scores
    for b in _broker_list:
        den = stats["WIN"][b]["den"]
        num = stats["WIN"][b]["num"]
        if den > 0:
            eff = (num / den) * 100.0
            efficiency["WIN"][b] = round(eff, 1)
        else:
            efficiency["WIN"][b] = 0.0
                
    return efficiency

def calculate_flow_acceleration(efficiency=None, bars_list=None):
    """Calculate the Flow Acceleration Index (IAF) based on Kyle's Lambda (Lots per 100 points) for WIN.
    
    Returns a dictionary: {"WIN": float} containing scores from -100 to 100.
    """
    if bars_list is None:
        today_str = datetime.now().strftime("%Y-%m-%d")
        try:
            conn = sqlite3.connect("trades.db", timeout=5.0)
            conn.row_factory = sqlite3.Row
            c = conn.cursor()
            c.execute("""
                SELECT win_price, flow_json 
                FROM bar_history 
                WHERE date_str = ? 
                ORDER BY timestamp ASC
            """, (today_str,))
            rows = c.fetchall()
            conn.close()
        except Exception as e:
            print(f"[ERROR calculate_flow_acceleration] {e}")
            return {"WIN": 0.0}

        # Convert to a list of dicts to make it mutable and allow appending the current open bar
        bars_list = []
        for r in rows:
            bars_list.append({
                "win_price": r["win_price"],
                "flow_json": r["flow_json"]
            })

        # Append the current active open bar to the end of the bars list for real-time responsiveness
        if connect_mt5():
            closes_now, _ = fetch_bars(SYMBOL_A, 1)
            if closes_now is not None and len(closes_now) > 0:
                price_now = float(closes_now[-1])
                import json
                current_flow = _get_current_flow_data()
                flow_json_now = json.dumps(current_flow)
                bars_list.append({
                    "win_price": price_now,
                    "flow_json": flow_json_now
                })

    # We need at least 2 bars to calculate any price movement/flow change
    if len(bars_list) < 2:
        return {"WIN": 0.0}

    accelerator = {"WIN": 0.0}
    
    # 1. Identify dominant players per symbol (DDE >= 40%) using short-term rolling efficiency (5 bars / 25 minutes)
    short_term_eff = calculate_directional_efficiency(lookback_bars=5, bars_list=bars_list)
    dominant_players = {"WIN": []}
    sym_eff = short_term_eff.get("WIN", {})
    for b, eff in sym_eff.items():
        if eff >= 40.0:
            dominant_players["WIN"].append((b, eff / 100.0))  # (broker, weight)
                
    # 2. Iterate and compute short-term variables
    M = min(5, len(bars_list) - 1)
    
    import json
    sym = "WIN"
    doms = dominant_players[sym]
    if doms:
        # Price change over the last M bars
        price_curr = bars_list[-1]["win_price"]
        price_prev = bars_list[-1 - M]["win_price"]
        
        if price_curr is not None and price_prev is not None:
            dPrice = abs(price_curr - price_prev)
            tick_unit = 100.0
            
            # Total absolute net change of ALL active brokers over the last M bars
            total_vol = 0.0
            prev_nets_all = {}
            for idx in range(len(bars_list) - M - 1, len(bars_list)):
                r = bars_list[idx]
                flow_json = r["flow_json"]
                if not flow_json:
                    continue
                try:
                    flow_data = json.loads(flow_json).get(sym, {})
                except Exception:
                    continue
                    
                for b in _broker_list:
                    val_b = flow_data.get(b, {})
                    net = val_b.get("net", None) if isinstance(val_b, dict) else val_b
                    if net is not None:
                        if b in prev_nets_all:
                            total_vol += abs(net - prev_nets_all[b])
                        prev_nets_all[b] = net
                        
            # If total_vol is 0, LotsPer100Pts cannot be calculated
            if total_vol > 0:
                # Lots required to move the price by 1 tick_unit
                if dPrice == 0:
                    lots_per_unit = float("inf")
                else:
                    lots_per_unit = total_vol / (dPrice / tick_unit)
                    
                # 3. Calculate Instantaneous Pressure of Dominant Players (last bar)
                flow_curr = json.loads(bars_list[-1]["flow_json"]).get(sym, {}) if bars_list[-1]["flow_json"] else {}
                flow_prev = json.loads(bars_list[-2]["flow_json"]).get(sym, {}) if bars_list[-2]["flow_json"] else {}
                
                dom_pressure = 0.0
                for b, weight in doms:
                    c_val = flow_curr.get(b, {})
                    p_val = flow_prev.get(b, {})
                    net_curr = c_val.get("net", 0) if isinstance(c_val, dict) else c_val
                    net_prev = p_val.get("net", 0) if isinstance(p_val, dict) else p_val
                    dom_pressure += (net_curr - net_prev) * weight
                    
                # 4. Compute IAF
                if lots_per_unit != float("inf"):
                    scale_factor = 5.0  # multiplier to make the gauge responsive
                    iaf = (dom_pressure / lots_per_unit) * 100.0 * scale_factor
                    iaf = max(-100.0, min(100.0, iaf))
                    
                    accelerator["WIN"] = round(iaf, 1)
                    
    return accelerator

@app.post("/api/restart")
def restart_server(request: Request):
    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "localhost"):
        return {"ok": False, "error": "Acesso permitido apenas via localhost."}
    print("[INFO] Comando de reinicialização recebido pelo endpoint API. Limpando caches e recarregando motores em tempo real...")
    global _cache, _cache_ts, _v2_cache, _v2_cache_ts, _di_cache, _di_cache_ts
    _cache = {}
    _cache_ts = 0.0
    _v2_cache = {}
    _v2_cache_ts = 0.0
    _di_cache = {}
    _di_cache_ts = 0.0
    try:
        import importlib
        import core.gex_live_dealer_engine
        import core.profit_mt5_flow_engine
        with _mt5_lock:
            importlib.reload(core.gex_live_dealer_engine)
            importlib.reload(core.profit_mt5_flow_engine)
            from core.profit_mt5_flow_engine import flow_engine_singleton
            flow_engine_singleton._last_update_ts = 0.0
            if hasattr(flow_engine_singleton, "_historical_cache"):
                flow_engine_singleton._historical_cache.clear()
            flow_engine_singleton.update(force=True)
    except Exception:
        pass
    return {"ok": True, "message": "Caches e motores reiniciados com sucesso!"}


@app.get("/api/flow/iaf-history")
def get_iaf_history(date_str: str = None):
    with _mt5_lock:
        bundle = get_profit_day_flow_bundle(date_str)
    return format_iaf_for_frontend(bundle)


@app.get("/api/flow")
def get_flow(date_str: str = None):
    with _mt5_lock:
        bundle = get_profit_day_flow_bundle(date_str)
    current_flow = bundle.get("current", _broker_flow)
    # Garantir que cada corretora tenha id, net, avg, vol, buy, sell
    formatted_flow = {"WIN": {}, "WDO": {}}
    for sym in ("WIN", "WDO"):
        sym_data = current_flow.get(sym, {})
        for idx, b in enumerate(_broker_list):
            b_obj = sym_data.get(b, {})
            formatted_flow[sym][b] = {
                "id": str(idx),
                "net": int(b_obj.get("net", 0)),
                "avg": float(b_obj.get("avg", 0.0)),
                "vol": int(b_obj.get("vol", 0)),
                "buy": int(b_obj.get("buy", 0)),
                "sell": int(b_obj.get("sell", 0)),
            }

    return {
        "date": bundle.get("date"),
        "source": bundle.get("source", "PROFIT_NATIVE"),
        "brokers": _broker_list,
        "flow": formatted_flow,
        "history": bundle.get("history", []),
        "efficiency": bundle.get("efficiency", {"WIN": {}}),
        "accelerator": bundle.get("accelerator", {"WIN": 0.0}),
        "last_update": {
            "WIN": f"PROFIT ({bundle.get('date', 'LIVE')})"
        },
    }

@app.post("/api/flow/inject-history")
async def inject_flow_history(request: Request):
    """Debug: inject simulated flow history for chart testing."""
    if os.environ.get("MW_ALLOW_FLOW_INJECT") != "1":
        return JSONResponse(status_code=403, content={"ok": False, "error": "flow inject disabled"})
    global _flow_history_bars
    data = await request.json()
    if isinstance(data, list):
        _flow_history_bars = data
        if data:
            last = data[-1]
            sym = "WIN"
            if sym in last:
                for b in _broker_list:
                    if b in last[sym]:
                        val = last[sym][b]
                        if isinstance(val, dict):
                            _broker_flow[sym][b]["net"] = val.get("net", 0)
                            _broker_flow[sym][b]["buy"] = val.get("buy", 0)
                            _broker_flow[sym][b]["sell"] = val.get("sell", 0)
                        else:
                            _broker_flow[sym][b]["net"] = val
                            _broker_flow[sym][b]["buy"] = 0
                            _broker_flow[sym][b]["sell"] = 0
        return {"ok": True, "bars": len(_flow_history_bars)}
    return {"ok": False, "error": "expected list"}

@app.get("/api/flow/update")
@app.post("/api/flow/update")
def update_flow(
    symbol: str = Query(..., description="WIN"),
    broker: str = Query(..., description="Nome da corretora"),
    net: int = Query(..., description="Saldo líquido do corretor"),
    avg: float = Query(0.0, description="Preço médio (opcional)"),
    buy: int = Query(0, description="Volume de compra (opcional)"),
    sell: int = Query(0, description="Volume de venda (opcional)"),
):
    sym = symbol.upper()
    brk = broker.upper()
    
    if sym != "WIN":
        return {"error": "Símbolo inválido. Apenas WIN é suportado."}
        
    if net < -1000000:
        return {"status": "ignored", "reason": "Excel error code filtered."}
    
    if brk not in _broker_flow[sym]:
        if len(_broker_list) >= 50:
            return {"error": "Limite máximo de corretoras atingido."}
        _broker_flow[sym][brk] = {"id": str(len(_broker_flow[sym])), "net": 0, "avg": 0.0, "vol": 0, "buy": 0, "sell": 0}
        if brk not in _broker_list:
            _broker_list.append(brk)
            
    _broker_flow[sym][brk]["net"] = net
    if avg > 0:
        _broker_flow[sym][brk]["avg"] = avg
    if buy > 0:
        _broker_flow[sym][brk]["buy"] = buy
    if sell > 0:
        _broker_flow[sym][brk]["sell"] = sell
        
    _broker_flow[sym][brk]["vol"] = _broker_flow[sym][brk]["buy"] + _broker_flow[sym][brk]["sell"]
    _last_flow_update[sym] = time.time()
    
    return {"status": "success", "broker": brk, "symbol": sym, "net": net}

# ─── Etapa 1, 2 & 3: Motor de Microestrutura + Caminho A (Dealers GEX) + Caminho B (Opções) ────
def _compass_lock_for(date_str: str = None):
    today_str = datetime.now().strftime("%Y-%m-%d")
    is_hist = isinstance(date_str, str) and bool(date_str.strip()) and date_str.strip() != today_str
    return _compass_hist_lock if is_hist else _compass_live_lock


_snapshot_bytes_lock = threading.Lock()
_etapa1_bytes_cache = {}
_portfolio_bytes_cache = {}

# M1 (auditoria 22/12): gzip pré-comprimido uma vez por versão (chave = ETag = hash do conteúdo).
# Antes, o GZipMiddleware (compresslevel=9 por padrão) recomprimia o mesmo payload a cada requisição.
# O Starlette não recomprime respostas que já trazem Content-Encoding.
import gzip as _gzip_mod
_GZIP_PRECOMP_LEVEL = int(os.environ.get("MW_GZIP_PRECOMP_LEVEL", "6"))
_gzip_by_etag = {}


def _gzip_bytes_for_etag(raw_bytes: bytes, etag: str) -> bytes:
    with _snapshot_bytes_lock:
        gz = _gzip_by_etag.get(etag)
    if gz is None:
        gz = _gzip_mod.compress(raw_bytes, compresslevel=_GZIP_PRECOMP_LEVEL, mtime=0)
        with _snapshot_bytes_lock:
            if len(_gzip_by_etag) >= 24:
                _gzip_by_etag.clear()
            _gzip_by_etag[etag] = gz
    return gz


def _precompressed_json_response(raw_bytes: bytes, etag: str, request, cache_control: str) -> Response:
    headers = {"ETag": etag, "Cache-Control": cache_control, "Vary": "Accept-Encoding"}
    accept_enc = (request.headers.get("accept-encoding") or "").lower() if request is not None else ""
    if "gzip" in accept_enc and len(raw_bytes) >= 1024:
        headers["Content-Encoding"] = "gzip"
        return Response(content=_gzip_bytes_for_etag(raw_bytes, etag), media_type="application/json", headers=headers)
    return Response(content=raw_bytes, media_type="application/json", headers=headers)


def _json_default(obj):
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return v if math.isfinite(v) else None
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _clean_nonfinite(obj):
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return v if math.isfinite(v) else None
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, np.ndarray):
        return [_clean_nonfinite(x) for x in obj.tolist()]
    if isinstance(obj, dict):
        return {k: _clean_nonfinite(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean_nonfinite(x) for x in obj]
    if isinstance(obj, tuple):
        return [_clean_nonfinite(x) for x in obj]
    return obj


def _serialize_snapshot_bytes(obj) -> tuple[bytes, str]:
    if orjson is not None:
        try:
            raw = orjson.dumps(obj, option=orjson.OPT_SERIALIZE_NUMPY, default=_json_default)
        except Exception:
            raw = json.dumps(_clean_nonfinite(obj), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    else:
        try:
            raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False, default=_json_default).encode("utf-8")
        except ValueError:
            raw = json.dumps(_clean_nonfinite(obj), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    etag = f'W/"{hashlib.sha256(raw).hexdigest()[:16]}"'
    return raw, etag


def _get_compass_snapshot(date_str: str = None) -> dict:
    from core.profit_mt5_flow_engine import flow_engine_singleton
    today_str = datetime.now().strftime("%Y-%m-%d")
    is_live_req = not (isinstance(date_str, str) and bool(date_str.strip()) and date_str.strip() != today_str)
    snap = None
    if is_live_req:
        cached_snap = getattr(flow_engine_singleton, "_cached_payload", None)
        cache_age = time.time() - float(getattr(flow_engine_singleton, "_last_update_ts", 0.0) or 0.0)
        if isinstance(cached_snap, dict) and cached_snap.get("ok") and cache_age < 45.0:
            snap = cached_snap
    if snap is None:
        with _compass_lock_for(date_str):
            snap = flow_engine_singleton.update(date_str=date_str)
    return snap


def _sync_win_broker_flow_from_snap(snap: dict) -> None:
    win_b = snap.get("WIN", {}).get("brokers", {}) if isinstance(snap, dict) else {}
    if win_b and not snap.get("is_historical"):
        any_vol = False
        for brk, bdata in win_b.items():
            if bdata.get("vol", 0) > 0 or bdata.get("net", 0) != 0:
                any_vol = True
            if brk not in _broker_flow["WIN"]:
                _broker_flow["WIN"][brk] = {"id": str(len(_broker_flow["WIN"])), "net": 0, "avg": 0.0, "vol": 0, "buy": 0, "sell": 0}
                if brk not in _broker_list:
                    _broker_list.append(brk)
            _broker_flow["WIN"][brk]["net"] = bdata.get("net", 0)
            _broker_flow["WIN"][brk]["buy"] = bdata.get("aggr_buy", bdata.get("buy", 0))
            _broker_flow["WIN"][brk]["sell"] = bdata.get("aggr_sell", bdata.get("sell", 0))
            _broker_flow["WIN"][brk]["vol"] = bdata.get("vol", 0)
        if any_vol:
            _last_flow_update["WIN"] = time.time()


def _build_compass_etapa1_dict(date_str: str = None, lite: bool = False, include_portfolio: bool = False) -> dict:
    snap = _get_compass_snapshot(date_str=date_str)
    _sync_win_broker_flow_from_snap(snap)
    if not isinstance(snap, dict):
        return {"ok": False, "error": "Snapshot inválido"}

    out_snap = dict(snap)
    p4_full = out_snap.get("portfolio_4_sistematicas")
    if not include_portfolio:
        out_snap.pop("portfolio_4_sistematicas", None)
        if isinstance(p4_full, dict):
            out_snap["portfolio_4_sistematicas_meta"] = {
                "endpoint": "/api/compass/portfolio-backtest",
                "version": p4_full.get("version"),
                "days_count": len(p4_full.get("days") or []),
                "live_days_count": len(p4_full.get("live_days") or []),
            }
        # Remove cópia redundante `m5_cvd_series` apenas no payload enxuto HTTP quando `caminho_a` já entrega as barras enriquecidas
        from core.profit_mt5_flow_engine import strip_mt5_estimated_layers
        for sym_k in ("WIN", "WDO"):
            asset_obj = out_snap.get(sym_k)
            if isinstance(asset_obj, dict):
                asset_copy = dict(asset_obj)
                if (
                    isinstance(asset_copy.get("caminho_a"), dict)
                    and asset_copy["caminho_a"].get("m5_dealer_vs_flow_series")
                    and "m5_cvd_series" in asset_copy
                ):
                    asset_copy.pop("m5_cvd_series", None)
                if not asset_copy.get("brokers_available", False):
                    strip_mt5_estimated_layers(asset_copy)
                out_snap[sym_k] = asset_copy
    elif lite and isinstance(p4_full, dict):
        live_days = p4_full.get("live_days", [])
        lite_p4 = dict(p4_full)
        lite_p4["is_lite"] = True
        lite_p4["days"] = live_days
        lite_p4["all_11_comparison"] = []
        out_snap["portfolio_4_sistematicas"] = lite_p4
    return out_snap


@app.get("/api/compass/portfolio-backtest")
def get_compass_portfolio_backtest(request: Request, date_str: str = None):
    """Endpoint dedicado do backtest/portfólio de 4 sistemáticas com ETag e cache de bytes (S-1/S-2)."""
    try:
        snap = _get_compass_snapshot(date_str=date_str)
        p4_full = snap.get("portfolio_4_sistematicas") if isinstance(snap, dict) else None
        if not isinstance(p4_full, dict):
            payload = {"ok": True, "available": False, "portfolio_4_sistematicas": None}
            cache_key = ("empty", str(date_str or ""))
        else:
            payload = {
                "ok": True,
                "available": True,
                "selected_date": snap.get("selected_date"),
                "portfolio_4_sistematicas": p4_full,
            }
            cache_key = (
                id(p4_full),
                str(p4_full.get("version") or ""),
                len(p4_full.get("days") or []),
                len(p4_full.get("live_days") or []),
            )

        with _snapshot_bytes_lock:
            cached = _portfolio_bytes_cache.get(cache_key)
        if cached is None:
            raw_bytes, etag = _serialize_snapshot_bytes(payload)
            with _snapshot_bytes_lock:
                if len(_portfolio_bytes_cache) >= 8:
                    _portfolio_bytes_cache.clear()
                _portfolio_bytes_cache[cache_key] = (raw_bytes, etag)
        else:
            raw_bytes, etag = cached

        if request is not None and request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "private, max-age=15"})
        return _precompressed_json_response(raw_bytes, etag, request, "private, max-age=15")
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@app.get("/api/compass/etapa1")
@app.get("/api/compass/all")
@app.get("/api/flow/microstructure")
def get_compass_etapa1(
    date_str: str = None,
    lite: bool = False,
    include_portfolio: bool = False,
    request: Request = None,
):
    """Retorna snapshot das Etapas 1, 2 (Caminho A) e 3 (Caminho B) pré-serializado com ETag (S-1/S-2)."""
    try:
        snap = _get_compass_snapshot(date_str=date_str)
        _sync_win_broker_flow_from_snap(snap)
        if request is None:
            return _build_compass_etapa1_dict(date_str=date_str, lite=lite, include_portfolio=include_portfolio)

        cache_key = (
            id(snap),
            snap.get("timestamp") if isinstance(snap, dict) else None,
            snap.get("selected_date") if isinstance(snap, dict) else date_str,
            bool(lite),
            bool(include_portfolio),
        )
        with _snapshot_bytes_lock:
            cached = _etapa1_bytes_cache.get(cache_key)
        if cached is None:
            view_obj = _build_compass_etapa1_dict(date_str=date_str, lite=lite, include_portfolio=include_portfolio)
            raw_bytes, etag = _serialize_snapshot_bytes(view_obj)
            with _snapshot_bytes_lock:
                if len(_etapa1_bytes_cache) >= 16:
                    _etapa1_bytes_cache.clear()
                _etapa1_bytes_cache[cache_key] = (raw_bytes, etag)
        else:
            raw_bytes, etag = cached

        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": "no-cache"})
        return _precompressed_json_response(raw_bytes, etag, request, "no-cache")
    except Exception as e:
        import traceback
        traceback.print_exc()
        if request is None:
            return {"ok": False, "error": str(e)}
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@app.get("/api/compass/m1_series")
def get_compass_m1_series(date_str: str = None):
    """Retorna a série intradiária enriquecida de 1 Minuto (M1) para WIN e WDO (com NWE causal + Fluxo Smart Money)."""
    try:
        from core.gex_live_dealer_engine import gex_dealer_engine_singleton
        with _compass_lock_for(date_str):
            return gex_dealer_engine_singleton.get_m1_chart_payload(sess_date=date_str)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"ok": False, "error": str(e)}


@app.get("/api/compass/etapa2")
@app.get("/api/compass/dealer-gex")
def get_compass_etapa2(date_str: str = None):
    """Retorna a análise da Etapa 2 (Caminho A — Pressão de Hedge Dinâmico dos Dealers GEX cruzada com o Fluxo Profit/MT5)."""
    try:
        from core.profit_mt5_flow_engine import flow_engine_singleton
        with _compass_lock_for(date_str):
            snap = flow_engine_singleton.update(date_str=date_str)
        return {
            "ok": snap.get("ok", True),
            "timestamp": snap.get("timestamp"),
            "updated_at": snap.get("updated_at"),
            "WIN": snap.get("WIN", {}).get("caminho_a", {}),
            "WDO": snap.get("WDO", {}).get("caminho_a", {}),
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"ok": False, "error": str(e)}


@app.post("/api/compass/divergencias_motor")
async def post_divergencias_motor(request: Request):
    """Divergências dos motores V2.1 / V3.1 sobre as barras M5 que o painel 5176 está mostrando (só visualização;
    não altera sinais nem trades). Corpo: {asset, engine, bars: [{time, open, high, low, close, wave}], walls: [{type, price}]}."""
    try:
        body = await request.json()
        from core.div_engines_view import detect
        asset = str(body.get("asset", "WIN")).upper()
        engine = str(body.get("engine", "v2.1"))
        divs = await asyncio.to_thread(
            detect,
            asset,
            body.get("bars") or [],
            body.get("walls") or [],
            engine,
            trades=body.get("trades") or [],
        )
        return {"ok": True, "asset": asset, "engine": engine, "divergences": divs}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/compass/etapa3")
@app.get("/api/compass/options-radar")
def get_compass_etapa3():
    """Retorna a análise da Etapa 3 (Caminho B — Radar Ao Vivo da Cadeia de Opções BOVA11/IBOV, Fluxo Call vs Put e Skew IV)."""
    try:
        from core.options_live_radar_engine import options_radar_singleton
        with _mt5_lock:
            return options_radar_singleton.update()
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"ok": False, "error": str(e)}


@app.get("/api/options-strategy-radar/analyze")
def get_options_strategy_radar_analyze(
    symbol: str = "PETR4",
    expiry: str = "",
    force: int = 0,
):
    """Analisa cadeia de opções B3 (MT5 ao vivo + fallback EOD B3) e ranqueia 12 estratégias."""
    try:
        from core.b3_options_strategy_radar import b3_options_strategy_radar_singleton
        return b3_options_strategy_radar_singleton.analyze(
            symbol=symbol,
            expiry=expiry or None,
            force=bool(force),
            mt5_lock=_mt5_lock,
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"ok": False, "symbol": (symbol or "PETR4").upper().strip(), "error": str(e)}


def _extract_radar_admin_token(request: Request) -> str:
    for hdr in ("x-radar-token", "x-admin-token"):
        val = (request.headers.get(hdr) or "").strip()
        if val:
            return val
    auth = (request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def _check_radar_admin_access(request: Request):
    admin_token = os.environ.get("MW_RADAR_ADMIN_TOKEN", "").strip()
    provided = _extract_radar_admin_token(request)
    if admin_token:
        if not provided or not hmac.compare_digest(provided, admin_token):
            return JSONResponse(
                status_code=403,
                content={"ok": False, "error": "Token administrativo inválido ou ausente."},
            )
        return None

    if request.headers.get("x-forwarded-for") or request.headers.get("cf-connecting-ip"):
        return JSONResponse(
            status_code=403,
            content={"ok": False, "error": "Acesso administrativo bloqueado via proxy."},
        )
    client_host = request.client.host if request.client else ""
    if client_host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        return JSONResponse(
            status_code=403,
            content={"ok": False, "error": "Acesso administrativo permitido apenas via localhost."},
        )
    return None


@app.get("/api/options-strategy-radar/screener")
def get_options_strategy_radar_screener(force: int = 0):
    """Executa screener somente leitura dos 10 ativos mais líquidos de opções na B3."""
    try:
        from core.b3_options_strategy_radar import b3_options_strategy_radar_singleton
        return b3_options_strategy_radar_singleton.run_screener(
            force=bool(force),
            mt5_lock=_mt5_lock,
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"ok": False, "rows": [], "errors": [str(e)]}


@app.get("/api/options-strategy-radar/quotes")
def get_options_strategy_radar_quotes(tickers: str = ""):
    """Busca cotações leves + topo do book (MT5 / cache EOD) para MTM de posições abertas."""
    try:
        from core.b3_options_strategy_radar import b3_options_strategy_radar_singleton
        tks = [t.strip() for t in (tickers or "").split(",") if t.strip()]
        return b3_options_strategy_radar_singleton.fetch_ticker_quotes(tks, mt5_lock=_mt5_lock, include_book=True)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"ok": False, "quotes": {}, "error": str(e)}


@app.get("/api/options-strategy-radar/win-context")
def get_options_strategy_radar_win_context(force: int = 0):
    """Termômetro visual de opções BOVA11 (Range Implícito, VRP, Skew 60d) para leitura do WIN."""
    try:
        from core.b3_options_strategy_radar import b3_options_strategy_radar_singleton
        return b3_options_strategy_radar_singleton.get_win_options_context(
            force=bool(force),
            mt5_lock=_mt5_lock,
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"ok": False, "error": str(e)}


@app.get("/api/options-strategy-radar/equity-curves")
def get_options_strategy_radar_equity_curves():
    """Retorna curvas de capital diárias reais (2023–2026) dos 5 setups validados e portfólio Cap-6."""
    try:
        from core.b3_options_strategy_radar import b3_options_strategy_radar_singleton
        return b3_options_strategy_radar_singleton.get_validated_equity_curves()
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"ok": False, "error": str(e)}


@app.get("/api/options-strategy-radar/journal")
def get_options_strategy_radar_journal(refresh: int = 0):
    """Retorna diário persistente zero-repintura (somente leitura; sync e MTM rodam em POST/background)."""
    try:
        from core.b3_options_journal import b3_options_journal_singleton
        return b3_options_journal_singleton.get_state()
    except Exception as e:
        import traceback
        traceback.print_exc()
        return {"ok": False, "open": [], "closed": [], "summary": {}, "error": str(e)}


@app.post("/api/options-strategy-radar/journal/refresh")
def post_options_strategy_radar_journal_refresh(request: Request):
    """Atualiza MTM e dispara encerramentos por TP/SL/prazo (rota administrativa protegida)."""
    denied = _check_radar_admin_access(request)
    if denied is not None:
        return denied
    try:
        from core.b3_options_journal import b3_options_journal_singleton
        from core.b3_options_strategy_radar import b3_options_strategy_radar_singleton
        return b3_options_journal_singleton.refresh_open_positions(
            b3_options_strategy_radar_singleton,
            mt5_lock=_mt5_lock,
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@app.post("/api/options-strategy-radar/journal/sync")
def post_options_strategy_radar_journal_sync(request: Request, force: int = 0):
    """Roda screener e sincroniza novas recomendações AUTO_RADAR se habilitado (rota protegida)."""
    denied = _check_radar_admin_access(request)
    if denied is not None:
        return denied
    try:
        from core.b3_options_strategy_radar import b3_options_strategy_radar_singleton
        from core.b3_options_journal import b3_options_journal_singleton
        res = b3_options_strategy_radar_singleton.run_screener(
            force=bool(force),
            mt5_lock=_mt5_lock,
        )
        sync_info = b3_options_journal_singleton.sync_auto_recommendations(res)
        state = b3_options_journal_singleton.get_state()
        return {
            "ok": True,
            "screener_ok": bool(isinstance(res, dict) and res.get("ok")),
            "journal_synced": sync_info,
            **state,
        }
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@app.post("/api/options-strategy-radar/journal/register")
async def post_options_strategy_radar_journal_register(request: Request):
    """Registra operação REAL ou PAPER com snapshot imutável do book no servidor."""
    try:
        from core.b3_options_journal import b3_options_journal_singleton
        payload = await request.json()
        rec = b3_options_journal_singleton.register_position(payload if isinstance(payload, dict) else {})
        state = b3_options_journal_singleton.get_state()
        return {"ok": True, "entry": rec, **state}
    except ValueError as ve:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(ve)})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@app.post("/api/options-strategy-radar/journal/close")
async def post_options_strategy_radar_journal_close(request: Request):
    """Encerra posição do diário gravando saída e P&L realizado."""
    try:
        from core.b3_options_journal import b3_options_journal_singleton
        payload = await request.json()
        pos_id = str((payload or {}).get("id") or "")
        exit_unit = float((payload or {}).get("exit_unit"))
        reason = str((payload or {}).get("reason") or "Manual")
        rec = b3_options_journal_singleton.close_position(pos_id=pos_id, exit_unit=exit_unit, reason=reason)
        state = b3_options_journal_singleton.get_state()
        return {"ok": True, "entry": rec, **state}
    except KeyError as ke:
        return JSONResponse(status_code=404, content={"ok": False, "error": str(ke)})
    except (TypeError, ValueError) as ve:
        return JSONResponse(status_code=400, content={"ok": False, "error": str(ve)})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


@app.delete("/api/options-strategy-radar/journal/{pos_id}")
def delete_options_strategy_radar_journal_entry(pos_id: str):
    """Remove posição manual REAL/PAPER do diário (preserva trilha AUTO_RADAR)."""
    try:
        from core.b3_options_journal import b3_options_journal_singleton
        b3_options_journal_singleton.delete_position(pos_id)
        return {"ok": True, **b3_options_journal_singleton.get_state()}
    except PermissionError as pe:
        return JSONResponse(status_code=403, content={"ok": False, "error": str(pe)})
    except KeyError as ke:
        return JSONResponse(status_code=404, content={"ok": False, "error": str(ke)})
    except Exception as e:
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})

@app.get("/api/gex-v2-audit")
def get_gex_v2_audit(date_str: str = None, force: int = 0):
    """Auditoria paralela SOMENTE-LOCAL GEX v1 vs GEX v2 (Regra 5: MT5 continua em v1)."""
    try:
        from gex.engine.gex_v2_calculator import build_gex_v2_comparison_payload
        res = build_gex_v2_comparison_payload(date_str=date_str, force=bool(force))
        status_code = 200 if res.get("ok") else 404
        return JSONResponse(status_code=status_code, content=res)
    except Exception as e:
        import traceback
        traceback.print_exc()
        return JSONResponse(status_code=500, content={"ok": False, "error": str(e)})


_rastro_irado_cache = {"ts": 0.0, "payload": None}
_rastro_irado_lock = threading.Lock()
_rastro_irado_hist_cache: dict = {}
_RASTRO_IRADO_ROOT = r"C:\Users\ryzen\Downloads\Antigravity\rastro_irado"
_RASTRO_IRADO_DB = r"C:\Users\ryzen\Downloads\Antigravity\rastro_irado\data\irai_live.db"


def _slim_rastro_flow(data: dict) -> dict:
    """Extrai apenas clima global + direcao/timeline WIN e WDO para manter resposta leve."""
    if not isinstance(data, dict):
        return {}
    direction = data.get("direction") or {}
    g_root = direction.get("global") or {}
    t_root = direction.get("targets") or {}
    slim_targets = {}
    for sym in ("WIN$N", "WDO$N"):
        td = t_root.get(sym)
        if isinstance(td, dict):
            slim_targets[sym] = td
    return {
        "engine_version": data.get("engine_version"),
        "as_of_broker": data.get("as_of_broker"),
        "as_of_brt": data.get("as_of_brt"),
        "clock_label": data.get("clock_label"),
        "in_b3_session": bool(data.get("in_b3_session")),
        "last_b3_session": data.get("last_b3_session"),
        "risk": data.get("risk"),
        "dollar": data.get("dollar"),
        "direction": {
            "global": {
                "risk": g_root.get("risk"),
                "dollar": g_root.get("dollar"),
            },
            "targets": slim_targets,
        },
    }


def _compute_rastro_historical(session_date: str):
    """Consulta somente-leitura do DB do Rastro Irado para a sessao historica informada."""
    if not session_date or not os.path.exists(_RASTRO_IRADO_DB):
        return None
    with _rastro_irado_lock:
        cached = _rastro_irado_hist_cache.get(session_date)
    if cached is not None:
        return cached
    try:
        import sys
        import pandas as pd
        if _RASTRO_IRADO_ROOT not in sys.path:
            sys.path.insert(0, _RASTRO_IRADO_ROOT)
        from backend.irai.flow import compute_flow, b3_close_broker

        ts = b3_close_broker(session_date) - pd.Timedelta(minutes=5)
        con = sqlite3.connect(f"file:{_RASTRO_IRADO_DB}?mode=ro", uri=True)
        try:
            raw = compute_flow(
                con,
                db_path=_RASTRO_IRADO_DB,
                as_of=ts.strftime("%Y-%m-%dT%H:%M:%S"),
                live=False,
            )
        finally:
            con.close()
        slim = _slim_rastro_flow(raw)
        if not slim.get("engine_version"):
            return None
        with _rastro_irado_lock:
            if len(_rastro_irado_hist_cache) >= 40:
                oldest = next(iter(_rastro_irado_hist_cache))
                _rastro_irado_hist_cache.pop(oldest, None)
            _rastro_irado_hist_cache[session_date] = slim
        return slim
    except Exception as e:
        print(f"[AVISO] Erro ao consultar Rastro Irado historico ({session_date}): {e}")
        return None


@app.get("/api/rastro-irado/context")
def get_rastro_irado_context(date: str = None, force: int = 0):
    """Proxy local somente-leitura do Rastro Irado (Clima Global + Direcao WIN/WDO, ao vivo e historico)."""
    today_str = datetime.now().strftime("%Y-%m-%d")
    req_date = (date or "").strip()[:10]
    if req_date and req_date < today_str:
        hist_flow = _compute_rastro_historical(req_date)
        if hist_flow:
            return JSONResponse(
                status_code=200,
                content={
                    "ok": True,
                    "mode": "historical",
                    "session_date": req_date,
                    "source": "rastro_irado_db_ro",
                    "fetched_at": datetime.now().isoformat(timespec="seconds"),
                    "flow": hist_flow,
                },
            )
        return JSONResponse(
            status_code=200,
            content={
                "ok": False,
                "mode": "historical",
                "session_date": req_date,
                "source": "rastro_irado_db_ro",
                "error": f"Sem dados Rastro Irado para {req_date}",
            },
        )

    now = time.time()
    cached = _rastro_irado_cache.get("payload")
    if not force and cached is not None and (now - _rastro_irado_cache.get("ts", 0.0)) < 10.0:
        return JSONResponse(status_code=200, content=cached)
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:8888/api/flow/global",
            headers={"Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if isinstance(data, dict) and (data.get("engine_version") or data.get("direction")):
            slim = _slim_rastro_flow(data)
            targets = (slim.get("direction") or {}).get("targets") or {}
            win_tl = (targets.get("WIN$N") or {}).get("timeline") or []
            prev_timelines = None
            last_sess = str(slim.get("last_b3_session") or "")[:10]
            if last_sess and (not slim.get("in_b3_session") or len(win_tl) == 0):
                prev_flow = _compute_rastro_historical(last_sess)
                if prev_flow:
                    pt = (prev_flow.get("direction") or {}).get("targets") or {}
                    pg = (prev_flow.get("direction") or {}).get("global") or {}
                    prev_timelines = {
                        "session_date": last_sess,
                        "WIN": (pt.get("WIN$N") or {}).get("timeline") or [],
                        "WDO": (pt.get("WDO$N") or {}).get("timeline") or [],
                        "risk": (pg.get("risk") or {}).get("timeline") or [],
                    }
            payload = {
                "ok": True,
                "mode": "live",
                "session_date": today_str,
                "source": "rastro_irado_local_8888",
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
                "flow": slim,
                "prev_timelines": prev_timelines,
            }
            _rastro_irado_cache["ts"] = now
            _rastro_irado_cache["payload"] = payload
            return JSONResponse(status_code=200, content=payload)
        return JSONResponse(
            status_code=200,
            content={"ok": False, "mode": "live", "source": "rastro_irado_local_8888", "error": "Payload invalido do Rastro Irado"},
        )
    except Exception as e:
        return JSONResponse(
            status_code=200,
            content={"ok": False, "mode": "live", "source": "rastro_irado_local_8888", "error": str(e)},
        )


if __name__ == "__main__":
    import uvicorn
    print("=" * 55)
    print("  WIN×WDO+DI Regime Monitor — Servidor local")
    print("  WDO:    http://127.0.0.1:8080/api/regime")
    print("  DI:     http://127.0.0.1:8080/api/di-regime")
    print("  Fluxo:  http://127.0.0.1:8080/api/flow")
    print("  Saude:  http://127.0.0.1:8080/health")
    print("  Docs:   http://127.0.0.1:8080/docs")
    print("=" * 55)
    uvicorn.run("server:app", host="127.0.0.1", port=8080, reload=False)
