# -*- coding: utf-8 -*-
"""Testes para F-1 (leilão separado no painel de fluxo) e R-0.6 (rolagem WDO configurável)."""

import os
import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

import numpy as np

from core.profit_mt5_flow_engine import SymbolMicrostructureState, filter_incremental_mt5_ticks
from gex.engine.mt5_prices import get_b3_expected_wdo_contract


def _brt_epoch(year: int, month: int, day: int, hour: int, minute: int, second: int = 0) -> int:
    """Converte data/hora BRT para o 'UTC falso' usado pelo MT5 e pelo motor de fluxo."""
    return int(datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc).timestamp())


class TestFlowAuctionAndWdoRollover(unittest.TestCase):
    def test_f1_win_opening_and_closing_auction_excluded_from_delta_cvd_inst(self):
        day = "2026-12-18"
        st = SymbolMicrostructureState("WIN", 50, 10, 5.0, 60.0)
        st.reset_session(day)
        st.walls = [{"type": "Wall", "price": 168000.0, "width": 3, "label": "W3"}]
        st._init_wall_stats()

        t_open = _brt_epoch(2026, 12, 18, 9, 0, 1)
        t_mid1 = _brt_epoch(2026, 12, 18, 10, 15, 0)
        t_mid2 = _brt_epoch(2026, 12, 18, 10, 16, 0)
        t_mid3 = _brt_epoch(2026, 12, 18, 10, 17, 0)
        t_close = _brt_epoch(2026, 12, 18, 18, 30, 0)

        # Abertura: 1º ms tem 67.000 contratos (2 ticks no mesmo ms) marcados como compra
        # Contínuo: 100 inst compra + 35 médio venda + 5 varejo venda => delta=+60, inst=+100, mid=-35, ret=-5
        # Fechamento (>= 18:25): 47 ticks somando 34.104 contratos todos marcados como compra (achado 01_fluxo/01b)
        ts_list = [t_open, t_open, t_mid1, t_mid2, t_mid3] + [t_close] * 47
        msc_list = [
            t_open * 1000 + 120,
            t_open * 1000 + 120,
            t_mid1 * 1000 + 250,
            t_mid2 * 1000 + 500,
            t_mid3 * 1000 + 750,
        ] + [t_close * 1000 + 100 + i for i in range(47)]
        px_list = [167500.0, 167500.0, 168000.0, 168005.0, 168005.0] + [168005.0] * 47
        # 47 ticks somando exatos 34.104 (46*725 + 754 = 34104)
        close_vols = [725.0] * 46 + [754.0]
        self.assertEqual(int(sum(close_vols)), 34104)
        vol_list = [40000.0, 27000.0, 100.0, 35.0, 5.0] + close_vols
        side_list = [1, 1, 1, -1, -1] + [1] * 47

        st.ingest_batch_vectorized(
            np.array(ts_list, dtype=np.int64),
            np.array(px_list, dtype=np.float64),
            np.array(vol_list, dtype=np.float64),
            np.array(side_list, dtype=np.int8),
            msc_arr=np.array(msc_list, dtype=np.int64),
        )

        payload = st.get_summary_payload()
        totals = payload["session_totals"]
        self.assertEqual(payload["flow_mode"], "MT5_MEASURED_ONLY")
        self.assertFalse(payload["brokers_available"])
        self.assertEqual(totals["buy_vol"], 100.0)
        self.assertEqual(totals["sell_vol"], 40.0)
        self.assertEqual(totals["delta"], 60.0)
        self.assertEqual(totals["total_delta"], 60.0)
        # Contadores internos não contam leilão; API MT5 omite camadas estimadas (F-7 / Bloco P)
        self.assertEqual(st.inst_buy_vol, 100.0)
        self.assertEqual(st.inst_sell_vol, 0.0)
        self.assertEqual(st.mid_buy_vol - st.mid_sell_vol, -35.0)
        self.assertEqual(st.ret_buy_vol - st.ret_sell_vol, -5.0)
        for hidden_k in ("inst_buy_vol", "inst_sell_vol", "inst_delta", "mid_delta", "retail_delta"):
            self.assertNotIn(hidden_k, totals)
        self.assertEqual(totals["auction_volume"], 101104.0)
        self.assertEqual(totals["opening_auction_volume"], 67000.0)
        self.assertEqual(totals["closing_auction_volume"], 34104.0)
        self.assertEqual(totals["auction_deals"], 49)
        self.assertEqual(totals["total_volume"], 101244.0)

        # VWAP e Volume Profile preservam o volume do leilão sem poluir delta/POC direction
        expected_vwap = round(sum(p * v for p, v in zip(px_list, vol_list)) / sum(vol_list), 2)
        self.assertAlmostEqual(payload["vwap"], expected_vwap, places=2)
        vp = payload["volume_profile"]
        self.assertEqual(vp["total_vol"], 101244.0)
        bin_168000 = next(b for b in vp["bins"] if b["p"] == 168000.0)
        self.assertEqual(bin_168000["v"], 34244.0)  # 100 + 35 + 5 + 34104
        self.assertEqual(bin_168000["d"], 60.0)     # delta sem leilão!

        # Barra M5 de 18:30 tem auction_vol=34104, delta_bar=0, cvd_total inalterado (=60)
        close_bar = st.m5_bars[(t_close // 300) * 300]
        self.assertEqual(close_bar["buy_vol"], 0.0)
        self.assertEqual(close_bar["sell_vol"], 0.0)
        self.assertEqual(close_bar["delta_bar"], 0.0)
        self.assertEqual(close_bar["auction_vol"], 34104.0)
        self.assertEqual(close_bar["cvd_total"], 60.0)

        # Wall stats na zona de 168000 não incluem ticks do leilão
        wstat = st.wall_stats["Wall_168000.00"]
        self.assertEqual(wstat["buy_vol"], 100.0)
        self.assertEqual(wstat["sell_vol"], 40.0)
        self.assertEqual(wstat["deals"], 3)

        # Verifica paridade quando ingestão chega em 3 lotes incrementais (streaming)
        st_inc = SymbolMicrostructureState("WIN", 50, 10, 5.0, 60.0)
        st_inc.reset_session(day)
        for s_i, e_i in ((0, 2), (2, 5), (5, len(ts_list))):
            st_inc.ingest_batch_vectorized(
                np.array(ts_list[s_i:e_i], dtype=np.int64),
                np.array(px_list[s_i:e_i], dtype=np.float64),
                np.array(vol_list[s_i:e_i], dtype=np.float64),
                np.array(side_list[s_i:e_i], dtype=np.int8),
                msc_arr=np.array(msc_list[s_i:e_i], dtype=np.int64),
            )
        p_inc = st_inc.get_summary_payload()["session_totals"]
        self.assertEqual(p_inc["delta"], 60.0)
        self.assertEqual(p_inc["auction_volume"], 101104.0)
        self.assertEqual(p_inc["opening_auction_volume"], 67000.0)
        self.assertEqual(p_inc["closing_auction_volume"], 34104.0)

    def test_f1_wdo_keeps_after_1825_and_ingest_trade_win_closing(self):
        # WDO: separa 1º ms da abertura, mas mantém negócios normais após 18:25 (com compra e venda)
        st_wdo = SymbolMicrostructureState("WDO", 20, 5, 0.5, 2.5)
        st_wdo.reset_session("2026-12-18")
        t_open = _brt_epoch(2026, 12, 18, 9, 0, 0)
        t_1827 = _brt_epoch(2026, 12, 18, 18, 27, 0)
        st_wdo.ingest_batch_vectorized(
            np.array([t_open, t_1827, t_1827], dtype=np.int64),
            np.array([5380.0, 5385.0, 5385.5], dtype=np.float64),
            np.array([50.0, 30.0, 10.0], dtype=np.float64),
            np.array([1, 1, -1], dtype=np.int8),
            msc_arr=np.array([t_open * 1000 + 10, t_1827 * 1000 + 100, t_1827 * 1000 + 200], dtype=np.int64),
        )
        t_wdo = st_wdo.get_summary_payload()["session_totals"]
        self.assertEqual(t_wdo["opening_auction_volume"], 50.0)
        self.assertEqual(t_wdo["closing_auction_volume"], 0.0)
        self.assertEqual(t_wdo["buy_vol"], 30.0)
        self.assertEqual(t_wdo["sell_vol"], 10.0)
        self.assertEqual(t_wdo["delta"], 20.0)

        # WIN ingest_trade individual às 18:30 também vai para auction_volume sem mexer no delta
        st_win = SymbolMicrostructureState("WIN", 50, 10, 5.0, 60.0)
        st_win.reset_session("2026-12-18")
        st_win.ingest_trade(_brt_epoch(2026, 12, 18, 14, 0, 0), 167900.0, 100.0, 1)
        st_win.ingest_trade(_brt_epoch(2026, 12, 18, 18, 30, 0), 168005.0, 500.0, 1)
        tot = st_win.get_summary_payload()["session_totals"]
        self.assertEqual(tot["buy_vol"], 100.0)
        self.assertEqual(tot["delta"], 100.0)
        self.assertEqual(tot["auction_volume"], 500.0)
        self.assertEqual(tot["closing_auction_volume"], 500.0)

    def test_r06_wdo_rollover_alignment_and_configurability(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MW_WDO_SYMBOL", None)
            os.environ.pop("MW_WDO_ROLL_LEAD_BDAYS", None)
            os.environ.pop("MW_WDO_ROLL_DATE", None)

            # Dez/2026 antes de 28/12 -> WDOF27; a partir de 28/12 -> WDOG27 (alinhado aos robôs)
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 12, 21)), ("WDOF27", "WDOZ26"))
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 12, 23)), ("WDOF27", "WDOZ26"))
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 12, 28)), ("WDOG27", "WDOF27"))
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 12, 29)), ("WDOG27", "WDOF27"))
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 12, 30)), ("WDOG27", "WDOF27"))
            self.assertEqual(get_b3_expected_wdo_contract(date(2027, 1, 4)), ("WDOG27", "WDOF27"))

            # Meses históricos seguem intactos
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 10, 29)), ("WDOX26", "WDOV26"))
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 10, 30)), ("WDOZ26", "WDOX26"))
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 11, 27)), ("WDOZ26", "WDOX26"))
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 11, 30)), ("WDOF27", "WDOZ26"))

        # Modo oficial (apenas último du do mês): em 28/12 ainda retorna WDOF27 e muda só em 30/12
        with patch.dict(os.environ, {"MW_WDO_ROLL_DATE": "official"}, clear=False):
            os.environ.pop("MW_WDO_SYMBOL", None)
            os.environ.pop("MW_WDO_ROLL_LEAD_BDAYS", None)
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 12, 28)), ("WDOF27", "WDOZ26"))
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 12, 30)), ("WDOG27", "WDOF27"))
            # Parametrizável por dias úteis de antecedência
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 12, 28), roll_lead_bdays=2), ("WDOG27", "WDOF27"))

        with patch.dict(os.environ, {"MW_WDO_ROLL_DATE": "official", "MW_WDO_ROLL_LEAD_BDAYS": "2"}, clear=False):
            os.environ.pop("MW_WDO_SYMBOL", None)
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 12, 28)), ("WDOG27", "WDOF27"))

        # Override MW_WDO_SYMBOL afeta apenas consulta ao vivo (ref_date=None / hoje), não consultas históricas
        with patch.dict(os.environ, {"MW_WDO_SYMBOL": "WDOG27"}, clear=False):
            self.assertEqual(get_b3_expected_wdo_contract(), ("WDOG27", "WDOF27"))
            self.assertEqual(get_b3_expected_wdo_contract(date(2026, 10, 29)), ("WDOX26", "WDOV26"))

    def test_f2_incremental_cursor_zero_loss_on_same_ms_splits(self):
        # Simula 40 ticks incluindo rajada de 30 ticks no exato mesmo milissegundo partida entre dois polls
        start_epoch = _brt_epoch(2026, 12, 18, 8, 55, 0)
        t0 = _brt_epoch(2026, 12, 18, 9, 40, 10)
        burst_msc = t0 * 1000 + 250
        dt = np.dtype([("time", np.int64), ("time_msc", np.int64), ("volume", np.float64), ("flags", np.int64)])

        all_rows = []
        # 5 ticks antes do burst
        for i in range(5):
            all_rows.append((t0 - 1, (t0 - 1) * 1000 + i * 10, 5.0 + i, 1))
        # 30 ticks no exato mesmo ms (half buy, half sell — delta esperado = 0 no burst se não houver perda)
        for i in range(30):
            all_rows.append((t0, burst_msc, 10.0, 1 if i % 2 == 0 else -1))
        # 5 ticks depois do burst
        for i in range(5):
            all_rows.append((t0 + 1, (t0 + 1) * 1000 + i * 10, 20.0, -1 if i % 2 == 0 else 1))

        full_arr = np.array(all_rows, dtype=dt)

        # Poll 1: traz até o 14º tick do burst (índice 19)
        batch1 = full_arr[:19]
        p1, cur_msc, cur_cnt = filter_incremental_mt5_ticks(batch1, 0, 0, start_epoch)
        self.assertEqual(len(p1), 19)
        self.assertEqual(cur_msc, burst_msc)
        self.assertEqual(cur_cnt, 14)

        # Poll 2: com overlap de 1s (começa no índice 0) e buffer expandido até o fim da rajada + 5 ticks finais
        p2, cur_msc2, cur_cnt2 = filter_incremental_mt5_ticks(full_arr, cur_msc, cur_cnt, start_epoch)
        self.assertEqual(len(p2), 21)  # 16 restantes do burst + 5 posteriores = 21
        self.assertEqual(cur_msc2, int(full_arr[-1]["time_msc"]))
        self.assertEqual(cur_cnt2, 1)

        # Poll 3 repetido sem novidade -> 0 ticks, sem duplicata
        p3, cur_msc3, cur_cnt3 = filter_incremental_mt5_ticks(full_arr, cur_msc2, cur_cnt2, start_epoch)
        self.assertEqual(len(p3), 0)
        self.assertEqual((cur_msc3, cur_cnt3), (cur_msc2, cur_cnt2))

        joined = np.concatenate((p1, p2))
        self.assertEqual(len(joined), len(full_arr))
        self.assertEqual(float(joined["volume"].sum()), float(full_arr["volume"].sum()))
        net_expected = float(np.sum(full_arr["volume"] * full_arr["flags"]))
        net_actual = float(np.sum(joined["volume"] * joined["flags"]))
        self.assertEqual(net_actual, net_expected)


if __name__ == "__main__":
    unittest.main(verbosity=2)
