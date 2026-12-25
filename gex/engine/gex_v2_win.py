"""Motor de GEX v2 do WIN, do Miqueias (upstream/main, commit 77383d98).

Cópia fiel. Mudança de cálculo entra como motor novo (ver gex_engines.py). tests/test_gex_engines.py trava os resultados.
"""
import datetime

import numpy as np

from .black76 import (
    black76_call_price, black76_gamma, black76_put_price, implied_volatility_newton_raphson, invert_iv_brentq,
)
from .mt5_prices import count_b3_business_days, get_b3_expected_win_contract, get_option_price, init_mt5_robust
from .wall_structure import annotate_wall_structure


def _get_di_rate_from_mt5(default_r=0.1400):
    """Lê a taxa DI anual mais próxima disponível no MT5, com fallback seguro."""
    try:
        import MetaTrader5 as mt5
        term_info = mt5.terminal_info()
        opened_here = False
        if term_info is None or not getattr(term_info, "connected", False):
            if not init_mt5_robust():
                return default_r
            opened_here = True
        try:
            for sym in ("DI1F27", "DI1F28", "DI1N27"):
                mt5.symbol_select(sym, True)
                tick = mt5.symbol_info_tick(sym)
                px = float(tick.last) if tick and getattr(tick, "last", 0.0) > 0 else None
                if not px:
                    rates = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_D1, 0, 5)
                    if rates is not None and len(rates) > 0:
                        px = float(rates[-1]["close"])
                if px and 2.0 < px < 30.0:
                    return px / 100.0
        finally:
            if opened_here:
                mt5.shutdown()
    except Exception:
        pass
    return default_r


def _estimate_robust_atm_iv(df_front, current_win, current_ibov, factor, T, r, trading_date):
    """
    Estima a IV ATM no padrão GEX v2 (G-5):
    - Usa Forward do IBOV (`F_front = S_IBOV * (1 + r)^T`) vs strike real das opções IBOV
    - Inversão robusta via `invert_iv_brentq`
    - Prioriza opções OTM dentro de ±2.5% do Forward, mediana ponderada por OI.
    """
    if current_ibov <= 0 or T <= 0:
        return None, []
    f_front = float(current_ibov) * ((1.0 + float(r)) ** T)
    atm_band = max(2500.0, f_front * 0.035)
    atm_pool = df_front[
        (df_front['oi'] > 0) & ((df_front['strike'] - f_front).abs() <= atm_band)
    ].copy()

    if atm_pool.empty:
        return None, []

    atm_pool = atm_pool.sort_values(by='oi', ascending=False).head(16)

    samples = []
    for _, row in atm_pool.iterrows():
        ticker = str(row['ticker'])
        opt_type = str(row['type']).upper()
        strike = float(row['strike'])
        oi = float(row['oi'])

        c_market = get_option_price(ticker, ref_date=trading_date, allow_stale=False)
        if not c_market or c_market <= 0:
            continue

        iv_i = invert_iv_brentq(opt_type, c_market, f_front, strike, T, r)
        if iv_i is None or not (0.08 <= iv_i <= 0.60):
            continue

        is_call = (opt_type == 'CALL')
        calc_px = float(
            black76_call_price(f_front, strike, T, iv_i, r)
            if is_call
            else black76_put_price(f_front, strike, T, iv_i, r)
        )
        if abs(calc_px - c_market) > max(50.0, c_market * 0.05):
            continue

        is_otm = (opt_type == 'PUT' and strike < f_front) or (opt_type == 'CALL' and strike >= f_front)
        samples.append({
            'ticker': ticker,
            'type': opt_type,
            'strike': strike,
            'oi': oi,
            'price': float(c_market),
            'iv': float(iv_i),
            'is_otm': is_otm,
        })

    if not samples:
        return None, []

    otm_near = [s for s in samples if s['is_otm'] and abs(s['strike'] / f_front - 1.0) <= 0.025]
    pool = otm_near if len(otm_near) >= 2 else [s for s in samples if abs(s['strike'] / f_front - 1.0) <= 0.025]
    if not pool:
        pool = [s for s in samples if s['is_otm']] or samples

    pool_sorted = sorted(pool, key=lambda s: s['iv'])
    total_oi = sum(s['oi'] for s in pool_sorted)
    if total_oi <= 0:
        median_iv = float(np.median([s['iv'] for s in pool_sorted]))
    else:
        cum_oi = 0.0
        median_iv = pool_sorted[-1]['iv']
        for s in pool_sorted:
            cum_oi += s['oi']
            if cum_oi >= 0.5 * total_oi:
                median_iv = s['iv']
                break

    clamped_iv = float(np.clip(median_iv, 0.10, 0.50))
    return clamped_iv, samples


def estimate_inputs(df_front, current_win, current_ibov, expiry_date, session_date, trading_date):
    """Juros, volatilidade e dias úteis do v2: DI do MT5, IV por Brent sobre o forward e calendário da B3."""
    dynamic_iv = 0.20
    r = _get_di_rate_from_mt5(default_r=0.1400)
    expiry_days = max(1, count_b3_business_days(session_date, expiry_date))
    T = max(1/252, expiry_days / 252)
    mt5_factor = (current_win / current_ibov) if (current_win and current_ibov and current_ibov > 0) else None
    factor_iv = mt5_factor if (mt5_factor and 0.995 <= mt5_factor <= 1.045) else ((1 + r) ** T)

    est_iv, iv_samples = _estimate_robust_atm_iv(
        df_front=df_front,
        current_win=current_win,
        current_ibov=current_ibov,
        factor=factor_iv,
        T=T,
        r=r,
        trading_date=trading_date,
    )
    if est_iv is not None:
        dynamic_iv = est_iv
        sample_desc = ", ".join(f"{s['ticker']}({s['iv']*100:.1f}%)" for s in iv_samples[:6])
        print(f"      IV Multi-Strike ATM ({len(iv_samples)} amostras em {trading_date.isoformat()}): {sample_desc}")
        print(f"      IV Consolidada (Mediana Ponderada por OI): {dynamic_iv*100:.2f}%")
    else:
        # Fallback legado usando Forward IBOV + Brentq/Newton-Raphson
        all_strikes = df_front['strike'].unique()
        f_front_ibov = float(current_ibov) * ((1.0 + float(r)) ** T)
        atm_strike = min(all_strikes, key=lambda s: abs(s - f_front_ibov))
        atm_calls = df_front[(df_front['strike'] == atm_strike) & (df_front['type'] == 'CALL')]
        if not atm_calls.empty:
            atm_calls = atm_calls.sort_values(by='oi', ascending=False)
            atm_ticker = atm_calls.iloc[0]['ticker']
            print(f"      Opcao ATM fallback (front-month): {atm_ticker} (Strike {atm_strike})")

            c_market = get_option_price(atm_ticker, ref_date=trading_date, allow_stale=True)
            if c_market and c_market > 0:
                raw_iv = invert_iv_brentq('CALL', c_market, f_front_ibov, float(atm_strike), T, r)
                if raw_iv is None:
                    raw_iv = implied_volatility_newton_raphson(
                        C_market=c_market,
                        F=f_front_ibov,
                        K=float(atm_strike),
                        T=T,
                        r=r,
                        is_call=True
                    )
                dynamic_iv = float(np.clip(raw_iv, 0.10, 0.50))
                print(f"      Preco MT5: R$ {c_market:.2f} -> IV Fallback (Forward): {dynamic_iv*100:.2f}%")
            else:
                print(f"      Falha ao obter preco de {atm_ticker} no MT5. Usando IV fixo de 20%.")
        else:
            print("      Nao encontrou CALL ATM na base. Usando IV fixo de 20%.")

    return {"iv": float(dynamic_iv), "r": float(r), "expiry_days": int(expiry_days)}


def calculate_gex_profile(options_df, current_win, current_ibov, iv=0.20, expiry_days=27, r=0.1425, use_anchored_factor=True, ref_date=None):
    """
    Calcula o perfil GEX v2 oficial e gera as Magic Walls:
    - Black-76 descontado `e^(-rT)` sobre o Forward IBOV até o vencimento `F_e = S_IBOV * (1 + r)^T`
    - Curva Gamma avaliada em toda a cadeia do vencimento da frente (sweep amplo ±15%, sem truncar em 20 strikes)
    - Width (1/2/3) classificado por magnitude real de |GEX| em relação ao maior strike
    """
    if ref_date is None:
        ref_date = datetime.date.today()
    elif isinstance(ref_date, datetime.datetime):
        ref_date = ref_date.date()

    # Filtrar apenas o Vencimento Mensal Mais Proximo (Front-Month) com liquidez minima
    MIN_CONTRACTS = 5
    MIN_STRIKES = 3
    options_df = options_df.copy()
    if "monthly" in options_df.columns:
        monthly_only = options_df[options_df["monthly"].astype(bool)]
        if not monthly_only.empty:
            options_df = monthly_only.copy()
    ref_iso = ref_date.isoformat()
    future_only = options_df[options_df["expiry"].astype(str).str[:10] > ref_iso]
    if not future_only.empty:
        options_df = future_only.copy()

    all_expiries = sorted(options_df['expiry'].unique())
    
    front_month = None
    for exp in all_expiries:
        exp_df = options_df[options_df['expiry'] == exp]
        n_contracts = len(exp_df)
        n_strikes = exp_df['strike'].nunique()
        if n_contracts >= MIN_CONTRACTS and n_strikes >= MIN_STRIKES:
            front_month = exp
            break
        else:
            print(f"  [Skip] Vencimento {exp} ignorado: {n_contracts} contratos, {n_strikes} strikes (min: {MIN_CONTRACTS}/{MIN_STRIKES})")
    
    if front_month is None:
        # Fallback: usar o vencimento com mais contratos
        front_month = options_df.groupby('expiry').size().idxmax()
        print(f"  [Fallback] Nenhum vencimento atingiu o minimo. Usando {front_month} (maior OI).")
    
    options_df = options_df[options_df['expiry'] == front_month].copy()
    print(f"  Front-Month Selecionado (GEX v2): {front_month} ({len(options_df)} contratos, {options_df['strike'].nunique()} strikes)")
    
    # --- 1. Fator de conversao IBOV -> WIN (Sincronizado com o Contrato Ativo) ---
    expected_win, _, win_expiry_date = get_b3_expected_win_contract(ref_date)
    win_expiry_days = max(1, count_b3_business_days(ref_date, win_expiry_date))
    T = max(1/252, expiry_days / 252)
    T_win = max(1/252, win_expiry_days / 252)
    
    mt5_factor = (current_win / current_ibov) if (current_win and current_ibov and current_ibov > 0) else None
    theo_win_factor = (1 + r) ** T_win
    
    if use_anchored_factor and mt5_factor is not None and (0.995 <= mt5_factor <= 1.045):
        factor = mt5_factor
        mode_desc = f"SINCRONIZADO MT5 ({expected_win}, {win_expiry_days}d uteis ate {win_expiry_date})"
    else:
        factor = theo_win_factor
        mode_desc = f"TEORICO DI ({expected_win}, {win_expiry_days}d uteis ate {win_expiry_date})"
    
    print(f"  Taxa de Juros (r): {r*100:.2f}% | Modo: {mode_desc}")
    print(f"  Fator IBOV->WIN Aplicado: {factor:.6f} (MT5 Real: {mt5_factor:.6f} | Teorico {win_expiry_days}d: {theo_win_factor:.6f})")
    print(f"  T Opcoes (anos): {T:.4f} ({expiry_days}d uteis), IV: {iv:.4f}")
    
    # --- 2. Calcular GEX v2 por strike IBOV (1000 em 1000) com Forward + Black-76 descontado ---
    options_df['strike_round'] = (options_df['strike'] / 1000).round() * 1000
    f_front_ibov = float(current_ibov) * ((1.0 + float(r)) ** T)
    
    gex_per_strike = {}
    for strike_ibov, group in options_df.groupby('strike_round'):
        strike_win = strike_ibov * factor
        gex_net = 0.0
        
        for _, row in group.iterrows():
            gamma = black76_gamma(F=f_front_ibov, K=float(row['strike']), T=T, sigma=iv, r=r)
            gex_contribution = float(row['oi']) * gamma * (float(current_ibov) ** 2) * 0.01
            
            if str(row['type']).upper() == 'PUT':
                gex_contribution = -gex_contribution
                
            gex_net += gex_contribution
            
        gex_per_strike[strike_ibov] = {
            'strike_win': strike_win,
            'gex_net': gex_net,
            'abs_gex': abs(gex_net)
        }
    
    # --- 3. Selecionar os 20 strikes mais proximos do ATM para plotagem ---
    all_strikes = sorted(gex_per_strike.keys())
    
    atm_strike = min(all_strikes, key=lambda s: abs(s - current_ibov))
    atm_idx = all_strikes.index(atm_strike)
    
    num_walls = 20
    start_idx = max(0, atm_idx - num_walls // 2)
    end_idx = min(len(all_strikes), start_idx + num_walls)
    start_idx = max(0, end_idx - num_walls)
    
    selected_strikes = all_strikes[start_idx:end_idx]
    
    print(f"  ATM strike: {atm_strike} | Selected: {selected_strikes[0]}-{selected_strikes[-1]}")
    
    # --- 4. Classificar Width por magnitude real de |GEX| em toda a cadeia ---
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
    
    # --- 5. Montar Walls ---
    walls = []
    
    for strike_ibov in selected_strikes:
        info = gex_per_strike[strike_ibov]
        walls.append({
            "price": round(info['strike_win'], 3),
            "type": "Wall",
            "color": "#ffffff",  # White (legacy field preserved)
            "width": width_map.get(strike_ibov, 1),
            "style": 0,
            "strike_ibov": int(strike_ibov),
            "gex": float(info['gex_net'])
        })
    
    # --- 6. Montar MidWalls (ponto medio entre Walls consecutivas) ---
    for i in range(len(walls) - 1):
        mid_price = round((walls[i]['price'] + walls[i+1]['price']) / 2, 3)
        walls.append({
            "price": mid_price,
            "type": "MidWall",
            "color": "#808080",  # clGray
            "width": 1,
            "style": 0,
            "gex": 0
        })
    
    # --- 7. Market Gamma Curve GEX v2 (Cadeia inteira + Carry Forward + Sweep amplo ±15%) ---
    k_all = options_df['strike'].to_numpy(dtype=float)
    oi_all = options_df['oi'].to_numpy(dtype=float)
    sg_all = np.where(options_df['type'].str.upper().to_numpy() == 'PUT', -1.0, 1.0)
    carry_mult = (1.0 + float(r)) ** T

    def _eval_v2_curve(p_arr):
        s_sw = p_arr[:, None] / float(factor)
        f_sw = s_sw * carry_mult
        gam_mat = black76_gamma(f_sw, k_all[None, :], T, iv, r=r)
        return np.sum(sg_all[None, :] * oi_all[None, :] * gam_mat * (s_sw ** 2) * 0.01, axis=1)

    def _nearest_zero_cross(p_arr, g_arr, spot):
        cross_price = None
        best_dist = float('inf')
        for i in range(len(g_arr) - 1):
            if g_arr[i] * g_arr[i + 1] < 0:
                x0, x1 = p_arr[i], p_arr[i + 1]
                y0, y1 = g_arr[i], g_arr[i + 1]
                cross = x0 - y0 * (x1 - x0) / (y1 - y0)
                dist = abs(cross - spot)
                if dist < best_dist:
                    best_dist = dist
                    cross_price = float(cross)
        return cross_price

    min_wall_win = min(gex_per_strike[s]['strike_win'] for s in selected_strikes)
    max_wall_win = max(gex_per_strike[s]['strike_win'] for s in selected_strikes)
    atm_win = float(current_win)

    prices = np.linspace(atm_win * 0.85, atm_win * 1.15, 601)
    gex_values = _eval_v2_curve(prices)

    flip_price = _nearest_zero_cross(prices, gex_values, atm_win)
    if flip_price is None:
        w_low = min(float(k_all.min() * factor), atm_win * 0.75)
        w_high = max(float(k_all.max() * factor), atm_win * 1.25)
        if w_low < w_high:
            prices_ext = np.linspace(w_low, w_high, 801)
            gex_ext = _eval_v2_curve(prices_ext)
            flip_price = _nearest_zero_cross(prices_ext, gex_ext, atm_win)
            if flip_price is not None:
                prices, gex_values = prices_ext, gex_ext

    if flip_price is None:
        g_spot = float(_eval_v2_curve(np.array([atm_win], dtype=float))[0])
        flip_price = float(min_wall_win if g_spot >= 0.0 else max_wall_win)

    max_gamma_idx = int(np.argmax(gex_values))
    max_gamma_price = float(prices[max_gamma_idx])
    max_gamma_val = float(gex_values[max_gamma_idx])

    min_gamma_idx = int(np.argmin(gex_values))
    min_gamma_price = float(prices[min_gamma_idx])
    min_gamma_val = float(gex_values[min_gamma_idx])
    
    # Adicionar niveis especiais
    walls.append({
        "price": round(max_gamma_price, 3),
        "type": "MaxGamma",
        "color": "#00ff00",  # clGreen
        "width": 3,
        "style": 0,
        "gex": max_gamma_val
    })
    
    walls.append({
        "price": round(min_gamma_price, 3),
        "type": "MinGamma",
        "color": "#ff0000",  # clRed
        "width": 3,
        "style": 0,
        "gex": min_gamma_val
    })
    
    walls.append({
        "price": round(flip_price, 3),
        "type": "GammaFlip",
        "color": "#ffff00",  # clYellow
        "width": 2,
        "style": 0,
        "gex": 0,
        "factor": factor
    })

    annotate_wall_structure(walls, current_win, band_pct=0.045)

    print(f"  MaxGamma:  {max_gamma_price:.1f}")
    print(f"  MinGamma:  {min_gamma_price:.1f}")
    print(f"  GammaFlip: {flip_price:.1f}")
    
    return walls
