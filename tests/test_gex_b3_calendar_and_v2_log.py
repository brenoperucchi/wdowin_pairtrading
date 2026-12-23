# -*- coding: utf-8 -*-
import csv
import os
import tempfile
import unittest
from datetime import datetime

from gex.engine import gex_v2_daily_log as log
from gex.engine.b3_dol_parser import _get_dol_expiration


class TestDolExpiryUsesB3Calendar(unittest.TestCase):
    def test_january_2027_skips_new_year_holiday(self):
        self.assertEqual(_get_dol_expiration(2027, 1), datetime(2027, 1, 4))

    def test_february_2027_and_plain_month(self):
        self.assertEqual(_get_dol_expiration(2027, 2), datetime(2027, 2, 1))
        self.assertEqual(_get_dol_expiration(2026, 12), datetime(2026, 12, 1))


class TestGammaFlipV2History(unittest.TestCase):
    def _payload(self, day, flip):
        return {
            "ok": True, "session_date": day, "ref_oi_date": "2026-12-22",
            "WIN": {"ok": True, "spot_win": 1.0, "v1": {"gamma_flip": 10.0}, "v2": {"gamma_flip": flip}},
            "WDO": {"ok": True, "spot_wdo": 1.0, "v1": {}, "v2": {"gamma_flip": None}},
        }

    def test_same_day_replaces_and_new_day_appends(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.csv")
            log.upsert_rows(log.rows_from_payload(self._payload("2026-12-23", 11.0)), path)
            log.upsert_rows(log.rows_from_payload(self._payload("2026-12-23", 12.0)), path)
            total = log.upsert_rows(log.rows_from_payload(self._payload("2026-12-28", 13.0)), path)
            with open(path, encoding="utf-8", newline="") as f:
                rows = list(csv.DictReader(f, delimiter=";"))
        self.assertEqual(total, 2)
        self.assertEqual([(r["session_date"], r["gamma_flip_v2"]) for r in rows],
                         [("2026-12-23", "12.0"), ("2026-12-28", "13.0")])

    def test_asset_without_v2_flip_is_skipped(self):
        rows = log.rows_from_payload(self._payload("2026-12-23", 11.0))
        self.assertEqual([r["asset"] for r in rows], ["WIN"])


if __name__ == "__main__":
    unittest.main()
