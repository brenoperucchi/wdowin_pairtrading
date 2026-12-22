//+------------------------------------------------------------------+
//|                                       MagicWalls_T3_WIN_VolDHL.mq5   |
//|   Magic Walls Lab — Arquétipo T3_WIN_vol_dhl_ALL_TP2.5 / TP3.0   |
//|   WIN Expansão de Range DayHiLo + Wall Clearance + Fluxo 80/20   |
//|   100% Causal, 100% MT5 Puro, Zero Lookahead                     |
//+------------------------------------------------------------------+
#property strict
#property copyright "Magic Walls Lab"
#property version   "1.00"

#include <MagicWalls_MT5Flow_Lib.mqh>

// ─── Inputs ────────────────────────────────────────────────────────
input ulong  InpMagic       = 88101;  // Magic Number (Hedging)
input double InpLots        = 1.0;    // Volume (contratos)
input double InpTpR         = 2.5;    // Take Profit em R (testar 2.5 e 3.0)
input double InpSlAtr       = 2.0;    // Stop Loss em ATR(14)
input double InpRngMin      = 1.6;    // Expansão mínima rng / atr14
input double InpWzMin       = 0.5;    // Mínimo wave_z alinhado
input double InpClrAtr      = 2.0;    // Distância mínima até Wall forte (tier>=2) em ATR
input double InpClosePosMin = 0.65;   // Close position mínimo (LONG>=0.65 / SHORT<=0.35)
input int    InpStartMin    = 570;    // Início sinais (09:30 = 570)
input int    InpEndMin      = 990;    // Fim sinais (16:30 = 990)
input int    InpEodMin      = 1055;   // Encerramento EOD (17:35 = 1055)
input int    InpMaxTrades   = 2;      // Máximo de trades por dia
input int    InpCooldown    = 4;      // Cooldown em barras M5 após saída

// ─── Estado Global ─────────────────────────────────────────────────
CMWFlowHistory   g_flow;
CMWWallsHistory  g_walls;
CMWSessionEngine g_eng;
CMWLabExec       g_exec;

double   g_tick              = 5.0;
datetime g_last_bar_time     = 0;
string   g_cur_sess_date     = "";
int      g_day_trades        = 0;
int      g_next_eligible_idx = 0;
bool     g_in_pos            = false;

//+------------------------------------------------------------------+
int OnInit()
  {
   double ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   g_tick = (ts > 0.0) ? ts : 5.0;

   if(!g_flow.Load(true))
     {
      Print("[MagicWalls_T3_WIN_VolDHL] ERRO ao carregar historico de fluxo WIN.");
      return INIT_FAILED;
     }
   if(!g_walls.Init(true))
     {
      Print("[MagicWalls_T3_WIN_VolDHL] ERRO ao carregar historico de walls WIN.");
      return INIT_FAILED;
     }

   g_eng.Init(true);
   g_exec.Init(InpMagic, g_tick);

   g_last_bar_time     = 0;
   g_cur_sess_date     = "";
   g_day_trades        = 0;
   g_next_eligible_idx = 0;
   g_in_pos            = false;

      if(!MQLInfoInteger(MQL_TESTER)) { g_eng.ReplayTodayClosedBars(_Symbol, g_flow, true); if(g_eng.m_nb > 0) g_last_bar_time = g_eng.m_bars[g_eng.m_nb - 1].bar_time; }
   return INIT_SUCCEEDED;
  }

//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
  }

//+------------------------------------------------------------------+
void ResetSessionState(string dstr)
  {
   g_cur_sess_date     = dstr;
   int saved_tr        = MW_LoadDailyIntGV("MW_LAB_TRADES", InpMagic, dstr);
   g_day_trades        = (saved_tr >= 0) ? saved_tr : 0;
   g_next_eligible_idx = 0;
   g_in_pos            = false;
   g_walls.LoadDate(dstr);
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
      string d0 = MW_DateStr(bar0_time);
      ResetSessionState(d0);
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

   // Atualiza engine causal em TODA barra fechada (preserva histórico multi-dia do NWE)
   if(bar_date != g_cur_sess_date)
      ResetSessionState(bar_date);
   else if(!MQLInfoInteger(MQL_TESTER) && g_walls.m_n == 0)
      g_walls.LoadDate(bar_date);

   g_eng.OnClosedBar(_Symbol, r1[0], g_flow);

   // Se virou o dia (b1 ainda pertence ao pregão anterior), limpa sobra e aguarda 1ª barra de hoje fechar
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

   // Checa estado da posição
   int pos_dir = 0; double pos_ent = 0.0, pos_sl = 0.0, pos_tp = 0.0; ulong pos_tk = 0;
   bool has_pos = g_exec.HasPosition(pos_dir, pos_ent, pos_sl, pos_tp, pos_tk);

   if(g_in_pos && !has_pos)
     {
      // Posição encerrou intrabar durante a barra `idx` (SL ou TP)
      g_in_pos            = false;
      g_next_eligible_idx = idx + InpCooldown;
     }

   if(has_pos)
      return;

   // Não abre novas operações após EOD ou limite diário ou cooldown
   if(MW_TimeMin(bar0_time) >= InpEodMin)
      return;
   if(g_day_trades >= InpMaxTrades)
      return;
   if(idx < 6 || idx < g_next_eligible_idx)
      return;

   SMWBarState st = g_eng.m_bars[idx];
   if(st.tmin < InpStartMin || st.tmin > InpEndMin)
      return;
   if(st.atr14 <= 0.0)
      return;

   // ─── Gatilho vol_dhl (exp_t3.py L97-102) ────────────────────────
   double rng       = MathMax(st.high - st.low, g_tick);
   double close_pos = (st.close - st.low) / rng;

   int sig_dir = 0;
   if(st.close > st.prev_day_high && close_pos >= InpClosePosMin)
      sig_dir = 1;
   else if(st.close < st.prev_day_low && close_pos <= (1.0 - InpClosePosMin))
      sig_dir = -1;

   if(sig_dir == 0)
      return;

   // ─── Filtros MT5 Puros (exp_t3.py L108-130) ─────────────────────
   // 1. Expansão de range
   double rng_atr = rng / st.atr14;
   if(rng_atr < InpRngMin)
      return;

   // 2. Fluxo 80/20 alinhado
   if(st.wave_z * sig_dir < InpWzMin || st.force * sig_dir <= 0.0)
      return;

   // 3. VWAP & vwap_s5 alinhados
   if((st.close - st.vwap) * sig_dir <= 0.0 || st.vwap_s5 * sig_dir <= 0.0)
      return;

   // 4. Wall Clearance: distância até próxima Wall forte (tier >= 2.0) >= InpClrAtr * ATR14
   if(InpClrAtr > 0.0)
     {
      double wdist_atr = g_walls.NextWallDistATR(st.close, sig_dir, 2.0, st.atr14);
      if(wdist_atr < InpClrAtr)
         return;
     }

   // ─── Execução a mercado na abertura de i+1 ──────────────────────
   double sl_pts    = MathMax(InpSlAtr * st.atr14, 4.0 * g_tick);
   double entry_est = (sig_dir == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK)
                                     : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(entry_est <= 0.0)
      return;

   double sl_px = entry_est - sig_dir * sl_pts;
   double tp_px = (InpTpR > 0.0) ? (entry_est + sig_dir * InpTpR * sl_pts) : 0.0;

   if(g_exec.OpenMarket(sig_dir, InpLots, sl_px, tp_px, "T3_WIN_VolDHL"))
     {
      g_in_pos = true;
      g_day_trades++;
      MW_SaveDailyIntGV("MW_LAB_TRADES", InpMagic, g_cur_sess_date, g_day_trades);
     }
  }
//+------------------------------------------------------------------+
