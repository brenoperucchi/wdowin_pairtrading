"""Porta de entrada do cálculo das Walls do WIN: usa o motor principal do ambiente (ver gex_engines.py)."""
from .gex_engines import ENGINES, primary_engine_id
from .gex_v1_win import EXTREME_BAND
from .wall_structure import annotate_wall_structure

__all__ = ["EXTREME_BAND", "annotate_wall_structure", "calculate_gex_profile"]


def calculate_gex_profile(*args, engine=None, **kwargs):
    return ENGINES[engine or primary_engine_id()].win.calculate_gex_profile(*args, **kwargs)
