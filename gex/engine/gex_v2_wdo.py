"""Motor de GEX v2 do WDO, do Miqueias (upstream/main, commit 77383d98). Cópia fiel.

Não ajustar aqui: mudança de cálculo entra como motor novo (ver gex_engines.py). tests/test_gex_engines.py trava os resultados.
"""
import numpy as np

from .black76 import black76_gamma
from .mt5_prices import count_b3_business_days
from .wall_structure import annotate_wall_structure


def business_days(start, end):
    """Pregões entre as datas pelo calendário da B3."""
    return count_b3_business_days(start, end)


def calculate_wdo_levels(df_front, current_wdo, iv, r):
    """Walls, MidWalls, Flip e Max/MinGamma do WDO, com `df_front` já na escala do contrato ativo."""
    df_front = df_front.copy()
    # Mantém agrupamento de 10 em 10 pts validado no backtest OOS (evita micro-walls 25/75)
    df_front['strike_base_10'] = (df_front['strike'] / 10.0).round() * 10.0
    df_front['strike_round'] = ((df_front['strike_base_10'] * df_front['carry_ratio']) * 2).round() / 2

    gex_per_strike = {}
    multiplier = 50

    for strike_round, group in df_front.groupby('strike_round'):
        gex_net = 0.0
        base_strike_rep = int(round(float(group['strike_base_10'].iloc[0])))

        for _, row in group.iterrows():
            gamma = black76_gamma(F=current_wdo, K=float(row['strike_wdo']), T=float(row['T_opt']), sigma=iv, r=r)
            gex_contrib = float(row['oi']) * gamma * (float(current_wdo) ** 2) * 0.01 * multiplier
            if row['type'] == 'PUT':
                gex_contrib = -gex_contrib
            gex_net += gex_contrib

        gex_per_strike[strike_round] = {
            'gex_net': gex_net,
            'abs_gex': abs(gex_net),
            'base_strike': base_strike_rep
        }

    # 16 strikes mais próximos do ATM na escala do contrato WDO ativo
    all_strikes = sorted(gex_per_strike.keys())
    atm_strike = min(all_strikes, key=lambda s: abs(s - current_wdo))
    atm_idx = all_strikes.index(atm_strike)

    num_walls = 16
    start_idx = max(0, atm_idx - num_walls // 2)
    end_idx = min(len(all_strikes), start_idx + num_walls)
    start_idx = max(0, end_idx - num_walls)

    selected_strikes = all_strikes[start_idx:end_idx]

    # Classificar Width por magnitude real de |GEX| em toda a cadeia (GEX v2)
    max_abs_chain = max((info['abs_gex'] for info in gex_per_strike.values()), default=0.0)
    width_map = {}
    for strike in selected_strikes:
        ratio = (gex_per_strike[strike]['abs_gex'] / max_abs_chain) if max_abs_chain > 0.0 else 0.0
        if ratio >= 0.65:
            width_map[strike] = 3
        elif ratio >= 0.25:
            width_map[strike] = 2
        else:
            width_map[strike] = 1

    # Montar as Walls
    walls_basic = []
    for strike_round in selected_strikes:
        info = gex_per_strike[strike_round]
        walls_basic.append({
            "price": round(float(strike_round), 2),
            "type": "Wall",
            "width": width_map.get(strike_round, 1),
            "style": 0,
            "strike_spy": int(info['base_strike']),
            "gex": info['gex_net']
        })

    # Adicionar MidWalls (arredondadas para 0.25 / 0.50 WDO)
    walls_basic_sorted = sorted(walls_basic, key=lambda x: x['price'])
    walls = []
    for i in range(len(walls_basic_sorted)):
        walls.append(walls_basic_sorted[i])
        if i < len(walls_basic_sorted) - 1:
            mid_price = (walls_basic_sorted[i]['price'] + walls_basic_sorted[i+1]['price']) / 2
            walls.append({
                "price": round(mid_price, 2),
                "type": "MidWall",
                "width": 1,
                "style": 0,
                "gex": 0.0
            })

    # 7. Market Gamma Curve GEX v2 na cadeia inteira `df_front` (sweep amplo, sem truncar em 16 strikes)
    strikes_all = df_front['strike_wdo'].to_numpy(dtype=float)
    t_all = df_front['T_opt'].to_numpy(dtype=float)
    oi_all = df_front['oi'].to_numpy(dtype=float)
    signs_all = np.where(df_front['type'].to_numpy() == 'PUT', -1.0, 1.0)

    def _compute_gamma_curve(prices_arr):
        p_mat = np.asarray(prices_arr, dtype=float)[:, None]
        gam_mat = black76_gamma(p_mat, strikes_all[None, :], t_all[None, :], iv, r=r)
        return np.sum(signs_all[None, :] * oi_all[None, :] * gam_mat * (p_mat ** 2) * 0.01 * multiplier, axis=1)

    def _find_nearest_zero_cross(p_arr, g_arr):
        cross_price = None
        best_dist = float('inf')
        for i in range(len(g_arr) - 1):
            if g_arr[i] * g_arr[i + 1] < 0:
                x0, x1 = p_arr[i], p_arr[i + 1]
                y0, y1 = g_arr[i], g_arr[i + 1]
                cross = x0 - y0 * (x1 - x0) / (y1 - y0)
                dist = abs(cross - current_wdo)
                if dist < best_dist:
                    best_dist = dist
                    cross_price = float(cross)
        return cross_price

    min_wall_wdo = float(min(selected_strikes))
    max_wall_wdo = float(max(selected_strikes))
    w_low = min(float(current_wdo) * 0.88, float(strikes_all.min()))
    w_high = max(float(current_wdo) * 1.12, float(strikes_all.max()))
    if w_low >= w_high:
        w_low = float(current_wdo) * 0.88
        w_high = float(current_wdo) * 1.12

    prices = np.linspace(w_low, w_high, 601)
    gex_values = _compute_gamma_curve(prices)

    max_gamma_idx = int(np.argmax(gex_values))
    max_gamma_dol = float(prices[max_gamma_idx])
    max_gamma_val = float(gex_values[max_gamma_idx])

    min_gamma_idx = int(np.argmin(gex_values))
    min_gamma_dol = float(prices[min_gamma_idx])
    min_gamma_val = float(gex_values[min_gamma_idx])

    flip_dol = _find_nearest_zero_cross(prices, gex_values)
    if flip_dol is None:
        gex_spot = float(_compute_gamma_curve([current_wdo])[0])
        flip_dol = min_wall_wdo if gex_spot >= 0.0 else max_wall_wdo

    # Adicionar níveis especiais
    walls.append({
        "price": round(max_gamma_dol, 2),
        "type": "MaxGamma",
        "width": 3,
        "style": 0,
        "gex": max_gamma_val
    })

    walls.append({
        "price": round(min_gamma_dol, 2),
        "type": "MinGamma",
        "width": 3,
        "style": 0,
        "gex": min_gamma_val
    })

    walls.append({
        "price": round(flip_dol, 2),
        "type": "GammaFlip",
        "width": 2,
        "style": 0,
        "gex": 0.0
    })

    annotate_wall_structure(walls, current_wdo, band_pct=0.035)
    return {"walls": walls, "flip": flip_dol, "max_gamma": max_gamma_dol, "min_gamma": min_gamma_dol}
