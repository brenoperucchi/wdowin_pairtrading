# -*- coding: utf-8 -*-
"""
Motor 100% causal (sem repintura · apenas barras M5 fechadas) do Painel de Confluência ao Vivo (WIN x WDO).

Metodologia validada (Fase 9B · MT5 Puro):
  - Fluxo 80/20: 80% Absorção Wyckoff + 20% Saldo de Agressão (Delta da barra), sem Porte/Corretoras.
  - 4 Critérios Obrigatórios na barra M5 fechada (09:05–16:45):
      1) Gatilho no ativo: Rejeição em Wall (LEVE/MÉDIA/FORTE) OU Divergência M5.
      2) Convergência do Par: Ativo par testou Wall oposta MÉDIA/FORTE em <= 30 min (6 barras M5).
      3) Absorção na barra: Delta da barra contra a direção do trade.
      4) Espaço até a VWAP >= 0,8 ATR14 a favor.
  - Gestão Estrutural nas Walls/MidWalls (Ret/DD 13,42x):
      * Entrada na abertura da barra seguinte (t+1).
      * Stop = 1,0 ATR14 atrás da entrada.
      * Alvo principal = Próxima Wall ou MidWall à frente com front-run de 0,15 ATR (faixa 0,8R..3,0R; teto 2,5R).
      * Referência secundária = 1,5R.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
import sys
from typing import Any, Dict, List, Optional, Set, Tuple
import numpy as np

_ESP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "research", "div_master", "especialistas")
if _ESP not in sys.path:
    sys.path.insert(0, _ESP)

import modulo as _M  # noqa: E402

BRT = timezone(timedelta(hours=-3))

OP_START_MIN = 9 * 60 + 5   # 09:05
OP_END_MIN = 16 * 60 + 45   # 16:45
OP_WINDOW_LABEL = "09:05–16:45"

COST_BRL = {"WIN": 2.0, "WDO": 5.0}
MULT_BRL = {"WIN": 0.20, "WDO": 10.0}


def _tick_size(sym: str) -> float:
    return 5.0 if sym == "WIN" else 0.5


def _dec(sym: str) -> int:
    return 0 if sym == "WIN" else 1


def _round_tick(px: float, sym: str) -> float:
    step = _tick_size(sym)
    return round(round(float(px) / step) * step, _dec(sym))


def _fmt_px(px: Optional[float], sym: str) -> str:
    if px is None or px <= 0:
        return "—"
    d = _dec(sym)
    return f"{float(px):,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _fmt_pts(pts: Optional[float], sym: str, signed: bool = True) -> str:
    if pts is None:
        return "—"
    val = float(pts)
    d = _dec(sym)
    abs_str = f"{abs(val):,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if not signed:
        return abs_str
    sign = "+" if val >= 0 else "−"
    return f"{sign}{abs_str}"


def _is_bar_closed_brt(bar_time_hhmm: str, now_brt: datetime, grace_sec: int = 2) -> bool:
    try:
        h, m = str(bar_time_hhmm)[:5].split(":")
        bar_close_sec = int(h) * 3600 + int(m) * 60 + 300 + grace_sec
        now_sec = now_brt.hour * 3600 + now_brt.minute * 60 + now_brt.second
        return now_sec >= bar_close_sec
    except Exception:
        return False


def _time_to_min(hhmm: str) -> int:
    try:
        h, m = str(hhmm)[:5].split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return -1


def _in_op_window(hhmm: str) -> Tuple[bool, str]:
    m = _time_to_min(hhmm)
    if m < 0:
        return True, "DENTRO"
    if m < OP_START_MIN:
        return False, "ANTES"
    if m > OP_END_MIN:
        return False, "ENCERRADA"
    return True, "DENTRO"


def _wall_tier(w: Optional[dict]) -> Tuple[float, str]:
    if not w:
        return 0.0, "SEM WALL"
    wt = str(w.get("type") or "")
    wd = int(w.get("width") or 1)
    if (
        wt in ("MaxGamma", "MinGamma")
        or bool(w.get("is_local_call_wall"))
        or bool(w.get("is_local_put_wall"))
        or wd >= 3
    ):
        return 3.0, "FORTE"
    if wt == "GammaFlip" or bool(w.get("is_strike_flip")) or wd == 2:
        return 2.0, "MÉDIA"
    if "mid" in wt.lower():
        return 0.5, "MID"
    return 1.0, "LEVE"


def _friendly_wall_name(w: dict) -> str:
    wt = str(w.get("type") or "Wall")
    _, lbl = _wall_tier(w)
    if "mid" in wt.lower():
        return "MidWall"
    if wt == "MaxGamma":
        return "MaxGamma (FORTE)"
    if wt == "MinGamma":
        return "MinGamma (FORTE)"
    if wt == "GammaFlip":
        return "GammaFlip (MÉDIA)"
    return f"Wall {lbl}"


def _nearest_wall_side(bar: dict, walls: List[dict], tol: float) -> Tuple[float, Optional[dict], float, Optional[dict]]:
    h = float(bar.get("high") or 0.0)
    l = float(bar.get("low") or 0.0)
    c = float(bar.get("close") or 0.0)
    res_t, res_w = 0.0, None
    sup_t, sup_w = 0.0, None
    for w in walls:
        wp = float(w.get("price") or 0.0)
        if wp <= 0.0:
            continue
        t, _ = _wall_tier(w)
        if abs(h - wp) <= tol or (l < wp and h >= wp - tol * 0.5 and c <= wp + tol * 0.5):
            if t > res_t or (t == res_t and res_w is not None and abs(h - wp) < abs(h - float(res_w.get("price") or 0.0))):
                res_t, res_w = t, w
        if abs(l - wp) <= tol or (h > wp and l <= wp + tol * 0.5 and c >= wp - tol * 0.5):
            if t > sup_t or (t == sup_t and sup_w is not None and abs(l - wp) < abs(l - float(sup_w.get("price") or 0.0))):
                sup_t, sup_w = t, w
    return res_t, res_w, sup_t, sup_w


def _wall_pierce_dir(sym: str, bar: dict, walls: List[dict], min_tier: float = 1.0) -> Tuple[int, float, float, Optional[dict]]:
    """
    Detector causal de rejeição/spring/upthrust em Wall (tier >= min_tier, ignora MID).
    Retorna (dir, wall_px, wall_tier, wall_obj).
    """
    tol = 120.0 if sym == "WIN" else 4.5
    o = float(bar.get("open") or 0.0)
    h = float(bar.get("high") or o)
    l = float(bar.get("low") or o)
    c = float(bar.get("close") or o)
    rng = max(h - l, 1e-6)
    lw = (min(o, c) - l) / rng
    uw = (h - max(o, c)) / rng

    best_bull: Tuple[float, float, Optional[dict]] = (0.0, 0.0, None)
    best_bear: Tuple[float, float, Optional[dict]] = (0.0, 0.0, None)
    for w in walls:
        wt, _ = _wall_tier(w)
        if wt < min_tier:
            continue
        wp = float(w.get("price") or 0.0)
        if wp <= 0.0:
            continue
        if (l < wp <= c) or (abs(l - wp) <= tol and c > o and lw >= 0.45):
            if wt > best_bull[0]:
                best_bull = (wt, wp, w)
        if (h > wp >= c) or (abs(h - wp) <= tol and c < o and uw >= 0.45):
            if wt > best_bear[0]:
                best_bear = (wt, wp, w)

    bull_ok = best_bull[0] > 0.0
    bear_ok = best_bear[0] > 0.0
    if bull_ok and not bear_ok:
        return 1, best_bull[1], best_bull[0], best_bull[2]
    if bear_ok and not bull_ok:
        return -1, best_bear[1], best_bear[0], best_bear[2]
    if bull_ok and bear_ok:
        if best_bull[0] > best_bear[0]:
            return 1, best_bull[1], best_bull[0], best_bull[2]
        if best_bear[0] > best_bull[0]:
            return -1, best_bear[1], best_bear[0], best_bear[2]
    return 0, 0.0, 0.0, None


def _adjacent_walls(spot: float, walls: List[dict], min_tier: float = 1.0) -> Tuple[Optional[dict], Optional[dict]]:
    above: List[Tuple[float, dict]] = []
    below: List[Tuple[float, dict]] = []
    for w in walls:
        wp = float(w.get("price") or 0.0)
        if wp <= 0.0:
            continue
        t, lbl = _wall_tier(w)
        if t < min_tier:
            continue
        info = {
            "price": round(wp, 2),
            "tier": t,
            "tier_label": lbl,
            "type": str(w.get("type") or "Wall"),
            "dist_pts": round(abs(wp - spot), 2),
        }
        if wp > spot:
            above.append((wp - spot, info))
        elif wp < spot:
            below.append((spot - wp, info))
    above.sort(key=lambda x: x[0])
    below.sort(key=lambda x: x[0])
    return (above[0][1] if above else None), (below[0][1] if below else None)


def _extract_wall_levels(walls: List[dict], sym: str) -> List[dict]:
    """Lista ordenada de níveis únicos (Wall + MidWall + Max/MinGamma + GammaFlip) deduplicados por 1 tick."""
    tick = _tick_size(sym)
    items = []
    for w in walls:
        wp = float(w.get("price") or 0.0)
        if wp <= 0.0:
            continue
        t, lbl = _wall_tier(w)
        items.append({"price": wp, "tier": t, "tier_label": lbl, "type": str(w.get("type") or "Wall"), "name": _friendly_wall_name(w)})
    items.sort(key=lambda x: (x["price"], -x["tier"]))
    out: List[dict] = []
    for it in items:
        if not out or abs(it["price"] - out[-1]["price"]) >= tick:
            out.append(it)
        elif it["tier"] > out[-1]["tier"]:
            out[-1] = it
    return out


def _compute_wave_8020(m5: List[dict], sym: str) -> List[float]:
    """Calcula a onda causal 80% Wyckoff + 20% Delta reiniciando por sessão."""
    tick = _tick_size(sym)
    forces: List[float] = []
    waves: List[float] = []
    cum_eff = 0.0
    ema_f = 0.0
    ema_s = 0.0
    for i, b in enumerate(m5):
        o = float(b.get("open") or 0.0)
        h = float(b.get("high") or o)
        l = float(b.get("low") or o)
        c = float(b.get("close") or o)
        rng = max(h - l, tick)
        bv = float(b.get("buy_vol") or 0.0)
        sv = float(b.get("sell_vol") or 0.0)
        lw = max(0.0, min(o, c) - l)
        uw = max(0.0, h - max(o, c))
        abs_buy = sv * ((c - l) / rng) * (0.80 + 1.40 * (lw / rng))
        abs_sell = bv * ((h - c) / rng) * (0.80 + 1.40 * (uw / rng))
        phi_wyk = round(abs_buy - abs_sell, 0)
        delta = bv - sv
        bar_force = round(0.80 * phi_wyk + 0.20 * delta, 0)
        forces.append(bar_force)
        f1 = forces[i - 1] if i >= 1 else bar_force
        f2 = forces[i - 2] if i >= 2 else f1
        imp3 = round(0.45 * bar_force + 0.35 * f1 + 0.20 * f2, 0)
        cum_eff += bar_force
        if i == 0:
            ema_f = ema_s = cum_eff
        else:
            ema_f = 0.50 * cum_eff + 0.50 * ema_f
            ema_s = (2.0 / 11.0) * cum_eff + (9.0 / 11.0) * ema_s
        waves.append(round(0.55 * (ema_f - ema_s) + 0.45 * imp3, 0))
    return waves


def _extract_asset_ctx(
    sym: str,
    payload: Optional[dict],
    session_date: str = "",
    is_live: bool = False,
) -> Optional[dict]:
    if not isinstance(payload, dict):
        return None
    ca = payload.get("caminho_a") or {}
    raw_series = ca.get("m5_dealer_vs_flow_series") or []
    m5 = [b for b in raw_series if isinstance(b, dict) and not b.get("is_prev_day") and b.get("time")]

    now_brt = datetime.now(BRT)
    live_mode = bool(is_live or (session_date and session_date == now_brt.strftime("%Y-%m-%d")))
    if live_mode:
        m5 = [b for b in m5 if _is_bar_closed_brt(str(b.get("time", ""))[:5], now_brt)]

    if not m5:
        return None

    waves = _compute_wave_8020(m5, sym)
    bars: List[dict] = []
    trs: List[float] = []
    vwaps: List[float] = []
    cum_pv, cum_v = 0.0, 0.0
    tol = 120.0 if sym == "WIN" else 4.5
    walls = list(payload.get("all_walls") or [])
    gamma_flip = float(payload.get("gamma_flip") or 0.0)

    for i, b in enumerate(m5):
        o = float(b.get("open") or 0.0)
        h = float(b.get("high") or o)
        l = float(b.get("low") or o)
        c = float(b.get("close") or o)
        bv = float(b.get("buy_vol") or 0.0)
        sv = float(b.get("sell_vol") or 0.0)
        v = float(b.get("total_vol") or (bv + sv) or 1.0)
        delta_bar = bv - sv

        pc = float(m5[i - 1].get("close") or o) if i > 0 else o
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        atr14 = float(np.mean(trs[max(0, i - 14): i + 1]))
        if atr14 <= 0.0:
            atr14 = 100.0 if sym == "WIN" else 4.0

        tp_px = (h + l + c) / 3.0
        cum_pv += tp_px * v
        cum_v += v
        vwap_inc = cum_pv / max(1.0, cum_v)
        vwaps.append(vwap_inc)

        raw_bar_d = {"open": o, "high": h, "low": l, "close": c}
        res_t, res_w, sup_t, sup_w = _nearest_wall_side(raw_bar_d, walls, tol)
        w_dir, w_px, w_tier, w_obj = _wall_pierce_dir(sym, raw_bar_d, walls, min_tier=1.0)

        gex_reg = str(b.get("gex_regime_bar") or "").upper()
        if gex_reg not in ("POS", "NEG"):
            gex_reg = "POS" if (gamma_flip > 0.0 and c >= gamma_flip) else ("NEG" if gamma_flip > 0.0 else "NEUTRO")
        above_flip = bool(b.get("above_flip")) if b.get("above_flip") is not None else (c > gamma_flip if gamma_flip > 0 else None)

        bars.append({
            "time": str(b.get("time", ""))[:5],
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "buy_vol": bv,
            "sell_vol": sv,
            "delta_bar": delta_bar,
            "wave": waves[i],
            "atr14": atr14,
            "vwap_inc": vwap_inc,
            "res_t": res_t,
            "res_w": res_w,
            "sup_t": sup_t,
            "sup_w": sup_w,
            "pierce_dir": w_dir,
            "pierce_px": w_px,
            "pierce_tier": w_tier,
            "pierce_name": _friendly_wall_name(w_obj) if w_obj else "",
            "gex_reg": gex_reg,
            "above_flip": above_flip,
        })

    P = _M.PARAMS.get(sym)
    div_by_conf: Dict[int, Set[int]] = {}
    if P and len(bars) >= 5:
        try:
            levels = sorted(
                float(w["price"])
                for w in walls
                if w.get("type") in _M.LEVEL_TYPES and float(w.get("price") or 0.0) > 0.0
            )
            bars_m = [
                {"time": b["time"], "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"], "wave": b["wave"]}
                for b in bars
            ]
            atr_m = _M.atr_series(bars_m, P["tick"])
            cands = _M.engine_v32(bars_m, levels, P, "common", atr=atr_m, opt=_M.V32_PROD)
            for c in cands:
                ci = int(c["conf"])
                dr = int(c["dir"])
                if dr in (1, -1):
                    div_by_conf.setdefault(ci, set()).add(dr)
        except Exception:
            div_by_conf = {}

    return {
        "sym": sym,
        "contract": str(payload.get("active_contract") or sym),
        "live_mode": live_mode,
        "bars": bars,
        "t_map": {bars[i]["time"]: i for i in range(len(bars))},
        "walls": walls,
        "wall_levels": _extract_wall_levels(walls, sym),
        "div_by_conf": div_by_conf,
        "gamma_flip": gamma_flip,
    }


def _pair_opp_wall_info(
    t_str: str,
    d: int,
    pair_ctx: Optional[dict],
    lookback_bars: int = 6,
) -> Tuple[float, Optional[dict], str]:
    """Verifica se o ativo par testou Wall oposta MÉDIA/FORTE nos últimos 30 min (6 barras M5)."""
    if not pair_ctx:
        return 0.0, None, ""
    oi = pair_ctx["t_map"].get(t_str)
    if oi is None:
        return 0.0, None, ""
    pb = pair_ctx["bars"]
    best_t = 0.0
    best_w = None
    best_time = ""
    for ok in range(max(0, oi - lookback_bars), oi + 1):
        ot = float(pb[ok]["res_t"] if d == 1 else pb[ok]["sup_t"])
        ow = pb[ok]["res_w"] if d == 1 else pb[ok]["sup_w"]
        if ot > best_t or (ot == best_t and ok > (pair_ctx["t_map"].get(best_time, -1))):
            best_t = ot
            best_w = ow
            best_time = pb[ok]["time"]
    return best_t, best_w, best_time


def _compute_targets(
    sym: str,
    entry_px: float,
    d: int,
    atr14: float,
    wall_levels: List[dict],
) -> dict:
    """Calcula SL (1,0 ATR) e TP estrutural na próxima Wall/MidWall (-0,15 ATR), com Ref 1,5R."""
    tick = _tick_size(sym)
    sl_dist = max(_round_tick(1.0 * atr14, sym), tick)
    stop_px = _round_tick(entry_px - d * sl_dist, sym)
    ref_15r = _round_tick(entry_px + d * 1.5 * sl_dist, sym)

    ahead = [lv for lv in wall_levels if lv["price"] > entry_px] if d == 1 else [lv for lv in reversed(wall_levels) if lv["price"] < entry_px]
    tp_wall = None
    tp_wall_name = ""
    tp_wall_px = 0.0
    for lv in ahead:
        cand = _round_tick(lv["price"] - d * 0.15 * atr14, sym)
        dist = (cand - entry_px) * d
        if dist >= 0.8 * sl_dist and dist <= 3.0 * sl_dist:
            tp_wall = cand
            tp_wall_name = f"{lv['name']} {_fmt_px(lv['price'], sym)}"
            tp_wall_px = lv["price"]
            break

    if tp_wall is None:
        tp_wall = _round_tick(entry_px + d * 2.5 * sl_dist, sym)
        tp_wall_name = "Teto 2,5R"
        tp_wall_px = tp_wall

    rr_wall = round(abs(tp_wall - entry_px) / max(sl_dist, tick), 2)
    return {
        "sl_dist": sl_dist,
        "stop_px": stop_px,
        "target1_px": tp_wall,
        "target1_label": tp_wall_name,
        "target1_wall_px": tp_wall_px,
        "target2_px": ref_15r,
        "rr_wall": rr_wall,
    }


def _evaluate_bar_criteria(
    ctx: dict,
    pair_ctx: Optional[dict],
    bi: int,
    d: int,
) -> dict:
    """Avalia os 4 critérios do setup campeão 80/20 na barra fechada bi para direção d."""
    b = ctx["bars"][bi]
    sym = ctx["sym"]
    pair_sym = "WDO" if sym == "WIN" else "WIN"

    has_pierce = b["pierce_dir"] == d
    has_div = d in ctx["div_by_conf"].get(bi, set())
    c1_ok = has_pierce or has_div
    if has_pierce and has_div:
        c1_detail = f"Rejeição em {b['pierce_name']} + Divergência M5"
    elif has_pierce:
        c1_detail = f"Rejeição em {b['pierce_name']} @ {_fmt_px(b['pierce_px'], sym)}"
    elif has_div:
        c1_detail = "Divergência M5 confirmada na barra fechada"
    else:
        c1_detail = "Aguardando toque/rejeição em Wall (>=1) ou Divergência M5"

    opp_t, opp_w, opp_tm = _pair_opp_wall_info(b["time"], d, pair_ctx, lookback_bars=6)
    c2_ok = opp_t >= 2.0
    side_pair_lbl = "Resistência" if d == 1 else "Suporte"
    if c2_ok and opp_w:
        c2_detail = f"{pair_sym} testou {side_pair_lbl} ({_wall_tier(opp_w)[1]}) às {opp_tm}"
    elif pair_ctx:
        c2_detail = f"{pair_sym} sem Wall oposta MÉDIA/FORTE nos últimos 30m"
    else:
        c2_detail = f"Aguardando dados de {pair_sym}"

    delta = b["delta_bar"]
    c3_ok = (d * delta) < 0.0
    delta_fmt = _fmt_pts(delta, sym, signed=True)
    if c3_ok:
        c3_detail = f"Absorção validada: Delta {delta_fmt} contra o movimento"
    else:
        c3_detail = f"Delta {delta_fmt} a favor (sem absorção na barra)"

    dist_vwap = (b["vwap_inc"] - b["close"]) * d
    min_vwap = 0.8 * b["atr14"]
    dist_atr = dist_vwap / max(b["atr14"], 1e-6)
    c4_ok = dist_vwap >= min_vwap
    if c4_ok:
        c4_detail = f"Espaço favorável de {dist_atr:.2f} ATR até a VWAP ({_fmt_px(b['vwap_inc'], sym)})"
    else:
        c4_detail = f"Espaço até VWAP de {dist_atr:.2f} ATR (< 0,80 ATR exigido)"

    met = int(c1_ok) + int(c2_ok) + int(c3_ok) + int(c4_ok)
    missing = []
    if not c1_ok:
        missing.append("Sem Gatilho Wall/Div")
    if not c2_ok:
        missing.append(f"Sem {pair_sym} Wall >=2 (30m)")
    if not c3_ok:
        missing.append("Sem Absorção (Delta)")
    if not c4_ok:
        missing.append("Sem Espaço VWAP (>=0,8 ATR)")

    return {
        "dir": d,
        "c1_ok": c1_ok,
        "c2_ok": c2_ok,
        "c3_ok": c3_ok,
        "c4_ok": c4_ok,
        "has_pierce": has_pierce,
        "has_div": has_div,
        "met": met,
        "c1_detail": c1_detail,
        "c2_detail": c2_detail,
        "c3_detail": c3_detail,
        "c4_detail": c4_detail,
        "missing": missing,
        "factors": [
            {"key": "gatilho", "label": "Gatilho Wall/Div", "active": c1_ok, "pts": 1 if c1_ok else 0, "detail": c1_detail},
            {"key": "par_wall", "label": f"{pair_sym} Wall Oposta (30m)", "active": c2_ok, "pts": 1 if c2_ok else 0, "detail": c2_detail},
            {"key": "absorcao", "label": "Absorção (Delta)", "active": c3_ok, "pts": 1 if c3_ok else 0, "detail": c3_detail},
            {"key": "espaco_vwap", "label": "Espaço VWAP >=0,8 ATR", "active": c4_ok, "pts": 1 if c4_ok else 0, "detail": c4_detail},
        ],
    }


def _scan_asset_signals(ctx: dict, pair_ctx: Optional[dict]) -> Tuple[List[dict], List[dict]]:
    """Percorre barras M5 fechadas identificando operações 4/4 (respeitando 1 posição aberta) e alertas 3/4."""
    bars = ctx["bars"]
    sym = ctx["sym"]
    live_mode = ctx["live_mode"]
    mult = MULT_BRL[sym]
    cost = COST_BRL[sym]

    trades: List[dict] = []
    near_misses: List[dict] = []
    busy_until = -1

    for bi in range(len(bars)):
        b = bars[bi]
        in_win, _ = _in_op_window(b["time"])
        if not in_win:
            continue

        ev_long = _evaluate_bar_criteria(ctx, pair_ctx, bi, 1)
        ev_short = _evaluate_bar_criteria(ctx, pair_ctx, bi, -1)

        both_4 = (ev_long["met"] == 4) and (ev_short["met"] == 4)
        if both_4:
            continue

        chosen_4 = ev_long if ev_long["met"] == 4 else (ev_short if ev_short["met"] == 4 else None)
        if chosen_4 is not None and bi > busy_until:
            d = chosen_4["dir"]
            if bi + 1 < len(bars):
                entry_px = bars[bi + 1]["open"]
                entry_time = bars[bi + 1]["time"]
                awaiting_open = False
            else:
                entry_px = b["close"]
                entry_time = "Próx M5"
                awaiting_open = True

            tgt = _compute_targets(sym, entry_px, d, b["atr14"], ctx["wall_levels"])
            sl_px = tgt["stop_px"]
            tp_px = tgt["target1_px"]

            status = "EM ABERTO"
            is_open = True
            exit_idx = len(bars) - 1
            exit_px = bars[-1]["close"]
            exit_time = ""

            if not awaiting_open:
                closed = False
                for k in range(bi + 1, len(bars)):
                    bk = bars[k]
                    lo, hi, op = bk["low"], bk["high"], bk["open"]
                    if (d == 1 and lo <= sl_px) or (d == -1 and hi >= sl_px):
                        fill = op if (k > bi + 1 and ((d == 1 and op < sl_px) or (d == -1 and op > sl_px))) else sl_px
                        status = "STOP"
                        exit_idx = k
                        exit_px = fill
                        exit_time = bk["time"]
                        is_open = False
                        closed = True
                        break
                    if (d == 1 and hi >= tp_px) or (d == -1 and lo <= tp_px):
                        fill = op if (k > bi + 1 and ((d == 1 and op > tp_px) or (d == -1 and op < tp_px))) else tp_px
                        status = "ALVO WALL"
                        exit_idx = k
                        exit_px = fill
                        exit_time = bk["time"]
                        is_open = False
                        closed = True
                        break
                if not closed and not live_mode:
                    status = "EOD"
                    exit_idx = len(bars) - 1
                    exit_px = bars[-1]["close"]
                    exit_time = bars[-1]["time"]
                    is_open = False

            if not is_open:
                busy_until = exit_idx
                pnl_pts = round((exit_px - entry_px) * d, _dec(sym))
                pnl_net_brl = round(pnl_pts * mult - cost, 2)
            else:
                busy_until = len(bars)
                pnl_pts = round((bars[-1]["close"] - entry_px) * d, _dec(sym))
                pnl_net_brl = round(pnl_pts * mult - cost, 2)

            trig_lbl = "Rejeição + Div" if (chosen_4["has_pierce"] and chosen_4["has_div"]) else ("Wall" if chosen_4["has_pierce"] else "Divergência")
            trades.append({
                "sym": sym,
                "bar_idx": bi,
                "time": b["time"],
                "entry_time": entry_time,
                "exit_time": exit_time,
                "dir": d,
                "side_label": "COMPRA" if d == 1 else "VENDA",
                "trigger_label": trig_lbl,
                "entry_px": entry_px,
                "awaiting_open": awaiting_open,
                "stop_px": sl_px,
                "target1_px": tp_px,
                "target1_label": tgt["target1_label"],
                "target2_px": tgt["target2_px"],
                "rr_wall": tgt["rr_wall"],
                "status": status,
                "is_open": is_open,
                "pnl_pts": pnl_pts,
                "pnl_net_brl": pnl_net_brl,
                "factors": chosen_4["factors"],
                "eval": chosen_4,
                "gex_reg": b["gex_reg"],
                "above_flip": b["above_flip"],
            })
            continue

        # Registra alertas parciais 3/4 relevantes para timeline completa
        best_ev = ev_long if ev_long["met"] >= ev_short["met"] else ev_short
        if best_ev["met"] == 3 and (best_ev["has_pierce"] or best_ev["has_div"]):
            near_misses.append({
                "sym": sym,
                "time": b["time"],
                "dir": best_ev["dir"],
                "side_label": "COMPRA" if best_ev["dir"] == 1 else "VENDA",
                "price": b["close"],
                "missing": " · ".join(best_ev["missing"]),
            })

    return trades, near_misses


def _build_asset_card(
    ctx: dict,
    pair_ctx: Optional[dict],
    trades: List[dict],
) -> dict:
    sym = ctx["sym"]
    bars = ctx["bars"]
    last_i = len(bars) - 1
    b = bars[last_i]
    spot = b["close"]
    in_win, win_state = _in_op_window(b["time"])

    sup_w, res_w = None, None
    res_w, sup_w = _adjacent_walls(spot, ctx["walls"], min_tier=1.0)

    open_tr = next((t for t in reversed(trades) if t["is_open"]), None)
    recent_tr = next((t for t in reversed(trades) if t["bar_idx"] == last_i), None)
    active_tr = open_tr or recent_tr

    ev_l = _evaluate_bar_criteria(ctx, pair_ctx, last_i, 1)
    ev_s = _evaluate_bar_criteria(ctx, pair_ctx, last_i, -1)

    if active_tr is not None:
        d = active_tr["dir"]
        ev_show = active_tr["eval"]
        bias = active_tr["side_label"]
        action = f"{bias} CONFLUÊNCIA"
        criteria_met = 4
        grade = "4/4"
        entry_px = active_tr["entry_px"]
        entry_lbl = f"{_fmt_px(entry_px, sym)} ({'Próx M5' if active_tr['awaiting_open'] else active_tr['entry_time']})"
        stop_px = active_tr["stop_px"]
        target1_px = active_tr["target1_px"]
        target1_lbl = f"{active_tr['target1_label']} ({active_tr['rr_wall']:.1f}R)"
        target2_px = active_tr["target2_px"]
        rr_wall = active_tr["rr_wall"]
        if active_tr["is_open"]:
            headline = (
                f"Operação ativa de {bias.lower()} ({active_tr['trigger_label']} às {active_tr['time']}), "
                f"alvo estrutural em {active_tr['target1_label']}."
            )
            advice = (
                f"Entrada {_fmt_px(entry_px, sym)} · Stop {_fmt_px(stop_px, sym)} (1,0 ATR) · "
                f"Alvo {_fmt_px(target1_px, sym)} ({active_tr['rr_wall']:.1f}R)."
            )
        else:
            headline = f"Última barra fechada ({b['time']}) confirmou 4/4: {bias} ({active_tr['status']})."
            advice = f"Resultado encerrado: {_fmt_pts(active_tr['pnl_pts'], sym)} pts."
    else:
        # Escolhe direção mais próxima de completar 4/4 na barra atual
        if ev_l["met"] > ev_s["met"]:
            ev_show = ev_l
        elif ev_s["met"] > ev_l["met"]:
            ev_show = ev_s
        else:
            ev_show = ev_l if (ev_l["c1_ok"] and not ev_s["c1_ok"]) else (
                ev_s if (ev_s["c1_ok"] and not ev_l["c1_ok"]) else (
                    ev_l if (ev_l["c3_ok"] or b["vwap_inc"] >= b["close"]) else ev_s
                )
            )
        d = ev_show["dir"]
        criteria_met = ev_show["met"]
        bias = "COMPRA" if (d == 1 and criteria_met >= 2) else ("VENDA" if (d == -1 and criteria_met >= 2) else "NEUTRO")
        action = "AGUARDAR" if in_win else "FORA DA JANELA"
        grade = f"{criteria_met}/4"

        tgt = _compute_targets(sym, spot, d, b["atr14"], ctx["wall_levels"])
        entry_px = spot
        entry_lbl = f"Próx M5 ~{_fmt_px(spot, sym)}" if criteria_met >= 3 else "Aguardando 4/4"
        stop_px = tgt["stop_px"]
        target1_px = tgt["target1_px"]
        target1_lbl = f"{tgt['target1_label']} ({tgt['rr_wall']:.1f}R)"
        target2_px = tgt["target2_px"]
        rr_wall = tgt["rr_wall"]

        if not in_win:
            headline = f"Fora da janela ({OP_WINDOW_LABEL}) · última barra {b['time']}."
            advice = "Aguardando horário operacional (09:05–16:45)."
        elif criteria_met == 3:
            headline = f"Em preparação para {'compra' if d == 1 else 'venda'} (3/4): falta {ev_show['missing'][0].lower()}."
            advice = f"Prévia se fechar 4/4: Stop {_fmt_px(stop_px, sym)} · Alvo {tgt['target1_label']} ({rr_wall:.1f}R)."
        else:
            headline = f"Sem confluência completa na barra {b['time']} ({criteria_met}/4 critérios ativos)."
            advice = "Exige os 4 filtros alinhados simultaneamente no fechamento M5."

    g_reg = b["gex_reg"]
    abv = b["above_flip"]
    if g_reg == "POS":
        g_lbl = "Gamma POS"
        g_detail = "Gamma Positivo" + (" (acima do Flip)" if abv else "")
    elif g_reg == "NEG":
        g_lbl = "Gamma NEG"
        g_detail = "Gamma Negativo" + (" (abaixo do Flip)" if abv is False else "")
    else:
        g_lbl = "Gamma —"
        g_detail = "Regime de Gamma neutro"

    return {
        "sym": sym,
        "contract": ctx["contract"],
        "last_price": round(spot, _dec(sym)),
        "bar_time": b["time"],
        "op_window": OP_WINDOW_LABEL,
        "in_op_window": in_win,
        "window_state": win_state,
        "action": action,
        "bias": bias,
        "grade": grade,
        "criteria_met": criteria_met,
        "score": criteria_met,
        "headline": headline,
        "position_advice": advice,
        "entry_px": round(entry_px, _dec(sym)),
        "entry_label": entry_lbl,
        "stop_px": stop_px,
        "target1_px": target1_px,
        "target1_label": target1_lbl,
        "target2_px": target2_px,
        "rr_wall": rr_wall,
        "has_active_trade": active_tr is not None and active_tr["is_open"],
        "active_trade_status": active_tr["status"] if active_tr else None,
        "gamma_regime": {"regime": g_reg, "above_flip": abv, "label": g_lbl, "detail": g_detail},
        "factors": ev_show["factors"],
        "sup_wall": sup_w,
        "res_wall": res_w,
        "delta_bar": round(b["delta_bar"], 0),
        "wave_8020": round(b["wave"], 0),
    }


def _analyze_cross_asset(win_card: Optional[dict], wdo_card: Optional[dict]) -> dict:
    if not win_card or not wdo_card:
        return {
            "code": "NEUTRO",
            "severity": "neutral",
            "short_label": "Aguardando par WIN×WDO",
            "title": "Aguardando dados dos dois ativos",
            "detail": "",
        }
    w_act = win_card["has_active_trade"]
    d_act = wdo_card["has_active_trade"]
    if w_act and d_act:
        return {
            "code": "DUAL_ATIVO",
            "severity": "info",
            "short_label": "WIN e WDO em posição",
            "title": "Confluência dupla ativa",
            "detail": f"WIN ({win_card['bias']}) e WDO ({wdo_card['bias']}) com operações abertas.",
        }
    if w_act or d_act:
        who = win_card if w_act else wdo_card
        sev = "bull" if who["bias"] == "COMPRA" else "bear"
        return {
            "code": "SINAL_ATIVO",
            "severity": sev,
            "short_label": f"{who['sym']} {who['bias']} · Alvo {who['target1_label']}",
            "title": f"Confluência 4/4 ativa em {who['sym']}",
            "detail": who["headline"],
        }
    if win_card["criteria_met"] == 3 or wdo_card["criteria_met"] == 3:
        who = win_card if win_card["criteria_met"] >= wdo_card["criteria_met"] else wdo_card
        return {
            "code": "ARMADO_3_DE_4",
            "severity": "warn",
            "short_label": f"{who['sym']} 3/4 ({who['bias']})",
            "title": f"{who['sym']} com 3/4 critérios",
            "detail": who["headline"],
        }
    return {
        "code": "MONITORANDO",
        "severity": "neutral",
        "short_label": "Monitorando barras M5 fechadas",
        "title": "Par WIN × WDO em equilíbrio",
        "detail": "Atualização automática a cada fechamento de candle de 5 minutos.",
    }


def build_confluence_narrator(
    win_payload: Optional[dict],
    wdo_payload: Optional[dict],
    session_date: str = "",
    is_live: bool = False,
) -> dict:
    """Constrói o estado 100% causal (apenas barras M5 fechadas) do painel Confluência ao Vivo (80/20 + Saída Wall/MidWall)."""
    win_ctx = _extract_asset_ctx("WIN", win_payload, session_date=session_date, is_live=is_live)
    wdo_ctx = _extract_asset_ctx("WDO", wdo_payload, session_date=session_date, is_live=is_live)
    if win_ctx is None and wdo_ctx is None:
        return {"ok": False, "session_date": session_date, "assets": {}, "timeline": []}

    win_trades, win_near = _scan_asset_signals(win_ctx, wdo_ctx) if win_ctx else ([], [])
    wdo_trades, wdo_near = _scan_asset_signals(wdo_ctx, win_ctx) if wdo_ctx else ([], [])

    assets_out: Dict[str, dict] = {}
    if win_ctx is not None:
        assets_out["WIN"] = _build_asset_card(win_ctx, wdo_ctx, win_trades)
    if wdo_ctx is not None:
        assets_out["WDO"] = _build_asset_card(wdo_ctx, win_ctx, wdo_trades)

    cross = _analyze_cross_asset(assets_out.get("WIN"), assets_out.get("WDO"))

    timeline: List[dict] = []
    for tr in (win_trades + wdo_trades):
        sym = tr["sym"]
        timeline.append({
            "time": tr["time"],
            "kind": "SIGNAL",
            "sym": sym,
            "dir": tr["dir"],
            "side_label": tr["side_label"],
            "grade": "4/4",
            "score": 4,
            "title": f"{tr['side_label']} {sym} @ {_fmt_px(tr['entry_px'], sym)} ({tr['trigger_label']})",
            "detail": (
                f"Stop {_fmt_px(tr['stop_px'], sym)} · Alvo {_fmt_px(tr['target1_px'], sym)} "
                f"({tr['target1_label']} · {tr['rr_wall']:.1f}R)"
            ),
            "status_label": (
                "EM ABERTO" if tr["is_open"]
                else f"{tr['status']} ({_fmt_pts(tr['pnl_pts'], sym)} pts)"
            ),
            "pnl_pts": tr["pnl_pts"],
            "pnl_net_brl": tr["pnl_net_brl"],
            "is_positive": None if tr["is_open"] else (tr["pnl_net_brl"] > 0),
            "actionable": True,
            "filter_reason": None,
        })

    for nm in (win_near + wdo_near):
        sym = nm["sym"]
        timeline.append({
            "time": nm["time"],
            "kind": "ALERTA",
            "sym": sym,
            "dir": nm["dir"],
            "side_label": nm["side_label"],
            "grade": "3/4",
            "score": 3,
            "title": f"Alerta 3/4 {nm['side_label']} {sym} @ {_fmt_px(nm['price'], sym)}",
            "detail": f"Faltou: {nm['missing']}",
            "status_label": "FILTRADO",
            "pnl_pts": 0.0,
            "pnl_net_brl": 0.0,
            "is_positive": None,
            "actionable": False,
            "filter_reason": nm["missing"],
        })

    timeline.sort(key=lambda e: (e["time"], 1 if e["actionable"] else 0, e["sym"]), reverse=True)

    all_trades = win_trades + wdo_trades
    closed_trades = [t for t in all_trades if not t["is_open"]]
    open_cnt = sum(1 for t in all_trades if t["is_open"])
    day_stats = {
        "count": len(all_trades),
        "closed_count": len(closed_trades),
        "open_count": open_cnt,
        "wins": sum(1 for t in closed_trades if t["pnl_net_brl"] > 0),
        "losses": sum(1 for t in closed_trades if t["pnl_net_brl"] <= 0),
        "win_pts": round(sum(t["pnl_pts"] for t in win_trades if not t["is_open"]), 0),
        "wdo_pts": round(sum(t["pnl_pts"] for t in wdo_trades if not t["is_open"]), 1),
        "pnl_brl_1c": round(sum(t["pnl_net_brl"] for t in closed_trades), 2),
    }

    updated_bar = ""
    if win_ctx and win_ctx["bars"]:
        updated_bar = win_ctx["bars"][-1]["time"]
    elif wdo_ctx and wdo_ctx["bars"]:
        updated_bar = wdo_ctx["bars"][-1]["time"]

    return {
        "ok": True,
        "session_date": session_date or (win_payload or {}).get("session_date") or (wdo_payload or {}).get("session_date") or "",
        "updated_bar": updated_bar,
        "policy": {
            "flow_model": "80% Wyckoff + 20% Delta",
            "tp_mode": "WALL_MIDWALL",
            "sl_atr": 1.0,
            "front_run_atr": 0.15,
            "closed_bars_only": True,
            "window": OP_WINDOW_LABEL,
            "min_criteria": 4,
            "refresh_hint": "Atualiza a cada 5 min (barra fechada)",
        },
        "day_stats": day_stats,
        "cross_asset": cross,
        "assets": assets_out,
        "timeline": timeline,
    }
