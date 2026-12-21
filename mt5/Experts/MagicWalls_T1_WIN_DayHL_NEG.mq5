//+------------------------------------------------------------------+
//|                                     MagicWalls_T1_WIN_DayHL_NEG.mq5  |
//|   Magic Walls Lab — Arquétipo T1_WIN_dayhl_NEG_stop_VWP_CL       |
//|   WIN DayHiLo Breakout Gamma NEG (STOP 2 barras + VWAP Close Tr) |
//|   100% Causal, 100% MT5 Puro, Zero Lookahead                     |
//+------------------------------------------------------------------+
#property strict
#property copyright "Magic Walls Lab"
#property version   "1.00"

#include <MagicWalls_MT5Flow_Lib.mqh>

// ─── Inputs ────────────────────────────────────────────────────────
input ulong  InpMagic      = 88102;  // Magic Number (Hedging)
input double InpLots       = 1.0;    // Volume (contratos)
input double InpSlAtr      = 1.5;    // Stop Loss em ATR(14)
input double InpBodyMin    = 0.25;   // Mínimo body_ratio alinhado
input double InpWzMin      = 0.5;    // Mínimo wave_z alinhado
input double InpVslMin     = 0.12;   // Mínimo vwap_s5 alinhado
input int    InpStopTtl    = 2;      // Validade da ordem STOP em barras M5
input int    InpStartMin   = 570;    // Início sinais (09:30 = 570)
input int    InpEndMin     = 990;    // Fim sinais (16:30 = 990)
input int    InpEodMin     = 1055;   // Encerramento EOD (17:35 = 1055)
input int    InpMaxTrades  = 2;      // Máximo de trades por dia
input int    InpCooldown   = 4;      // Cooldown em barras M5 após saída

// ─── Estado Global ─────────────────────────────────────────────────
CMWFlowHistory   g_flow;
CMWWallsHistory  g_walls;
CMWSessionEngine g_eng;
CMWLabExec       g_exec;

double   g_tick               = 5.0;
datetime g_last_bar_time      = 0;
string   g_cur_sess_date      = "";
datetime g_day_start_time     = 0;
int      g_day_trades         = 0;
int      g_next_eligible_idx  = 0;
bool     g_in_pos             = false;
datetime g_pos_entry_bar_time = 0;

bool     g_pending_active     = false;
int      g_pending_bars       = 0;
int      g_pending_deals_ref  = 0;
double   g_pending_stop_px    = 0.0;
double   g_pending_sl_pts     = 0.0;

//+------------------------------------------------------------------+
int CountSessionInDeals(datetime from_t)
  {
   if(from_t <= 0) return 0;
   if(!HistorySelect(from_t, TimeCurrent() + 60))
      return 0;
   int total = HistoryDealsTotal();
   int cnt   = 0;
   for(int i = 0; i < total; i++)
     {
      ulong dtk = HistoryDealGetTicket(i);
      if(dtk == 0) continue;
      if(HistoryDealGetString(dtk, DEAL_SYMBOL) != _Symbol) continue;
      if((ulong)HistoryDealGetInteger(dtk, DEAL_MAGIC) != InpMagic) continue;
      long entry_type = HistoryDealGetInteger(dtk, DEAL_ENTRY);
      if(entry_type == DEAL_ENTRY_IN)
         cnt++;
     }
   return cnt;
  }

//+------------------------------------------------------------------+
datetime FloorM5BarTime(datetime t)
  {
   return (t - (t % 300));
  }

//+------------------------------------------------------------------+
void ResetSessionState(string dstr, datetime ref_time)
  {
   g_cur_sess_date      = dstr;
   g_day_start_time     = ref_time - (ref_time % 86400);
   int saved_tr         = MW_LoadDailyIntGV("MW_LAB_TRADES", InpMagic, dstr);
   g_day_trades         = (saved_tr >= 0) ? saved_tr : 0;
   g_next_eligible_idx  = 0;
   g_in_pos             = false;
   g_pos_entry_bar_time = 0;
   g_pending_active     = false;
   g_pending_bars       = 0;
   g_pending_deals_ref  = 0;
   g_pending_stop_px    = 0.0;
   g_pending_sl_pts     = 0.0;
   g_walls.LoadDate(dstr);
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   double ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   g_tick = (ts > 0.0) ? ts : 5.0;

   if(!g_flow.Load(true))
     {
      Print("[MagicWalls_T1_WIN_DayHL_NEG] ERRO ao carregar historico de fluxo WIN.");
      return INIT_FAILED;
     }
   if(!g_walls.Init(true))
     {
      Print("[MagicWalls_T1_WIN_DayHL_NEG] ERRO ao carregar historico de walls WIN.");
      return INIT_FAILED;
     }

   g_eng.Init(true);
   g_exec.Init(InpMagic, g_tick);

   g_last_bar_time      = 0;
   g_cur_sess_date      = "";
   g_day_start_time     = 0;
   g_day_trades         = 0;
   g_next_eligible_idx  = 0;
   g_in_pos             = false;
   g_pos_entry_bar_time = 0;
   g_pending_active     = false;
   g_pending_bars       = 0;

      if(!MQLInfoInteger(MQL_TESTER)) { g_eng.ReplayTodayClosedBars(_Symbol, g_flow, true); if(g_eng.m_nb > 0) g_last_bar_time = g_eng.m_bars[g_eng.m_nb - 1].bar_time; }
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
      ulong ptk = 0;
      if(g_exec.HasPending(ptk))
        {
         g_exec.CancelPendings();
         g_pending_active = false;
        }
      int pdir = 0; double pent = 0.0, psl = 0.0, ptp = 0.0; ulong tk = 0;
      if(g_exec.HasPosition(pdir, pent, psl, ptp, tk))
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
      ResetSessionState(MW_DateStr(bar0_time), bar0_time);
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
      ResetSessionState(bar_date, r1[0].time);

   g_eng.OnClosedBar(_Symbol, r1[0], g_flow);

   // Se virou o dia (b1 pertence ao pregão anterior), limpa pendências/sobras e aguarda barra de hoje
   if(bar_date != today_date)
     {
      ulong ptk = 0;
      if(g_exec.HasPending(ptk)) g_exec.CancelPendings();
      int pdir = 0; double pent = 0.0, psl = 0.0, ptp = 0.0; ulong tk = 0;
      if(g_exec.HasPosition(pdir, pent, psl, ptp, tk)) g_exec.CloseAll();
      g_in_pos         = false;
      g_pending_active = false;
      return;
     }

   int idx = g_eng.m_nb - 1;
   if(idx < 0) return;
   SMWBarState st = g_eng.m_bars[idx];

   int pos_dir = 0; double pos_ent = 0.0, pos_sl = 0.0, pos_tp = 0.0; ulong pos_tk = 0;
   bool has_pos  = g_exec.HasPosition(pos_dir, pos_ent, pos_sl, pos_tp, pos_tk);
   ulong pend_tk = 0;
   bool has_pend = g_exec.HasPending(pend_tk);

   // ─── Gestão de ordem STOP pendente (validade de 2 barras M5) ────
   if(g_pending_active)
     {
      if(has_pos)
        {
         // Ordem STOP executou durante a barra `idx`
         g_pending_active = false;
         g_in_pos         = true;
         g_day_trades++;
         MW_SaveDailyIntGV("MW_LAB_TRADES", InpMagic, g_cur_sess_date, g_day_trades);
         datetime p_time = (datetime)PositionGetInteger(POSITION_TIME);
         g_pos_entry_bar_time = (p_time > 0) ? FloorM5BarTime(p_time) : st.bar_time;

         // Se abriu com gap além do stop_px, alinha SL a exatamente sl_pts do entry_px (engine.py L375)
         if(g_pending_sl_pts > 0.0 && MathAbs(pos_ent - g_pending_stop_px) >= g_tick)
           {
            double target_sl = MW_RoundTick(pos_ent - pos_dir * g_pending_sl_pts, g_tick);
            double min_dist  = MathMax(g_tick, (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point);
            double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
            double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
            if(pos_dir == 1 && target_sl <= bid - min_dist && MathAbs(target_sl - pos_sl) >= g_tick)
               g_exec.ModifySL(pos_tk, target_sl, pos_tp);
            else if(pos_dir == -1 && target_sl >= ask + min_dist && MathAbs(target_sl - pos_sl) >= g_tick)
               g_exec.ModifySL(pos_tk, target_sl, pos_tp);
           }
        }
      else if(!has_pend)
        {
         // Pendente sumiu sem posição aberta: verificar se executou e stopou na mesma barra `idx`
         int cur_deals = CountSessionInDeals(g_day_start_time);
         if(cur_deals > g_pending_deals_ref)
           {
            g_day_trades++;
            MW_SaveDailyIntGV("MW_LAB_TRADES", InpMagic, g_cur_sess_date, g_day_trades);
            g_next_eligible_idx = idx + InpCooldown;
           }
         g_pending_active = false;
        }
      else
        {
         // Ainda pendente: conta quantas barras M5 inteiras se passaram
         g_pending_bars++;
         if(g_pending_bars >= InpStopTtl || MW_TimeMin(bar0_time) >= InpEodMin)
           {
            g_exec.CancelPendings();
            g_pending_active = false;
            has_pend         = false;
           }
        }
     }

   // ─── Gestão de posição aberta & Trailing estrutural VWAP Close ──
   if(g_in_pos && !has_pos)
     {
      // Posição fechou intrabar durante a barra `idx` (SL)
      g_in_pos            = false;
      g_next_eligible_idx = idx + InpCooldown;
     }
   else if(has_pos)
     {
      // EOD check na abertura da barra
      if(MW_TimeMin(bar0_time) >= InpEodMin)
        {
         g_exec.CloseAll();
         g_in_pos            = false;
         g_next_eligible_idx = (idx + 1) + InpCooldown;
         return;
        }

      // Trailing estrutural VWAP close (engine.py L468-470, L480-482: estritamente j > entry_bar)
      if(st.bar_time > g_pos_entry_bar_time)
        {
         bool cross_vwap = (pos_dir == 1 && st.close < st.vwap) ||
                           (pos_dir == -1 && st.close > st.vwap);
         if(cross_vwap)
           {
            g_exec.CloseAll();
            g_in_pos            = false;
            g_next_eligible_idx = (idx + 1) + InpCooldown;
            return;
           }
        }
      return;
     }

   if(has_pend || g_pending_active)
      return;

   // ─── Verificações de elegibilidade para novo sinal ──────────────
   if(MW_TimeMin(bar0_time) >= InpEodMin)
      return;
   if(g_day_trades >= InpMaxTrades)
      return;
   if(idx < 5 || idx < g_next_eligible_idx)
      return;
   if(st.tmin < InpStartMin || st.tmin > InpEndMin)
      return;
   if(st.atr14 <= 0.0)
      return;

   // ─── Regime Gamma NEG obrigatório (exp_t1.py L70-72) ───────────
   if(g_walls.AboveFlip(st.close))
      return;

   // ─── Gatilho DayHiLo (exp_t1.py L102-107) ──────────────────────
   int sig_dir = 0;
   if(st.close > st.prev_day_high)
      sig_dir = 1;
   else if(st.close < st.prev_day_low)
      sig_dir = -1;

   if(sig_dir == 0)
      return;

   // ─── Qualidade do candle & Fluxo 80/20 & VWAP (exp_t1.py L116-132)
   double rng        = MathMax(st.high - st.low, g_tick);
   double body_ratio = (st.close - st.open) / rng;
   if(body_ratio * sig_dir < InpBodyMin)
      return;

   if(st.wave_z * sig_dir < InpWzMin || st.force * sig_dir <= 0.0)
      return;

   if((st.close - st.vwap) * sig_dir <= 0.0)
      return;
   if(st.vwap_s5 * sig_dir < InpVslMin)
      return;

   // ─── Execução: Ordem STOP em high[i] / low[i] (validade 2 barras)
   double stop_px = (sig_dir == 1) ? st.high : st.low;
   double sl_pts  = MathMax(InpSlAtr * st.atr14, 4.0 * g_tick);
   double ask     = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   double bid     = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(ask <= 0.0 || bid <= 0.0)
      return;

   double ref_px   = (sig_dir == 1) ? MathMax(ask, stop_px) : MathMin(bid, stop_px);
   double sl_px    = ref_px - sig_dir * sl_pts;
   datetime exp_tm = bar0_time + InpStopTtl * PeriodSeconds(PERIOD_M5);

   int deals_before = CountSessionInDeals(g_day_start_time);

   if(g_exec.PlaceStop(sig_dir, InpLots, stop_px, sl_px, 0.0, exp_tm, "T1_WIN_DayHL_NEG"))
     {
      // Verifica se acionou imediatamente a mercado (gap além do stop_px)
      int cdir = 0; double cent = 0.0, csl = 0.0, ctp = 0.0; ulong ctk = 0;
      if(g_exec.HasPosition(cdir, cent, csl, ctp, ctk))
        {
         g_in_pos             = true;
         g_pending_active     = false;
         g_day_trades++;
         MW_SaveDailyIntGV("MW_LAB_TRADES", InpMagic, g_cur_sess_date, g_day_trades);
         g_pos_entry_bar_time = bar0_time;
        }
      else
        {
         g_pending_active    = true;
         g_pending_bars      = 0;
         g_pending_deals_ref = deals_before;
         g_pending_stop_px   = MW_RoundTick(stop_px, g_tick);
         g_pending_sl_pts    = sl_pts;
        }
     }
  }
//+------------------------------------------------------------------+
