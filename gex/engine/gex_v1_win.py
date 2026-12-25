"""Motor de GEX v1 do WIN, congelado como estava em produção no ks4 em 24/12/2026 (commit 7e17f2e6).

Não corrigir nem ajustar aqui: o v1 é a referência de comparação. Mudança de cálculo entra como motor novo
(ver gex_engines.py). tests/test_gex_engines.py trava os resultados.
"""
import datetime

import numpy as np

from .black76 import black76_call_price, black76_gamma, black76_put_price, implied_volatility_newton_raphson
from .mt5_prices import get_b3_expected_win_contract, get_option_price
from .wall_structure import annotate_wall_structure

# MaxGamma/MinGamma so valem dentro desta banda em torno do WIN (ver calculate_gex_profile).
EXTREME_BAND = 0.15


def _estimate_robust_atm_iv(df_front, current_win, current_ibov, factor, T, r, trading_date):
    """
    Estima a IV ATM de forma robusta usando mediana ponderada por OI de múltiplos
    strikes líquidos (Calls + Puts) negociados na própria `trading_date`.
    """
    atm_band = max(2500.0, current_ibov * 0.025)
    atm_pool = df_front[
        (df_front['oi'] > 0) & ((df_front['strike'] - current_ibov).abs() <= atm_band)
    ].copy()

    if atm_pool.empty:
        return None, []

    atm_pool['dist'] = (atm_pool['strike'] - current_ibov).abs()
    atm_pool = atm_pool.sort_values(by=['dist', 'oi'], ascending=[True, False]).head(12)

    samples = []
    for _, row in atm_pool.iterrows():
        ticker = str(row['ticker'])
        opt_type = str(row['type']).upper()
        strike = float(row['strike'])
        oi = float(row['oi'])
        is_call = (opt_type == 'CALL')

        c_market = get_option_price(ticker, ref_date=trading_date, allow_stale=False)
        if not c_market or c_market <= 0:
            continue

        k_win = strike * factor
        iv_i = float(implied_volatility_newton_raphson(
            C_market=c_market,
            F=current_win,
            K=k_win,
            T=T,
            r=r,
            is_call=is_call,
        ))
        if not (0.08 <= iv_i <= 0.60):
            continue

        calc_px = float(
            black76_call_price(current_win, k_win, T, iv_i, r)
            if is_call
            else black76_put_price(current_win, k_win, T, iv_i, r)
        )
        if abs(calc_px - c_market) > max(50.0, c_market * 0.05):
            continue

        samples.append({
            'ticker': ticker,
            'type': opt_type,
            'strike': strike,
            'oi': oi,
            'price': float(c_market),
            'iv': iv_i,
        })

    if not samples:
        return None, []

    samples_sorted = sorted(samples, key=lambda s: s['iv'])
    total_oi = sum(s['oi'] for s in samples_sorted)
    if total_oi <= 0:
        median_iv = float(np.median([s['iv'] for s in samples_sorted]))
    else:
        cum_oi = 0.0
        median_iv = samples_sorted[-1]['iv']
        for s in samples_sorted:
            cum_oi += s['oi']
            if cum_oi >= 0.5 * total_oi:
                median_iv = s['iv']
                break

    clamped_iv = float(np.clip(median_iv, 0.10, 0.50))
    return clamped_iv, samples


def estimate_inputs(df_front, current_win, current_ibov, expiry_date, session_date, trading_date):
    """Juros, volatilidade e dias úteis do v1: Selic fixa, IV por Newton-Raphson e dias de semana sem feriados."""
    dynamic_iv = 0.20
    r = 0.1400  # Selic do início do ciclo (Out/26)
    expiry_days = max(1, int(np.busday_count(session_date.isoformat(), expiry_date.isoformat())))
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
        # Fallback legado: CALL ATM única (permitindo vela mais recente)
        all_strikes = df_front['strike'].unique()
        atm_strike = min(all_strikes, key=lambda s: abs(s - current_ibov))
        atm_calls = df_front[(df_front['strike'] == atm_strike) & (df_front['type'] == 'CALL')]
        if not atm_calls.empty:
            atm_calls = atm_calls.sort_values(by='oi', ascending=False)
            atm_ticker = atm_calls.iloc[0]['ticker']
            print(f"      Opcao ATM fallback (front-month): {atm_ticker} (Strike {atm_strike})")

            c_market = get_option_price(atm_ticker, ref_date=trading_date, allow_stale=True)
            if c_market and c_market > 0:
                k_win = atm_strike * factor_iv
                raw_iv = implied_volatility_newton_raphson(
                    C_market=c_market,
                    F=current_win,
                    K=k_win,
                    T=T,
                    r=r,
                    is_call=True
                )
                dynamic_iv = float(np.clip(raw_iv, 0.10, 0.50))
                print(f"      Preco MT5: R$ {c_market:.2f} -> IV Fallback: {dynamic_iv*100:.2f}%")
            else:
                print(f"      Falha ao obter preco de {atm_ticker} no MT5. Usando IV fixo de 20%.")
        else:
            print("      Nao encontrou CALL ATM na base. Usando IV fixo de 20%.")

    return {"iv": float(dynamic_iv), "r": float(r), "expiry_days": int(expiry_days)}


def calculate_gex_profile(options_df, current_win, current_ibov, iv=0.20, expiry_days=27, r=0.1425, use_anchored_factor=True, ref_date=None):
    """
    Calcula o perfil GEX completo e gera as Magic Walls Walls.
    
    Se use_anchored_factor=True: usa o fator sincronizado do contrato WIN ativo (current_win / current_ibov),
    ajustando perfeitamente o carry real até o vencimento do contrato futuro ativo (inclusive nos dias de rolagem).
    Se use_anchored_factor=False: usa o fator teórico dinâmico até o vencimento do contrato WIN.
    """
    if ref_date is None:
        ref_date = datetime.date.today()
    elif isinstance(ref_date, datetime.datetime):
        ref_date = ref_date.date()

    # Filtrar apenas o Vencimento Mais Proximo (Front-Month) com liquidez minima
    MIN_CONTRACTS = 5
    MIN_STRIKES = 3
    options_df = options_df.copy()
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
    print(f"  Front-Month Selecionado: {front_month} ({len(options_df)} contratos, {options_df['strike'].nunique()} strikes)")
    
    # --- 1. Fator de conversao IBOV -> WIN (Sincronizado com o Contrato Ativo) ---
    expected_win, _, win_expiry_date = get_b3_expected_win_contract(ref_date)
    win_expiry_days = max(1, int(np.busday_count(ref_date.isoformat(), win_expiry_date.isoformat())))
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
    
    # --- 2. Calcular GEX por strike IBOV (1000 em 1000) ---
    # Agrupar OI por strike arredondado para o 1000 mais proximo
    options_df['strike_round'] = (options_df['strike'] / 1000).round() * 1000
    
    # GEX por strike IBOV
    gex_per_strike = {}
    
    for strike_ibov, group in options_df.groupby('strike_round'):
        strike_win = strike_ibov * factor
        gex_net = 0.0
        
        for _, row in group.iterrows():
            gamma = black76_gamma(F=current_win, K=strike_win, T=T, sigma=iv)
            gex_contribution = row['oi'] * gamma * (current_win ** 2) * 0.01
            
            if row['type'].upper() == 'PUT':
                gex_contribution = -gex_contribution
                
            gex_net += gex_contribution
            
        gex_per_strike[strike_ibov] = {
            'strike_win': strike_win,
            'gex_net': gex_net,
            'abs_gex': abs(gex_net)
        }
    
    # --- 3. Selecionar os 20 strikes mais proximos do ATM ---
    all_strikes = sorted(gex_per_strike.keys())
    
    # Encontrar o strike ATM (mais proximo do IBOV spot)
    atm_strike = min(all_strikes, key=lambda s: abs(s - current_ibov))
    atm_idx = all_strikes.index(atm_strike)
    
    # Pegar 10 abaixo e 10 acima (20 total) para cobertura ampla
    num_walls = 20
    start_idx = max(0, atm_idx - num_walls // 2)
    end_idx = min(len(all_strikes), start_idx + num_walls)
    start_idx = max(0, end_idx - num_walls)
    
    selected_strikes = all_strikes[start_idx:end_idx]
    
    print(f"  ATM strike: {atm_strike} | Selected: {selected_strikes[0]}-{selected_strikes[-1]}")
    
    # --- 4. Classificar Width por GEX ---
    strike_gex_list = [(s, gex_per_strike[s]) for s in selected_strikes]
    sorted_by_gex = sorted(strike_gex_list, key=lambda x: x[1]['abs_gex'], reverse=True)
    
    width_map = {}
    for rank, (strike, _) in enumerate(sorted_by_gex):
        if rank == 0:
            width_map[strike] = 3   # Principal
        elif rank <= 2:
            width_map[strike] = 2   # Secundaria
        else:
            width_map[strike] = 1   # Terciaria
    
    # --- 5. Montar Walls ---
    walls = []
    
    for strike_ibov in selected_strikes:
        info = gex_per_strike[strike_ibov]
        walls.append({
            "price": round(info['strike_win'], 3),
            "type": "Wall",
            "color": "#ffffff",  # White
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
    
    # --- 7. Market Gamma Curve (Janela Operacional Local ±4.5%): MaxGamma, MinGamma, GammaFlip ---
    # Restringe a curva Gamma aos strikes dentro da janela operacional ativa (selected_strikes)
    # e expande a varredura sob demanda para evitar artefatos de borda quando não há mudança de sinal local.
    options_local = options_df[options_df['strike_round'].isin(selected_strikes)].copy()
    if options_local.empty:
        options_local = options_df

    def _eval_curve(df_src, p_arr):
        F_sw = p_arr[:, None]
        k_arr = (df_src['strike'].to_numpy(dtype=float) * factor)[None, :]
        oi_arr = df_src['oi'].to_numpy(dtype=float)
        type_arr = df_src['type'].str.upper().to_numpy()
        is_put = (type_arr == 'PUT')

        d1 = (np.log(F_sw / k_arr) + 0.5 * (iv ** 2) * T) / (iv * np.sqrt(T))
        gamma_mat = np.exp(-0.5 * d1 ** 2) / (np.sqrt(2 * np.pi) * F_sw * iv * np.sqrt(T))
        contrib_mat = oi_arr[None, :] * gamma_mat * (F_sw ** 2) * 0.01

        call_gex = np.sum(contrib_mat * (~is_put[None, :]), axis=1)
        put_gex = np.sum(contrib_mat * is_put[None, :], axis=1)
        return call_gex - put_gex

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
    f_low = max(current_win * 0.955, min_wall_win)
    f_high = min(current_win * 1.045, max_wall_win)
    if f_low >= f_high:
        f_low = current_win * 0.96
        f_high = current_win * 1.04

    prices = np.linspace(f_low, f_high, 200)
    gex_values = _eval_curve(options_local, prices)
    atm_win = current_win

    flip_price = _nearest_zero_cross(prices, gex_values, atm_win)
    need_wide = (
        flip_price is None
        or float(np.min(gex_values)) >= 0.0
        or float(np.max(gex_values)) <= 0.0
    )

    prices_wide = None
    gex_wide = None
    if need_wide:
        w_low = min(float(options_df['strike'].min() * factor), current_win * 0.85)
        w_high = max(float(options_df['strike'].max() * factor), current_win * 1.15)
        if w_low < w_high:
            prices_wide = np.linspace(w_low, w_high, 600)
            gex_wide = _eval_curve(options_df, prices_wide)

    if flip_price is None and gex_wide is not None:
        flip_price = _nearest_zero_cross(prices_wide, gex_wide, atm_win)

    if flip_price is None:
        g_spot = float(_eval_curve(options_df, np.array([atm_win], dtype=float))[0])
        flip_price = float(min_wall_win if g_spot >= 0.0 else max_wall_win)

    # MaxGamma/MinGamma so valem dentro de +-EXTREME_BAND do WIN. A curva larga pode ter picos de calls ou puts
    # muito fora do preco (26/11/2026: MaxGamma em +34%, puxado por IBOVL240/L220) que nao servem de nivel
    # operacional. Sem pico (interior da banda, nao a borda) o nivel fica indisponivel (nao entra na lista) em vez de inventado.
    if gex_wide is not None:
        band_mask = np.abs(prices_wide / current_win - 1.0) <= EXTREME_BAND
        prices_band, gex_band = prices_wide[band_mask], gex_wide[band_mask]
    else:
        prices_band = gex_band = np.array([], dtype=float)

    # MaxGamma: pico positivo real (local -> curva larga dentro da banda -> indisponivel)
    max_gamma_price = max_gamma_val = None
    if float(np.max(gex_values)) > 0.0:
        max_gamma_idx = int(np.argmax(gex_values))
        max_gamma_price = float(prices[max_gamma_idx])
        max_gamma_val = float(gex_values[max_gamma_idx])
    elif gex_band.size and float(np.max(gex_band)) > 0.0:
        max_band_idx = int(np.argmax(gex_band))
        # Pico na borda da banda e curva ainda subindo: nao e pico, e o corte da janela.
        if 0 < max_band_idx < gex_band.size - 1:
            max_gamma_price = float(prices_band[max_band_idx])
            max_gamma_val = float(gex_band[max_band_idx])

    # MinGamma: vale negativo real (local -> curva larga dentro da banda -> indisponivel)
    min_gamma_price = min_gamma_val = None
    if float(np.min(gex_values)) < 0.0:
        min_gamma_idx = int(np.argmin(gex_values))
        min_gamma_price = float(prices[min_gamma_idx])
        min_gamma_val = float(gex_values[min_gamma_idx])
    elif gex_band.size and float(np.min(gex_band)) < 0.0:
        min_band_idx = int(np.argmin(gex_band))
        if 0 < min_band_idx < gex_band.size - 1:
            min_gamma_price = float(prices_band[min_band_idx])
            min_gamma_val = float(gex_band[min_band_idx])

    # Adicionar niveis especiais
    if max_gamma_price is not None:
        walls.append({
            "price": round(max_gamma_price, 3),
            "type": "MaxGamma",
            "color": "#00ff00",  # clGreen
            "width": 3,
            "style": 0,
            "gex": max_gamma_val
        })

    if min_gamma_price is not None:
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

    print("  MaxGamma:  " + (f"{max_gamma_price:.1f}" if max_gamma_price is not None else f"indisponivel (sem pico positivo ate +-{EXTREME_BAND:.0%} do WIN)"))
    print("  MinGamma:  " + (f"{min_gamma_price:.1f}" if min_gamma_price is not None else f"indisponivel (sem vale negativo ate +-{EXTREME_BAND:.0%} do WIN)"))
    print(f"  GammaFlip: {flip_price:.1f}")
    
    return walls
