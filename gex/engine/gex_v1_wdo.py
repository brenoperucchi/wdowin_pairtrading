"""Motor de GEX v1 do WDO, congelado como estava em produção no ks4 em 24/12/2026 (commit 7e17f2e6).

Não ajustar aqui: mudança de cálculo entra como motor novo (ver gex_engines.py). tests/test_gex_engines.py trava os resultados.
"""
import numpy as np

from .black76 import black76_gamma
from .wall_structure import annotate_wall_structure


def business_days(start, end):
    """Dias de semana entre as datas, sem descontar feriados."""
    return int(np.busday_count(start.isoformat(), end.isoformat()))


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
            gamma = black76_gamma(F=current_wdo, K=float(row['strike_wdo']), T=float(row['T_opt']), sigma=iv)
            gex_contrib = row['oi'] * gamma * (current_wdo ** 2) * 0.01 * multiplier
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

    # Classificar Width por GEX
    strike_gex_list = [(s, gex_per_strike[s]) for s in selected_strikes]
    sorted_by_gex = sorted(strike_gex_list, key=lambda x: x[1]['abs_gex'], reverse=True)

    width_map = {}
    for rank, (strike, _) in enumerate(sorted_by_gex):
        if rank == 0:
            width_map[strike] = 3
        elif rank <= 2:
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

    # 7. Calcular Market Gamma Curve na Janela Operacional Local (selected_strikes)
    df_local = df_front[df_front['strike_round'].isin(selected_strikes)].copy()
    if df_local.empty:
        df_local = df_front

    def _compute_gamma_curve(df_src, prices_arr):
        curve_vals = np.empty(len(prices_arr), dtype=float)
        strikes_arr = df_src['strike_wdo'].to_numpy(dtype=float)
        t_arr = df_src['T_opt'].to_numpy(dtype=float)
        oi_arr = df_src['oi'].to_numpy(dtype=float)
        signs_arr = np.where(df_src['type'].to_numpy() == 'PUT', -1.0, 1.0)
        for idx_p, s_hyp in enumerate(prices_arr):
            gex_total = 0.0
            for k_val, t_val, oi_val, sgn in zip(strikes_arr, t_arr, oi_arr, signs_arr):
                gamma = black76_gamma(F=float(s_hyp), K=float(k_val), T=float(t_val), sigma=iv)
                gex_total += sgn * oi_val * gamma * (float(s_hyp) ** 2) * 0.01 * multiplier
            curve_vals[idx_p] = gex_total
        return curve_vals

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
    f_low = max(current_wdo * 0.96, min_wall_wdo)
    f_high = min(current_wdo * 1.04, max_wall_wdo)
    if f_low >= f_high:
        f_low = current_wdo * 0.97
        f_high = current_wdo * 1.03

    prices = np.linspace(f_low, f_high, 200)
    gex_values = _compute_gamma_curve(df_local, prices)

    max_gamma_idx = int(np.argmax(gex_values))
    max_gamma_dol = float(prices[max_gamma_idx])
    max_gamma_val = float(gex_values[max_gamma_idx])

    flip_dol = _find_nearest_zero_cross(prices, gex_values)
    need_wide = (
        flip_dol is None
        or float(np.min(gex_values)) >= 0.0
        or float(np.max(gex_values)) <= 0.0
    )

    prices_wide = None
    gex_wide = None
    if need_wide:
        wide_low = float(df_front['strike_wdo'].min())
        wide_high = float(df_front['strike_wdo'].max())
        if wide_low < wide_high:
            prices_wide = np.linspace(wide_low, wide_high, 600)
            gex_wide = _compute_gamma_curve(df_front, prices_wide)

    if flip_dol is None and gex_wide is not None:
        flip_dol = _find_nearest_zero_cross(prices_wide, gex_wide)

    if flip_dol is None:
        gex_spot = float(_compute_gamma_curve(df_front, [current_wdo])[0])
        flip_dol = min_wall_wdo if gex_spot >= 0.0 else max_wall_wdo

    if float(np.min(gex_values)) < 0.0:
        min_gamma_idx = int(np.argmin(gex_values))
        min_gamma_dol = float(prices[min_gamma_idx])
        min_gamma_val = float(gex_values[min_gamma_idx])
    elif gex_wide is not None and float(np.min(gex_wide)) < 0.0:
        min_wide_idx = int(np.argmin(gex_wide))
        min_gamma_dol = float(prices_wide[min_wide_idx])
        min_gamma_val = float(gex_wide[min_wide_idx])
    else:
        below_mask = prices <= max_gamma_dol
        sub_prices = prices[below_mask] if np.any(below_mask) else prices
        sub_gex = gex_values[below_mask] if np.any(below_mask) else gex_values
        sub_idx = int(np.argmin(sub_gex))
        min_gamma_dol = float(sub_prices[sub_idx])
        min_gamma_val = float(sub_gex[sub_idx])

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
