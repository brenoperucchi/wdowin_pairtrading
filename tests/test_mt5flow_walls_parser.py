# -*- coding: utf-8 -*-
"""Testes unitários do parser de Walls diárias da biblioteca Lab (R-0.3).

Espelha exatamente o algoritmo de `CMWWallsHistory::LoadDate()` em
`mt5/Include/MagicWalls_MT5Flow_Lib.mqh` (e `MW_Lab_MT5Flow_Lib.mqh`).
"""

import hashlib
import os
import unittest


def _is_date_token(token: str) -> bool:
    return len(token) == 10 and token[4] == "-" and token[7] == "-"


def _mql_str_to_double(val: str) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def parse_daily_walls_csv(text: str, dstr: str) -> dict:
    """Replica o ramo live de CMWWallsHistory::LoadDate(dstr)."""
    walls: list[dict] = []
    gamma_flip = 0.0
    max_gamma = 0.0
    min_gamma = 0.0
    stale_date = ""

    idx_date = -1
    idx_type = -1
    idx_price = -1
    idx_tier = -1
    header_checked = False

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if len(line) < 3:
            continue
        p = [col.strip() for col in line.split(";")]
        np = len(p)
        if np < 2:
            continue

        if not header_checked:
            header_checked = True
            looks_header = False
            for k, raw_col in enumerate(p):
                col = raw_col.lower()
                if col in ("session_date", "date") or "session_date" in col:
                    idx_date = k
                    looks_header = True
                elif col == "type":
                    idx_type = k
                    looks_header = True
                elif col == "price":
                    idx_price = k
                    looks_header = True
                elif col == "tier":
                    idx_tier = k
                    looks_header = True
                elif col == "width":
                    if idx_tier < 0:
                        idx_tier = k
                    looks_header = True
            if looks_header:
                continue

        col_date, col_type, col_price, col_tier = idx_date, idx_type, idx_price, idx_tier
        if col_type < 0 or col_price < 0:
            if np >= 5 and _is_date_token(p[0]) and _is_date_token(p[1]):
                col_date, col_type, col_price, col_tier = 0, 2, 3, 4
            elif np >= 4 and _is_date_token(p[0]):
                col_date, col_type, col_price, col_tier = 0, 1, 2, 3
            elif np >= 3:
                col_date, col_type, col_price, col_tier = -1, 0, 1, 2
            else:
                continue

        if 0 <= col_date < np:
            row_date = p[col_date]
            if row_date != dstr:
                if stale_date == "":
                    stale_date = row_date
                continue

        if not (0 <= col_type < np and 0 <= col_price < np):
            continue
        tp = p[col_type]
        px = _mql_str_to_double(p[col_price])
        tr = _mql_str_to_double(p[col_tier]) if (0 <= col_tier < np) else 1.0
        if px <= 0.0:
            continue
        if tp == "GammaFlip":
            gamma_flip = px
            continue
        if tp == "MaxGamma":
            max_gamma = px
            tr = 3.0
        if tp == "MinGamma":
            min_gamma = px
            tr = 3.0
        if tp == "MidWall":
            tr = 0.5
        walls.append({"price": px, "tier": tr, "type": tp})

    walls.sort(key=lambda w: w["price"])
    return {
        "walls": walls,
        "m_n": len(walls),
        "gamma_flip": gamma_flip,
        "max_gamma": max_gamma,
        "min_gamma": min_gamma,
        "stale_date": stale_date,
    }


class TestMT5FlowWallsParser(unittest.TestCase):
    def test_win_6_col_with_header(self):
        csv_text = "\n".join(
            [
                "session_date;ref_oi_date;type;price;width;strike_ibov",
                "2026-12-18;2026-12-17;Wall;171000.00;1;168000",
                "2026-12-18;2026-12-17;MidWall;172500.00;1;169500",
                "2026-12-18;2026-12-17;Wall;174000.00;2;171000",
                "2026-12-18;2026-12-17;GammaFlip;174993.41;2;172000",
                "2026-12-18;2026-12-17;MaxGamma;175873.50;3;173000",
                "2026-12-18;2026-12-17;MinGamma;163086.08;2;160000",
            ]
        )
        res = parse_daily_walls_csv(csv_text, "2026-12-18")
        self.assertEqual(res["m_n"], 5)
        self.assertAlmostEqual(res["gamma_flip"], 174993.41, places=2)
        self.assertAlmostEqual(res["max_gamma"], 175873.50, places=2)
        self.assertAlmostEqual(res["min_gamma"], 163086.08, places=2)
        tiers_by_type = {w["type"]: w["tier"] for w in res["walls"] if w["type"] != "Wall"}
        self.assertEqual(tiers_by_type["MidWall"], 0.5)
        self.assertEqual(tiers_by_type["MaxGamma"], 3.0)
        self.assertEqual(tiers_by_type["MinGamma"], 3.0)
        self.assertEqual([w["price"] for w in res["walls"]], sorted(w["price"] for w in res["walls"]))

    def test_wdo_5_col_with_header(self):
        csv_text = "\n".join(
            [
                "session_date;type;price;width;gex",
                "2026-12-18;Wall;5380.00;1;-111870.25",
                "2026-12-18;MidWall;5390.00;1;0.00",
                "2026-12-18;GammaFlip;5376.95;2;0.00",
                "2026-12-18;Wall;5450.00;3;-10519644.50",
            ]
        )
        res = parse_daily_walls_csv(csv_text, "2026-12-18")
        self.assertEqual(res["m_n"], 3)
        self.assertAlmostEqual(res["gamma_flip"], 5376.95, places=2)
        self.assertEqual(sorted({w["tier"] for w in res["walls"]}), [0.5, 1.0, 3.0])

    def test_headerless_6col_5col_and_3col(self):
        win_no_hdr = "\n".join(
            [
                "2026-12-18;2026-12-17;Wall;170000.0;2;167000",
                "2026-12-18;2026-12-17;GammaFlip;174993.41;2;172000",
            ]
        )
        r6 = parse_daily_walls_csv(win_no_hdr, "2026-12-18")
        self.assertEqual(r6["m_n"], 1)
        self.assertAlmostEqual(r6["gamma_flip"], 174993.41, places=2)
        self.assertEqual(r6["walls"][0]["tier"], 2.0)

        wdo_no_hdr = "\n".join(
            [
                "2026-12-18;Wall;5400.0;2;1000.0",
                "2026-12-18;GammaFlip;5376.95;2;0.0",
            ]
        )
        r5 = parse_daily_walls_csv(wdo_no_hdr, "2026-12-18")
        self.assertEqual(r5["m_n"], 1)
        self.assertAlmostEqual(r5["gamma_flip"], 5376.95, places=2)

        raw_3col = "\n".join(
            [
                "MidWall;5390.0;1",
                "Wall;5400.0;3",
                "GammaFlip;5376.95;2",
            ]
        )
        r3 = parse_daily_walls_csv(raw_3col, "2026-12-18")
        self.assertEqual(r3["m_n"], 2)
        self.assertAlmostEqual(r3["gamma_flip"], 5376.95, places=2)
        self.assertEqual([w["tier"] for w in r3["walls"]], [0.5, 3.0])

    def test_stale_date_returns_zero_walls(self):
        csv_text = "\n".join(
            [
                "session_date;ref_oi_date;type;price;width;strike_ibov",
                "2026-12-17;2026-12-16;Wall;171000.00;2;168000",
                "2026-12-17;2026-12-16;GammaFlip;174993.41;2;172000",
            ]
        )
        res = parse_daily_walls_csv(csv_text, "2026-12-18")
        self.assertEqual(res["m_n"], 0)
        self.assertEqual(res["gamma_flip"], 0.0)
        self.assertEqual(res["stale_date"], "2026-12-17")

    def test_real_common_files_2026_12_18_if_present(self):
        common = os.path.join(os.environ.get("APPDATA", ""), "MetaQuotes", "Terminal", "Common", "Files")
        win_fp = os.path.join(common, "magicwalls_gex_win_daily.csv")
        wdo_fp = os.path.join(common, "magicwalls_gex_wdo_daily.csv")
        if not (os.path.isfile(win_fp) and os.path.isfile(wdo_fp)):
            self.skipTest("Arquivos diarios de Common\\Files nao presentes")

        win_txt = open(win_fp, "r", encoding="utf-8", errors="ignore").read()
        wdo_txt = open(wdo_fp, "r", encoding="utf-8", errors="ignore").read()
        if "2026-12-18;" not in win_txt or "2026-12-18;" not in wdo_txt:
            self.skipTest("Arquivos em Common\\Files ja avancaram alem de 2026-12-18")

        r_win = parse_daily_walls_csv(win_txt, "2026-12-18")
        self.assertEqual(r_win["m_n"], 41)
        self.assertAlmostEqual(r_win["gamma_flip"], 174993.41, places=2)
        self.assertEqual(sorted({w["tier"] for w in r_win["walls"]}), [0.5, 1.0, 2.0, 3.0])

        r_wdo = parse_daily_walls_csv(wdo_txt, "2026-12-18")
        self.assertEqual(r_wdo["m_n"], 33)
        self.assertAlmostEqual(r_wdo["gamma_flip"], 5376.95, places=2)
        self.assertEqual(sorted({w["tier"] for w in r_wdo["walls"]}), [0.5, 1.0, 2.0, 3.0])

        # Validar rejeicao com data futura/errada
        self.assertEqual(parse_daily_walls_csv(win_txt, "2026-12-19")["m_n"], 0)
        self.assertEqual(parse_daily_walls_csv(wdo_txt, "2026-12-19")["m_n"], 0)

    def test_mql5_lib_files_parity_and_header_parser_present(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        p1 = os.path.join(root, "mt5", "Include", "MagicWalls_MT5Flow_Lib.mqh")
        p2 = os.path.join(root, "mt5", "Include", "MW_Lab_MT5Flow_Lib.mqh")
        b1 = open(p1, "rb").read()
        b2 = open(p2, "rb").read()
        self.assertEqual(hashlib.sha256(b1).hexdigest(), hashlib.sha256(b2).hexdigest())
        txt = b1.decode("utf-8", errors="ignore")
        self.assertIn('col == "session_date"', txt)
        self.assertIn("IsDateToken(p[0]) && IsDateToken(p[1])", txt)
        self.assertIn("if(row_date != dstr)", txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
