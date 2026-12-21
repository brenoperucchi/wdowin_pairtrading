//+------------------------------------------------------------------+
//|                                   MagicWalls_C4_WIN_FlatVwapMR.mq5   |
//|     Magic Walls Lab — C4_R3_WIN_FLATVWAP_MR (Gauss + VWAP Flat)  |
//|     100% MT5 Puro | Zero Lookahead | Paridade Exata Agente 2     |
//+------------------------------------------------------------------+
#property copyright "Magic Walls Lab — Agent 2 Research"
#property version   "1.00"
#property strict

#include <MagicWalls_MT5Flow_Lib.mqh>

//--- Inputs (Padrao exato aprovado C4_R3_WIN_FLATVWAP_MR)
input ulong  InpMagic        = 88112;   // Magic Number (Hedging)
input double InpLots         = 1.0;     // Contratos fixos
input int    InpStartMin     = 565;     // Inicio janela (09:25 = 565)
input int    InpEndMin       = 990;     // Fim janela (16:30 = 990)
input int    InpEodMin       = 1050;    // Zeragem EOD (17:30 = 1050)
input int    InpCooldownBars = 3;       // Cooldown em barras M5 apos saida
input int    InpMaxHoldBars  = 48;      // Timeout maximo em barras M5
input double InpFlatVwapMax  = 0.35;    // |vwap_slope6| maximo em ATR(14)
input double InpBandThr      = 1.25;    // Limiar extremo nwe_band_pos
input double InpVwapDistATR  = 1.20;    // Distancia minima da VWAP em ATR(14)
input double InpSlATR        = 1.40;    // Stop Loss em ATR(14)
input double InpMinTpATR     = 0.60;    // Distancia minima de TP em ATR(14)
input double InpMinTpR       = 0.70;    // Distancia minima de TP em multiplos de SL

//--- Estado global
CMWFlowHistory   g_flow;
CMWSessionEngine g_eng;
CMWLabExec       g_exec;

const bool       IS_WIN          = true;
double           g_tick          = 5.0;
datetime         g_last_bar_time = 0;
string           g_cur_date      = "";
int              g_busy_until    = -1;
bool             g_in_pos        = false;
int              g_entry_bar_idx = -1;

//+------------------------------------------------------------------+
//| Expert initialization function                                   |
//+------------------------------------------------------------------+
int OnInit()
  {
   double sym_tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   g_tick = (sym_tick > 0.0) ? sym_tick : 5.0;

   if(!g_flow.Load(IS_WIN))
      Print("[MagicWalls_C4] AVISO: Fluxo CSV nao carregado; usando fallback.");

   g_eng.Init(IS_WIN);
   g_exec.Init(InpMagic, g_tick);

   g_last_bar_time = 0;
   g_cur_date      = "";
   g_busy_until    = -1;
   g_in_pos        = false;
   g_entry_bar_idx = -1;

   if(!MQLInfoInteger(MQL_TESTER))
     {
      g_eng.ReplayTodayClosedBars(_Symbol, g_flow, false);
      if(g_eng.m_nb > 0)
        {
         g_last_bar_time = g_eng.m_bars[g_eng.m_nb - 1].bar_time;
         g_cur_date      = MW_DateStr(g_last_bar_time);
         int    pdir = 0; double pep = 0.0, psl = 0.0, ptp = 0.0; ulong ptk = 0;
         if(g_exec.HasPosition(pdir, pep, psl, ptp, ptk))
           {
            g_in_pos        = true;
            g_entry_bar_idx = MW_LoadDailyIntGV("MW_LAB_ENTIDX", InpMagic, g_cur_date);
            if(g_entry_bar_idx < 0)
              {
               datetime pos_t = (datetime)PositionGetInteger(POSITION_TIME);
               g_entry_bar_idx = g_eng.m_nb;
               for(int b = 0; b < g_eng.m_nb; b++)
                 {
                  if(g_eng.m_bars[b].bar_time + 300 > pos_t) { g_entry_bar_idx = b; break; }
                 }
              }
           }
        }
     }
   return(INIT_SUCCEEDED);
  }

//+------------------------------------------------------------------+
//| Expert deinitialization function                                 |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
  }

//+------------------------------------------------------------------+
//| Expert tick function                                             |
//+------------------------------------------------------------------+
void OnTick()
  {
   datetime cur_bar_time = iTime(_Symbol, PERIOD_M5, 0);
   if(cur_bar_time == 0) return;

   int cur_tmin = MW_TimeMin(cur_bar_time);
   if(cur_bar_time == g_last_bar_time) return;
   g_last_bar_time = cur_bar_time;

   // 1) Le barra fechada b1 (shift 1) — 100% causal
   MqlRates r1[1];
   if(CopyRates(_Symbol, PERIOD_M5, 1, 1, r1) != 1) return;

   string b1_date  = MW_DateStr(r1[0].time);
   string cur_date = MW_DateStr(cur_bar_time);

   g_eng.OnClosedBar(_Symbol, r1[0], g_flow, false);

   if(b1_date != g_cur_date)
     {
      g_cur_date      = b1_date;
      g_busy_until    = -1;
      g_in_pos        = false;
      g_entry_bar_idx = -1;
      MW_ClearDailyIntGV("MW_LAB_ENTIDX", InpMagic);
     }

   int    pos_dir = 0;
   double pos_ep = 0.0, pos_sl = 0.0, pos_tp = 0.0;
   ulong  pos_tk = 0;
   bool   has_pos = g_exec.HasPosition(pos_dir, pos_ep, pos_sl, pos_tp, pos_tk);

   if(cur_date != b1_date)
     {
      if(has_pos) g_exec.CloseAll();
      g_in_pos = false;
      return;
     }

   int i = g_eng.m_nb - 1;
   if(i < 0) return;

   if(g_in_pos && !has_pos)
     {
      g_in_pos        = false;
      g_busy_until    = i + InpCooldownBars;
      g_entry_bar_idx = -1;
      MW_ClearDailyIntGV("MW_LAB_ENTIDX", InpMagic);
     }

   if(has_pos)
     {
      g_in_pos = true;
      bool eod_hit  = (cur_tmin >= InpEodMin || g_eng.m_bars[i].tmin >= InpEodMin);
      bool time_hit = (g_entry_bar_idx >= 0 && (i - g_entry_bar_idx) >= InpMaxHoldBars);
      if(eod_hit || time_hit)
        {
         g_exec.CloseAll();
         g_in_pos        = false;
         g_busy_until    = i + InpCooldownBars;
         g_entry_bar_idx = -1;
         MW_ClearDailyIntGV("MW_LAB_ENTIDX", InpMagic);
        }
      return;
     }

   if(cur_tmin >= InpEodMin) return;
   if(i < 6 || i <= g_busy_until) return;

   SMWBarState st = g_eng.m_bars[i];
   if(st.tmin < InpStartMin || st.tmin > InpEndMin) return;

   double atr = MathMax(2.0 * g_tick, st.atr14);

   // Regime VWAP Flat: |vwap[i] - vwap[i-6]| / atr <= 0.35
   double vslp6 = st.vwap - g_eng.m_bars[i - 6].vwap;
   if(MathAbs(vslp6) > InpFlatVwapMax * atr) return;

   // Extremo Banda Gauss Principal + Esticamento vs VWAP
   double ci    = st.close;
   double bp    = (ci - st.nwe_c) / MathMax(g_tick, st.nwe_u - st.nwe_c);
   double vdist = (ci - st.vwap) / atr;

   int sig_d = 0;
   if(bp <= -InpBandThr && vdist <= -InpVwapDistATR)
      sig_d = 1;
   else if(bp >= InpBandThr && vdist >= InpVwapDistATR)
      sig_d = -1;

   if(sig_d == 0) return;

   // SL 1.4 ATR e TP na Media Gauss (nwe_c) com distancia minima
   double risk   = InpSlATR * atr;
   double sl_px  = MW_RoundTick(ci - sig_d * risk, g_tick);
   double tp_raw = st.nwe_c;
   double min_tp = MathMax(InpMinTpATR * atr, InpMinTpR * risk);
   if((tp_raw - ci) * sig_d < min_tp) return;
   double tp_px  = MW_RoundTick(tp_raw, g_tick);

   double ep = (sig_d == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(ep <= 0.0) return;
   if((ep - sl_px) * sig_d < 2.0 * g_tick) return;
   if((tp_px - ep) * sig_d < 2.0 * g_tick) return;

   string cmt = (sig_d == 1) ? "MW_C4_FLATVWAP_L" : "MW_C4_FLATVWAP_S";
   if(g_exec.OpenMarket(sig_d, InpLots, sl_px, tp_px, cmt))
     {
      uint rc = g_exec.m_trade.ResultRetcode();
      if(rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_PLACED)
        {
         g_in_pos        = true;
         g_entry_bar_idx = g_eng.m_nb;
         MW_SaveDailyIntGV("MW_LAB_ENTIDX", InpMagic, g_cur_date, g_entry_bar_idx);
        }
     }
  }
//+------------------------------------------------------------------+
