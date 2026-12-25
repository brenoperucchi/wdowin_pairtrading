import math
import numpy as np
from scipy.optimize import brentq
from scipy.stats import norm

def black76_gamma(F, K, T, sigma, r=0.0):
    """
    Calculates the discounted Gamma of an option on a futures/forward contract using Black-76.
    Supports both scalar floats and NumPy arrays.

    Formula: e^(-r*T) * n(d1) / (F * sigma * sqrt(T))

    :param F: Current futures/forward price
    :param K: Strike price
    :param T: Time to expiration in years (e.g., business_days / 252)
    :param sigma: Implied volatility (e.g., 0.20 for 20%)
    :param r: Risk-free interest rate (default 0.0 for backwards compatibility)
    :return: Gamma value (float for scalar inputs, ndarray for array inputs)
    """
    is_scalar = np.isscalar(F) and np.isscalar(K) and np.isscalar(T) and np.isscalar(sigma)
    F_arr = np.asarray(F, dtype=np.float64)
    K_arr = np.asarray(K, dtype=np.float64)
    T_arr = np.asarray(T, dtype=np.float64)
    sig_arr = np.asarray(sigma, dtype=np.float64)

    valid = (T_arr > 0.0) & (sig_arr > 0.0) & (F_arr > 0.0) & (K_arr > 0.0)
    if is_scalar and not bool(valid):
        return 0.0

    safe_F = np.where(valid, F_arr, 1.0)
    safe_K = np.where(valid, K_arr, 1.0)
    safe_T = np.where(valid, T_arr, 1.0)
    safe_sig = np.where(valid, sig_arr, 0.2)
    sqrt_T = np.sqrt(safe_T)

    d1 = (np.log(safe_F / safe_K) + (0.5 * safe_sig ** 2) * safe_T) / (safe_sig * sqrt_T)
    n_prime_d1 = np.exp(-0.5 * (d1 ** 2)) / math.sqrt(2.0 * math.pi)
    discount = np.exp(-float(r) * safe_T) if r else 1.0
    gamma = discount * n_prime_d1 / (safe_F * safe_sig * sqrt_T)
    gamma = np.where(valid, gamma, 0.0)
    if is_scalar:
        return float(gamma)
    return gamma

def invert_iv_brentq(opt_type, price, F, K, T, r):
    """
    Inverts Black-76 implied volatility robustly via Brent's method (`brentq`).
    Returns None if price violates discounted intrinsic value or fails to bracket.
    """
    price = float(price or 0.0)
    F = float(F or 0.0)
    K = float(K or 0.0)
    T = float(T or 0.0)
    r = float(r or 0.0)
    if price <= 0.0 or F <= 0.0 or K <= 0.0 or T <= 0.0:
        return None
    is_call = str(opt_type).upper() == "CALL"
    df = math.exp(-r * T)
    intrinsic = df * max(0.0, (F - K) if is_call else (K - F))
    if price <= intrinsic * 0.995:
        return None
    pricer = black76_call_price if is_call else black76_put_price
    try:
        val = brentq(lambda s: float(pricer(F, K, T, s, r)) - price, 0.01, 2.50, maxiter=80)
        return float(val) if 0.01 <= val <= 2.50 else None
    except ValueError:
        return None

def black76_call_price(F, K, T, sigma, r):
    """
    Calculates Call price using Black-76.
    """
    if T <= 0 or sigma <= 0 or F <= 0 or K <= 0:
        return max(0.0, F - K) * np.exp(-r * max(T, 0))
    d1 = (np.log(F / K) + (0.5 * sigma**2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)
    return np.exp(-r * T) * (F * norm.cdf(d1) - K * norm.cdf(d2))

def black76_put_price(F, K, T, sigma, r):
    """
    Calculates Put price using Black-76.
    """
    if T <= 0 or sigma <= 0 or F <= 0 or K <= 0:
        return max(0.0, K - F) * np.exp(-r * max(T, 0))
    d1 = (np.log(F / K) + (0.5 * sigma**2) * T) / (sigma * np.sqrt(T))
    d2 = d1 - sigma * np.sqrt(T)
    return np.exp(-r * T) * (K * norm.cdf(-d2) - F * norm.cdf(-d1))

def black76_vega(F, K, T, sigma, r):
    """
    Calculates the Vega of an option using Black-76.
    Vega is the derivative of the option price with respect to volatility.
    It is identical for Calls and Puts.
    """
    if T <= 0 or sigma <= 0 or F <= 0 or K <= 0:
        return 0.0
        
    d1 = (np.log(F / K) + (0.5 * sigma**2) * T) / (sigma * np.sqrt(T))
    n_prime_d1 = norm.pdf(d1)
    
    vega = np.exp(-r * T) * F * np.sqrt(T) * n_prime_d1
    return vega

def implied_volatility_newton_raphson(C_market, F, K, T, r, is_call=True, initial_guess=0.20, max_iter=100, tolerance=1e-4):
    """
    Calculates the Implied Volatility (IV) using the Newton-Raphson method.
    
    :param C_market: The actual market price of the option
    :param F: Current futures price
    :param K: Strike price
    :param T: Time to expiration in years
    :param r: Risk-free interest rate
    :param is_call: True for Call option, False for Put option
    :return: Estimated Implied Volatility (sigma)
    """
    # Se o preco de mercado for muito baixo (ex: zero liquidez), retorna o guess
    if C_market <= 0.01:
        return initial_guess
        
    sigma = initial_guess
    
    for i in range(max_iter):
        if is_call:
            price_calc = black76_call_price(F, K, T, sigma, r)
        else:
            price_calc = black76_put_price(F, K, T, sigma, r)
            
        diff = price_calc - C_market
        
        if abs(diff) < tolerance:
            return sigma
            
        vega = black76_vega(F, K, T, sigma, r)
        
        # Se Vega e quase zero, o Newton-Raphson pode explodir (divisao por zero)
        if vega < 1e-6:
            # Fallback for near-zero vega (deep ITM/OTM or zero time)
            break
            
        sigma = sigma - diff / vega
        
        # Volatilidade nao pode ser negativa e nem astronomica
        if sigma <= 0.001:
            sigma = 0.001
        elif sigma > 2.0:  # Max 200% IV for sanity
            sigma = 2.0
            
    # Retorna a melhor estimativa mesmo que nao convirja perfeitamente
    return sigma
