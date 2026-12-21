//+------------------------------------------------------------------+
//|                                  MagicWalls_C8_WIN_WallFlipNEG.mq5   |
//|     Magic Walls Lab — C8_PB2_WIN_WALL_FLIP (Reteste Gamma Neg)   |
//|     100% MT5 Puro | Zero Lookahead | Paridade Exata Agente 2     |
//+------------------------------------------------------------------+
#property copyright "Magic Walls Lab — Agent 2 Research"
#property version   "1.00"
#property strict

#include <MagicWalls_MT5Flow_Lib.mqh>

//--- Inputs (Padrao exato aprovado C8_PB2_WIN_WALL_FLIP)
input ulong  InpMagic        = 88113;   // Magic Number (Hedging)
input double InpLots         = 1.0;     // Contratos fixos
input int    InpStartMin     = 560;     // Inicio janela (09:20 = 560)
input int    InpEndMin       = 985;     // Fim janela (16:25 = 985)
input int    InpEodMin       = 1050;    // Zeragem EOD (17:30 = 1050)
input int    InpCooldownBars = 3;       // Cooldown em barras M5 apos saida
input int    InpMaxHoldBars  = 48;      // Timeout maximo em barras M5
input double InpBoBufATR     = 0.05;    // Buffer minimo de rompimento da Wall (ATR)
input int    InpWaitBars     = 5;       // Janela de espera do reteste (1..5 barras)
input double InpRetestProx   = 0.15;    // Proximidade superior do reteste (ATR)
input double InpRetestDeep   = 0.50;    // Limite de penetracao do reteste (ATR)
input double InpSlATR        = 1.10;    // Stop Loss em ATR(14)
input double InpTpRR         = 2.50;    // Take Profit em multiplos do SL (2.5R)

struct SActiveBO
  {
   int    bo_bar;
   int    dir;
   double wall_px;
  };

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

double           g_wm_levels[];
int              g_wm_n          = 0;
SActiveBO        g_active_bo[];
int              g_bo_n          = 0;

//+------------------------------------------------------------------+
//| Constroi lista ordenada unica de Wall + MidWall (sd.walls_wm)    |
//+------------------------------------------------------------------+
void BuildWallMidLevels()
  {
   g_wm_n = 0;
   ArrayResize(g_wm_levels, g_walls.m_n);
   for(int k = 0; k < g_walls.m_n; k++)
     {
      string tp = g_walls.m_walls[k].type;
      if(tp != "Wall" && tp != "MidWall") continue;
      double px = g_walls.m_walls[k].price;
      if(px <= 0.0) continue;
      if(g_wm_n > 0 && MathAbs(px - g_wm_levels[g_wm_n - 1]) < 1e-6) continue;
      g_wm_levels[g_wm_n] = px;
      g_wm_n++;
     }
   ArrayResize(g_wm_levels, g_wm_n);
  }

//+------------------------------------------------------------------+
//| Prune breakouts expirados: mantem apenas i - bo_bar < WaitBars   |
//+------------------------------------------------------------------+
void PruneActiveBO(int cur_idx)
  {
   int w = 0;
   for(int k = 0; k < g_bo_n; k++)
     {
      if((cur_idx - g_active_bo[k].bo_bar) < InpWaitBars)
        {
         if(w != k) g_active_bo[w] = g_active_bo[k];
         w++;
        }
     }
   g_bo_n = w;
  }

//+------------------------------------------------------------------+
//| Adiciona novo breakout ativo                                     |
//+------------------------------------------------------------------+
void PushActiveBO(int bo_bar, int dir, double wall_px)
  {
   if(g_bo_n >= ArraySize(g_active_bo))
      ArrayResize(g_active_bo, g_bo_n + 16);
   g_active_bo[g_bo_n].bo_bar  = bo_bar;
   g_active_bo[g_bo_n].dir     = dir;
   g_active_bo[g_bo_n].wall_px = wall_px;
   g_bo_n++;
  }

//+------------------------------------------------------------------+
//| Expert initialization function                                   |
//+------------------------------------------------------------------+
int OnInit()
  {
   double sym_tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   g_tick = (sym_tick > 0.0) ? sym_tick : 5.0;

   if(!g_flow.Load(IS_WIN))
      Print("[MagicWalls_C8] AVISO: Fluxo CSV nao carregado; usando fallback.");
   if(!g_walls.Init(IS_WIN))
      Print("[MagicWalls_C8] AVISO: Walls CSV nao carregado.");

   g_eng.Init(IS_WIN);
   g_exec.Init(InpMagic, g_tick);

   g_last_bar_time = 0;
   g_cur_date      = "";
   g_busy_until    = -1;
   g_in_pos        = false;
   g_entry_bar_idx = -1;
   g_wm_n          = 0;
   g_bo_n          = 0;
   ArrayResize(g_active_bo, 32);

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
      BuildWallMidLevels();
      g_busy_until    = -1;
      g_in_pos        = false;
      g_entry_bar_idx = -1;
      g_bo_n          = 0;
     }
   else if(!MQLInfoInteger(MQL_TESTER) && g_walls.m_n == 0)
     {
      g_walls.LoadDate(b1_date);
      if(g_walls.m_n > 0)
         BuildWallMidLevels();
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
         has_pos         = false;
        }
     }

   // A partir da barra i >= 4, acompanha retestes e registra novos breakouts (paridade exata com run_pb2_param)
   if(i < 4 || g_wm_n == 0) return;

   SMWBarState st     = g_eng.m_bars[i];
   double      prev_c = g_eng.m_bars[i - 1].close;
   double      atr    = MathMax(2.0 * g_tick, st.atr14);
   double      ci     = st.close;
   double      hi     = st.high;
   double      li     = st.low;

   // Passo 1: Verifica retestes de breakouts ativos (somente se flat, fora do cooldown e na janela)
   if(!has_pos && !g_in_pos && cur_tmin < InpEodMin && i > g_busy_until && st.tmin >= InpStartMin && st.tmin <= InpEndMin)
     {
      bool is_neg_gamma = !g_walls.AboveFlip(ci);
      if(is_neg_gamma)
        {
         for(int k = 0; k < g_bo_n; k++)
           {
            int diff = i - g_active_bo[k].bo_bar;
            if(diff < 1 || diff > InpWaitBars) continue;

            int    d  = g_active_bo[k].dir;
            double wp = g_active_bo[k].wall_px;

            bool retest = false;
            if(d == 1)
               retest = (li <= wp + InpRetestProx * atr) && (li >= wp - InpRetestDeep * atr) && (ci > wp);
            else
               retest = (hi >= wp - InpRetestProx * atr) && (hi <= wp + InpRetestDeep * atr) && (ci < wp);

            if(!retest) continue;
            if(d * st.force <= 0.0) continue;

            // Sinal confirmado: calcula SL 1.1 ATR e TP 2.5R
            double risk  = InpSlATR * atr;
            double sl_px = MW_RoundTick(ci - d * risk, g_tick);
            double tp_px = MW_RoundTick(ci + d * risk * InpTpRR, g_tick);

            double ep = (d == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
            if(ep > 0.0 && (ep - sl_px) * d >= 2.0 * g_tick && (tp_px - ep) * d >= 2.0 * g_tick)
              {
               string cmt = (d == 1) ? "MW_C8_WALLFLIP_L" : "MW_C8_WALLFLIP_S";
               if(g_exec.OpenMarket(d, InpLots, sl_px, tp_px, cmt))
                 {
                  uint rc = g_exec.m_trade.ResultRetcode();
                  if(rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_PLACED)
                    {
                     g_in_pos        = true;
                     g_entry_bar_idx = g_eng.m_nb;
                    }
                 }
              }
            break;
           }
        }
     }

   // Passo 2: Remove breakouts expirados antes de registrar novos
   PruneActiveBO(i);

   // Passo 3: Registra novo rompimento limpo de Wall/MidWall na barra i
   double vslp6 = st.vwap - g_eng.m_bars[MathMax(0, i - 6)].vwap;
   for(int pass = 0; pass < 2; pass++)
     {
      int    d     = (pass == 0) ? 1 : -1;
      bool   found = false;
      double wp    = 0.0;

      if(d == 1)
        {
         // Maior Wall rompida (crossed[-1])
         for(int k = g_wm_n - 1; k >= 0; k--)
           {
            double lv = g_wm_levels[k];
            if(prev_c <= lv && ci > lv + InpBoBufATR * atr)
              { wp = lv; found = true; break; }
           }
        }
      else
        {
         // Menor Wall rompida (crossed[0])
         for(int k = 0; k < g_wm_n; k++)
           {
            double lv = g_wm_levels[k];
            if(prev_c >= lv && ci < lv - InpBoBufATR * atr)
              { wp = lv; found = true; break; }
           }
        }

      if(!found) continue;
      if(d * st.force <= 0.0) continue;
      if(d * (ci - st.vwap) <= 0.0) continue;
      if(d * vslp6 <= 0.0) continue;
      if(d * st.nwe_slope <= 0.0) continue;

      PushActiveBO(i, d, wp);
      break;
     }
  }
//+------------------------------------------------------------------+
