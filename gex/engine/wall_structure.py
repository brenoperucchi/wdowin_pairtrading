"""Marcações estruturais das Walls, iguais para todos os motores de GEX."""


def annotate_wall_structure(walls, spot_price, band_pct=0.045):
    """
    Anota metadados estruturais nas Walls sem alterar `type`, `price` ou `width` oficial:
    - `gex_side`: 'CALL' (gex > 0), 'PUT' (gex < 0) ou 'NEUTRAL'
    - `is_local_call_wall`: maior barreira de Call dentro da banda operacional
    - `is_local_put_wall`: maior barreira de Put dentro da banda operacional
    - `is_strike_flip`: transição estrutural Put->Call mais próxima do preço
    - `local_wall_tier`: 'PRIMARY', 'SECONDARY' ou 'STANDARD'
    """
    if not walls:
        return walls

    wall_items = sorted(
        [w for w in walls if isinstance(w, dict) and w.get("type") == "Wall" and float(w.get("price", 0.0) or 0.0) > 0],
        key=lambda w: float(w.get("price", 0.0)),
    )
    if not wall_items:
        return walls

    def _get_gex(w):
        if w.get("gex_raw") is not None:
            return float(w.get("gex_raw") or 0.0)
        return float(w.get("gex") or 0.0)

    for w in wall_items:
        g_val = _get_gex(w)
        w["gex_side"] = "CALL" if g_val > 0 else ("PUT" if g_val < 0 else "NEUTRAL")
        w["is_local_call_wall"] = False
        w["is_local_put_wall"] = False
        w["is_strike_flip"] = False
        w["local_wall_tier"] = "STANDARD"

    spot = float(spot_price or 0.0)
    if spot > 0:
        low_b = spot * (1.0 - band_pct)
        high_b = spot * (1.0 + band_pct)
        local_walls = [w for w in wall_items if low_b <= float(w["price"]) <= high_b]
    else:
        local_walls = list(wall_items)
    if not local_walls:
        local_walls = list(wall_items)

    call_candidates = [w for w in local_walls if _get_gex(w) > 0] or [w for w in wall_items if _get_gex(w) > 0]
    if call_candidates:
        dom_call = max(call_candidates, key=lambda w: _get_gex(w))
        dom_call["is_local_call_wall"] = True

    put_candidates = [w for w in local_walls if _get_gex(w) < 0] or [w for w in wall_items if _get_gex(w) < 0]
    if put_candidates:
        dom_put = min(put_candidates, key=lambda w: _get_gex(w))
        dom_put["is_local_put_wall"] = True

    max_abs_gex = max((abs(_get_gex(w)) for w in wall_items), default=0.0)
    max_local_abs_gex = max((abs(_get_gex(w)) for w in local_walls), default=max_abs_gex)

    best_flip_wall = None
    best_flip_dist = float("inf")
    for i in range(len(wall_items) - 1):
        w_prev, w_curr = wall_items[i], wall_items[i + 1]
        g_prev, g_curr = _get_gex(w_prev), _get_gex(w_curr)
        if g_prev * g_curr < 0 and max_abs_gex > 0 and max(abs(g_prev), abs(g_curr)) >= 0.05 * max_abs_gex:
            mid_p = (float(w_prev["price"]) + float(w_curr["price"])) / 2.0
            dist = abs(mid_p - spot) if spot > 0 else i
            if dist < best_flip_dist:
                best_flip_dist = dist
                best_flip_wall = w_curr if g_curr > 0 else w_prev
    if best_flip_wall is not None:
        best_flip_wall["is_strike_flip"] = True

    for w in wall_items:
        w_width = int(w.get("width", 1) or 1)
        abs_g = abs(_get_gex(w))
        if w_width >= 3 or w["is_local_call_wall"] or w["is_local_put_wall"]:
            w["local_wall_tier"] = "PRIMARY"
        elif w_width == 2 or w["is_strike_flip"] or (max_local_abs_gex > 0 and abs_g >= 0.35 * max_local_abs_gex):
            w["local_wall_tier"] = "SECONDARY"
        else:
            w["local_wall_tier"] = "STANDARD"

    return walls
