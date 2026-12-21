//+------------------------------------------------------------------+
//|                                     MW_Lab_T3_WDO_BandRun.mq5    |
//|   Magic Walls Lab — Arquétipo WDO_band_run_ALL_x0_ATR_TR3        |
//|   WDO Breakout Banda Gaussiana + Chandelier ATR 3.0 Causal       |
//|   100% Causal, 100% MT5 Puro, Zero Lookahead                     |
//+------------------------------------------------------------------+
#property strict
#property copyright "Magic Walls Lab"
#property version   "1.00"

#include <MW_Lab_MT5Flow_Lib.mqh>

// ─── Inputs ────────────────────────────────────────────────────────
input ulong  InpMagic       = 89101;  // Magic Number (Hedging)
input double InpLots        = 1.0;    // Volume (contratos)
input double InpSlAtr       = 2.0;    // Stop Loss inicial em ATR(14)
input double InpTrailK      = 3.0;    // Trailing Chandelier causal em ATR(14) de entrada
input double InpRngMin      = 1.4;    // Expansão mínima rng / atr14
input double InpWzMin       = 0.0;    // Mínimo wave_z alinhado
input double InpVslMin      = 0.0;    // Mínimo vwap_s5 alinhado
input double InpClosePosMin = 0.65;   // Close position mínimo (LONG>=0.65 / SHORT<=0.35)
input int    InpStartMin    = 555;    // Início sinais (09:15 = 555)
input int    InpEndMin      = 960;    // Fim sinais (16:00 = 960)
input int    InpEodMin      = 1055;   // Encerramento EOD (17:35 = 1055)
input int    InpMaxTrades   = 1;      // Máximo de trades por dia
input int    InpCooldown    = 6;      // Cooldown em barras M5 após saída

// ─── Estado Global ─────────────────────────────────────────────────
CMWFlowHistory   g_flow;
CMWWallsHistory  g_walls;
CMWSessionEngine g_eng;
CMWLabExec       g_exec;

double   g_tick               = 0.5;
datetime g_last_bar_time      = 0;
string   g_cur_sess_date      = "";
int      g_day_trades         = 0;
int      g_next_eligible_idx  = 0;
bool     g_in_pos             = false;
double   g_atr_entry          = 0.0;
double   g_best_px            = 0.0;
datetime g_pos_entry_bar_time = 0;

//+------------------------------------------------------------------+
void ResetSessionState(string dstr)
  {
   g_cur_sess_date      = dstr;
   g_day_trades         = 0;
   g_next_eligible_idx  = 0;
   g_in_pos             = false;
   g_atr_entry          = 0.0;
   g_best_px            = 0.0;
   g_pos_entry_bar_time = 0;
   g_walls.LoadDate(dstr);
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   double ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   g_tick = (ts > 0.0) ? ts : 0.5;

   if(!g_flow.Load(false))
     {
      Print("[MW_Lab_T3_WDO_BandRun] ERRO ao carregar historico de fluxo WDO.");
      return INIT_FAILED;
     }
   if(!g_walls.Init(false))
     {
      Print("[MW_Lab_T3_WDO_BandRun] ERRO ao carregar historico de walls WDO.");
      return INIT_FAILED;
     }

   g_eng.Init(false);
   g_exec.Init(InpMagic, g_tick);

   g_last_bar_time      = 0;
   g_cur_sess_date      = "";
   g_day_trades         = 0;
   g_next_eligible_idx  = 0;
   g_in_pos             = false;
   g_atr_entry          = 0.0;
   g_best_px            = 0.0;
   g_pos_entry_bar_time = 0;

   return INIT_SUCCEEDED;
  }

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
  }

//+------------------------------------------------------------------+
void OnTick()
  {
   datetime now_t = TimeCurrent();
   int now_min = MW_TimeMin(now_t);

   // Encerramento EOD limpo (17:35)
   if(now_min >= InpEodMin)
     {
      int pdir = 0; double pent = 0.0, psl = 0.0, ptp = 0.0; ulong ptk = 0;
      if(g_exec.HasPosition(pdir, pent, psl, ptp, ptk))
        {
         g_exec.CloseAll();
         g_in_pos = false;
        }
     }

   // Avalia estritamente na abertura de uma nova barra M5
   datetime bar0_time = iTime(_Symbol, PERIOD_M5, 0);
   if(bar0_time <= 0) return;

   if(g_last_bar_time == 0)
     {
      g_last_bar_time = bar0_time;
      ResetSessionState(MW_DateStr(bar0_time));
      return;
     }

   if(bar0_time == g_last_bar_time)
      return;
   g_last_bar_time = bar0_time;

   // Copia a barra M5 recém-fechada (b1 = índice 1)
   MqlRates r1[];
   if(CopyRates(_Symbol, PERIOD_M5, 1, 1, r1) != 1)
      return;

   string bar_date   = MW_DateStr(r1[0].time);
   string today_date = MW_DateStr(bar0_time);

   if(bar_date != g_cur_sess_date)
      ResetSessionState(bar_date);

   g_eng.OnClosedBar(_Symbol, r1[0], g_flow);

   if(bar_date != today_date)
     {
      int pdir = 0; double pent = 0.0, psl = 0.0, ptp = 0.0; ulong ptk = 0;
      if(g_exec.HasPosition(pdir, pent, psl, ptp, ptk))
         g_exec.CloseAll();
      g_in_pos = false;
      return;
     }

   int idx = g_eng.m_nb - 1;
   if(idx < 0) return;
   SMWBarState st = g_eng.m_bars[idx];

   int pos_dir = 0; double pos_ent = 0.0, pos_sl = 0.0, pos_tp = 0.0; ulong pos_tk = 0;
   bool has_pos = g_exec.HasPosition(pos_dir, pos_ent, pos_sl, pos_tp, pos_tk);

   if(g_in_pos && !has_pos)
     {
      // Posição fechou intrabar na barra `idx` (SL inicial ou Chandelier SL)
      g_in_pos            = false;
      g_next_eligible_idx = idx + InpCooldown;
     }
   else if(has_pos)
     {
      // EOD check
      if(MW_TimeMin(bar0_time) >= InpEodMin)
        {
         g_exec.CloseAll();
         g_in_pos            = false;
         g_next_eligible_idx = (idx + 1) + InpCooldown;
         return;
        }

      // Trailing Chandelier causal: atualizado no fechamento de cada barra j >= entry_bar (engine.py L459-480)
      if(st.bar_time >= g_pos_entry_bar_time && g_atr_entry > 0.0)
        {
         double min_dist = MathMax(g_tick, (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point);
         if(pos_dir == 1)
           {
            if(st.high > g_best_px) g_best_px = st.high;
            double cand_sl = MW_RoundTick(g_best_px - InpTrailK * g_atr_entry, g_tick);
            if(cand_sl > pos_sl + 0.5 * g_tick)
              {
               double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
               if(bid > 0.0 && bid <= cand_sl)
                 {
                  g_exec.CloseAll();
                  g_in_pos            = false;
                  g_next_eligible_idx = (idx + 1) + InpCooldown;
                  return;
                 }
               double adj_sl = (bid > 0.0) ? MathMin(cand_sl, MW_RoundTick(bid - min_dist, g_tick)) : cand_sl;
               if(adj_sl > pos_sl + 0.5 * g_tick)
                  g_exec.ModifySL(pos_tk, adj_sl, pos_tp);
              }
           }
         else
           {
            if(st.low < g_best_px) g_best_px = st.low;
            double cand_sl = MW_RoundTick(g_best_px + InpTrailK * g_atr_entry, g_tick);
            if(pos_sl <= 0.0 || cand_sl < pos_sl - 0.5 * g_tick)
              {
               double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
               if(ask > 0.0 && ask >= cand_sl)
                 {
                  g_exec.CloseAll();
                  g_in_pos            = false;
                  g_next_eligible_idx = (idx + 1) + InpCooldown;
                  return;
                 }
               double adj_sl = (ask > 0.0) ? MathMax(cand_sl, MW_RoundTick(ask + min_dist, g_tick)) : cand_sl;
               if(pos_sl <= 0.0 || adj_sl < pos_sl - 0.5 * g_tick)
                  g_exec.ModifySL(pos_tk, adj_sl, pos_tp);
              }
           }
        }
      return;
     }

   // ─── Elegibilidade para novo sinal ──────────────────────────────
   if(MW_TimeMin(bar0_time) >= InpEodMin)
      return;
   if(g_day_trades >= InpMaxTrades)
      return;
   if(idx < 6 || idx < g_next_eligible_idx)
      return;
   if(st.tmin < InpStartMin || st.tmin > InpEndMin)
      return;
   if(st.atr14 <= 0.0)
      return;

   SMWBarState prev = g_eng.m_bars[idx - 1];

   // ─── Gatilho band_run (exp_wdo_is.py L123-127) ──────────────────
   double rng       = MathMax(st.high - st.low, g_tick);
   double close_pos = (st.close - st.low) / rng;
   double rng_atr   = rng / st.atr14;

   int sig_dir = 0;
   if(prev.close <= prev.nwe_u && st.close > st.nwe_u && close_pos >= InpClosePosMin && rng_atr >= InpRngMin)
      sig_dir = 1;
   else if(prev.close >= prev.nwe_l && st.close < st.nwe_l && close_pos <= (1.0 - InpClosePosMin) && rng_atr >= InpRngMin)
      sig_dir = -1;

   if(sig_dir == 0)
      return;

   // ─── Filtros MT5 Puros (exp_wdo_is.py L139-142) ─────────────────
   if(st.wave_z * sig_dir < InpWzMin)
      return;
   if(st.vwap_s5 * sig_dir < InpVslMin)
      return;

   // ─── Execução a mercado na abertura de i+1 (sem TP fixo) ───────
   double sl_pts    = MathMax(InpSlAtr * st.atr14, 4.0 * g_tick);
   double entry_est = (sig_dir == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK)
                                     : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(entry_est <= 0.0)
      return;

   double sl_px = entry_est - sig_dir * sl_pts;

   if(g_exec.OpenMarket(sig_dir, InpLots, sl_px, 0.0, "T3_WDO_BandRun"))
     {
      g_in_pos             = true;
      g_day_trades++;
      g_atr_entry          = st.atr14;
      g_pos_entry_bar_time = bar0_time;

      int cdir = 0; double cent = 0.0, csl = 0.0, ctp = 0.0; ulong ctk = 0;
      if(g_exec.HasPosition(cdir, cent, csl, ctp, ctk))
         g_best_px = cent;
      else
         g_best_px = entry_est;
     }
  }
//+------------------------------------------------------------------+
