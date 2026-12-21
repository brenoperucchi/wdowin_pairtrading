//+------------------------------------------------------------------+
//|                                   MagicWalls_C1_WIN_SpringVWAP.mq5   |
//|     Magic Walls Lab — C1_R1_WIN_SPRING_VWAP (Spring 2-bar Wall)  |
//|     100% MT5 Puro | Zero Lookahead | Paridade Exata Agente 2     |
//+------------------------------------------------------------------+
#property copyright "Magic Walls Lab — Agent 2 Research"
#property version   "1.00"
#property strict

#include <MagicWalls_MT5Flow_Lib.mqh>

//--- Inputs (Padrao exato aprovado C1_R1_WIN_SPRING_VWAP)
input ulong  InpMagic        = 88114;   // Magic Number (Hedging)
input double InpLots         = 1.0;     // Contratos fixos
input int    InpStartMin     = 560;     // Inicio janela (09:20 = 560)
input int    InpEndMin       = 990;     // Fim janela (16:30 = 990)
input int    InpEodMin       = 1050;    // Zeragem EOD (17:30 = 1050)
input int    InpCooldownBars = 3;       // Cooldown em barras M5 apos saida
input int    InpMaxHoldBars  = 48;      // Timeout maximo em barras M5
input double InpMinTier      = 2.0;     // Tier minimo da Wall (2.0 = MEDIA/FORTE/Max/Min/Flip)
input double InpMinPierceATR = 0.05;    // Furo minimo alem da Wall (ATR)
input double InpMaxPierceATR = 0.70;    // Furo maximo alem da Wall (ATR)
input double InpSlATR        = 0.80;    // Stop Loss em ATR(14)
input double InpMinTpATR     = 0.60;    // Distancia minima de TP em ATR(14)
input double InpMinTpR       = 0.70;    // Distancia minima de TP em multiplos de SL

//--- Estado global
CMWFlowHistory   g_flow;
CMWWallsHistory  g_walls;
CMWSessionEngine g_eng;
CMWLabExec       g_exec;

const bool       IS_WIN          = true;
double           g_tick          = 5.0;
datetime         g_last_bar_time = 0;
string           g_cur_date      = "";
int              g_busy_until    = -1;
bool             g_in_pos        = false;
int              g_entry_bar_idx = -1;

double           g_strong_levels[];
int              g_strong_n      = 0;

//+------------------------------------------------------------------+
//| Constroi lista ordenada unica de Walls Strong (tier >= 2.0)      |
//| Inclui Wall MEDIA/FORTE, MaxGamma, MinGamma e GammaFlip (tier 2) |
//| Paridade exata com sd.walls_strong em engine.py                  |
//+------------------------------------------------------------------+
void BuildStrongLevels()
  {
   double tmp[];
   int n = 0;
   ArrayResize(tmp, g_walls.m_n + 2);

   for(int k = 0; k < g_walls.m_n; k++)
     {
      if(g_walls.m_walls[k].tier < InpMinTier) continue;
      if(g_walls.m_walls[k].price <= 0.0) continue;
      tmp[n] = g_walls.m_walls[k].price;
      n++;
     }
   // GammaFlip tem tier 2.0 no CSV, mas CMWWallsHistory armazena separado em m_gamma_flip
   if(InpMinTier <= 2.0 && g_walls.m_gamma_flip > 0.0)
     {
      tmp[n] = g_walls.m_gamma_flip;
      n++;
     }

   ArrayResize(tmp, n);
   if(n > 1) ArraySort(tmp);

   g_strong_n = 0;
   ArrayResize(g_strong_levels, n);
   for(int k = 0; k < n; k++)
     {
      if(g_strong_n > 0 && MathAbs(tmp[k] - g_strong_levels[g_strong_n - 1]) < 1e-6) continue;
      g_strong_levels[g_strong_n] = tmp[k];
      g_strong_n++;
     }
   ArrayResize(g_strong_levels, g_strong_n);
  }

//+------------------------------------------------------------------+
//| Expert initialization function                                   |
//+------------------------------------------------------------------+
int OnInit()
  {
   double sym_tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   g_tick = (sym_tick > 0.0) ? sym_tick : 5.0;

   if(!g_flow.Load(IS_WIN))
      Print("[MagicWalls_C1] AVISO: Fluxo CSV nao carregado; usando fallback.");
   if(!g_walls.Init(IS_WIN))
      Print("[MagicWalls_C1] AVISO: Walls CSV nao carregado.");

   g_eng.Init(IS_WIN);
   g_exec.Init(InpMagic, g_tick);

   g_last_bar_time = 0;
   g_cur_date      = "";
   g_busy_until    = -1;
   g_in_pos        = false;
   g_entry_bar_idx = -1;
   g_strong_n      = 0;

      if(!MQLInfoInteger(MQL_TESTER)) { g_eng.ReplayTodayClosedBars(_Symbol, g_flow, true); if(g_eng.m_nb > 0) g_last_bar_time = g_eng.m_bars[g_eng.m_nb - 1].bar_time; }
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

   g_eng.OnClosedBar(_Symbol, r1[0], g_flow);

   if(b1_date != g_cur_date)
     {
      g_cur_date      = b1_date;
      g_walls.LoadDate(b1_date);
      BuildStrongLevels();
      g_busy_until    = -1;
      g_in_pos        = false;
      g_entry_bar_idx = -1;
     }
   else if(!MQLInfoInteger(MQL_TESTER) && g_walls.m_n == 0)
     {
      g_walls.LoadDate(b1_date);
      if(g_walls.m_n > 0)
         BuildStrongLevels();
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
        }
      return;
     }

   if(cur_tmin >= InpEodMin) return;
   if(i < 3 || i <= g_busy_until || g_strong_n == 0) return;

   SMWBarState st = g_eng.m_bars[i];
   if(st.tmin < InpStartMin || st.tmin > InpEndMin) return;

   double atr = MathMax(2.0 * g_tick, st.atr14);
   double ci  = st.close;
   double hi  = st.high;
   double li  = st.low;
   double c2  = g_eng.m_bars[i - 2].close;
   double l1  = g_eng.m_bars[i - 1].low;
   double h1  = g_eng.m_bars[i - 1].high;

   int sig_d = 0;
   for(int pass = 0; pass < 2; pass++)
     {
      int d = (pass == 0) ? 1 : -1;
      if(d * st.force <= 0.0) continue;

      if(d == 1)
        {
         double lo2 = MathMin(l1, li);
         bool   found = false;
         double wp    = 0.0;
         // Maior Wall forte que atende c[i-2] > W, min(l[i-1], l[i]) < W, c[i] > W (cs[-1])
         for(int k = g_strong_n - 1; k >= 0; k--)
           {
            double lv = g_strong_levels[k];
            if(c2 > lv && lo2 < lv && ci > lv)
              { wp = lv; found = true; break; }
           }
         if(!found) continue;
         double pierce = wp - lo2;
         if(pierce < InpMinPierceATR * atr || pierce > InpMaxPierceATR * atr) continue;
        }
      else
        {
         double hi2 = MathMax(h1, hi);
         bool   found = false;
         double wp    = 0.0;
         // Menor Wall forte que atende c[i-2] < W, max(h[i-1], h[i]) > W, c[i] < W (cs[0])
         for(int k = 0; k < g_strong_n; k++)
           {
            double lv = g_strong_levels[k];
            if(c2 < lv && hi2 > lv && ci < lv)
              { wp = lv; found = true; break; }
           }
         if(!found) continue;
         double pierce = hi2 - wp;
         if(pierce < InpMinPierceATR * atr || pierce > InpMaxPierceATR * atr) continue;
        }

      sig_d = d;
      break;
     }

   if(sig_d == 0) return;

   // SL 0.8 ATR e TP na VWAP com distancia minima max(0.6 ATR, 0.7 * SL)
   double risk   = InpSlATR * atr;
   double sl_px  = MW_RoundTick(ci - sig_d * risk, g_tick);
   double tp_raw = st.vwap;
   double min_tp = MathMax(InpMinTpATR * atr, InpMinTpR * risk);
   if((tp_raw - ci) * sig_d < min_tp) return;
   double tp_px  = MW_RoundTick(tp_raw, g_tick);

   double ep = (sig_d == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(ep <= 0.0) return;
   if((ep - sl_px) * sig_d < 2.0 * g_tick) return;
   if((tp_px - ep) * sig_d < 2.0 * g_tick) return;

   string cmt = (sig_d == 1) ? "MW_C1_SPRINGVWAP_L" : "MW_C1_SPRINGVWAP_S";
   if(g_exec.OpenMarket(sig_d, InpLots, sl_px, tp_px, cmt))
     {
      uint rc = g_exec.m_trade.ResultRetcode();
      if(rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_PLACED)
        {
         g_in_pos        = true;
         g_entry_bar_idx = g_eng.m_nb;
        }
     }
  }
//+------------------------------------------------------------------+
