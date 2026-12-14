"""Contratos vigentes do rtdmw-loop.sh: o loop nao pode ter ativo fixo (WDOZ26 venceu e o RTD ficou sem WDO)."""
import shutil
import subprocess
from pathlib import Path

import pytest

LOOP = Path(__file__).resolve().parents[1] / "deploy" / "ks4" / "profit-rtd" / "rtdmw-loop.sh"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="precisa de bash e GNU date")


def _run(fn: str, day: str) -> str:
    out = subprocess.run(
        ["bash", "-c", f'source "{LOOP}"; {fn} {day}'], capture_output=True, text=True, check=True
    )
    return out.stdout.strip()


@pytest.mark.parametrize(
    "day,expected",
    [
        ("2026-12-14", "WDOF27"),  # caso real: WDOZ26 venceu em 01/12
        ("2026-12-12", "WDOF27"),  # sabado usa o proximo dia util
        ("2026-11-27", "WDOZ26"),
        ("2026-11-30", "WDOF27"),  # ultimo dia util de novembro: a liquidez ja rolou
        ("2026-10-29", "WDOX26"),
        ("2026-10-30", "WDOZ26"),  # exemplo do docstring de get_b3_expected_wdo_contract
        ("2026-12-31", "WDOG27"),  # virada de ano
    ],
)
def test_wdo_vigente(day, expected):
    assert _run("wdo_contract", day) == expected


@pytest.mark.parametrize(
    "day,expected",
    [
        ("2026-12-14", "WINZ26"),
        ("2026-12-16", "WINZ26"),  # quarta mais proxima do dia 15: ainda e o vencimento
        ("2026-12-17", "WING27"),  # rolagem de 16/12 para 17/12
        ("2026-10-14", "WINV26"),  # dia 15/10 e quinta: vence na quarta 14
        ("2026-10-15", "WINZ26"),
        ("2027-02-17", "WING27"),
        ("2027-02-18", "WINJ27"),
    ],
)
def test_win_vigente(day, expected):
    assert _run("win_contract", day) == expected


def test_loop_nao_fixa_ativo():
    src = LOOP.read_text()
    assert "WINZ26" not in src.split("if [ \"${BASH_SOURCE[0]}\"")[1]
    assert "WDOZ26" not in src.split("if [ \"${BASH_SOURCE[0]}\"")[1]
