//+------------------------------------------------------------------+
//|                                     MW_Lab_C7_WIN_GaussPB.mq5    |
//|     Magic Walls Lab — C7_PB1_WIN_GAUSS_PB (Pullback Media Gauss) |
//|     100% MT5 Puro | Zero Lookahead | Paridade Exata Agente 2     |
//+------------------------------------------------------------------+
#property copyright "Magic Walls Lab — Agent 2 Research"
#property version   "1.00"
#property strict

#include <MW_Lab_MT5Flow_Lib.mqh>

//--- Inputs (Padrao exato aprovado C7_PB1_WIN_GAUSS_PB)
input ulong  InpMagic         = 88111;   // Magic Number (Hedging)
input double InpLots          = 1.0;     // Contratos fixos
input int    InpStartMin      = 565;     // Inicio janela (09:25 = 565)
input int    InpEndMin        = 985;     // Fim janela (16:25 = 985)
input int    InpEodMin        = 1050;    // Zeragem EOD (17:30 = 1050)
input int    InpCooldownBars  = 3;       // Cooldown em barras M5 apos saida
input int    InpMaxHoldBars   = 48;      // Timeout maximo em barras M5
input double InpSpaceWallATR  = 0.80;    // Espaco minimo ate Wall principal oposta (ATR)
input double InpTouchAboveATR = 0.20;    // Zona de toque acima/abaixo da NWE (ATR)
input double InpTouchDeepATR  = 0.80;    // Limite de penetracao na NWE (ATR)
input double InpCloseTolATR   = 0.10;    // Tolerancia de fechamento vs NWE (ATR)
input double InpSlATR         = 1.40;    // Stop Loss em ATR(14)
input double InpMinTpATR      = 0.70;    // Distancia minima de TP em ATR(14)
input double InpMinTpR        = 0.80;    // Distancia minima de TP em multiplos de SL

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

//+------------------------------------------------------------------+
//| Espaco ate a proxima Wall principal (Wall / MaxGamma / MinGamma) |
//| Paridade exata com next_wall_level(ci, d, sd.walls_main, 0.01)   |
//+------------------------------------------------------------------+
bool HasEnoughMainWallSpace(double px, int dir, double min_space_pts)
  {
   if(min_space_pts <= 0.0) return true;
   double best_d = 1e18;
   for(int k = 0; k < g_walls.m_n; k++)
     {
      if(g_walls.m_walls[k].tier < 1.0) continue; // Exclui MidWall (0.5); GammaFlip nao esta em m_walls
      double d = (dir == 1) ? (g_walls.m_walls[k].price - px) : (px - g_walls.m_walls[k].price);
      if(d >= 0.01 && d < best_d)
         best_d = d;
     }
   if(best_d > 1e17) return true; // Sem Wall principal bloqueando
   return (best_d >= min_space_pts);
  }

//+------------------------------------------------------------------+
//| Expert initialization function                                   |
//+------------------------------------------------------------------+
int OnInit()
  {
   double sym_tick = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   g_tick = (sym_tick > 0.0) ? sym_tick : 5.0;

   if(!g_flow.Load(IS_WIN))
      Print("[MW_Lab_C7] AVISO: Fluxo CSV nao carregado; usando fallback.");
   if(!g_walls.Init(IS_WIN))
      Print("[MW_Lab_C7] AVISO: Walls CSV nao carregado.");

   g_eng.Init(IS_WIN);
   g_exec.Init(InpMagic, g_tick);

   g_last_bar_time = 0;
   g_cur_date      = "";
   g_busy_until    = -1;
   g_in_pos        = false;
   g_entry_bar_idx = -1;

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

   // Atualiza motor de sessao sempre com b1 (mantem warmup NWE continuo)
   g_eng.OnClosedBar(_Symbol, r1[0], g_flow);

   // Detecta virada de dia da barra fechada
   if(b1_date != g_cur_date)
     {
      g_cur_date      = b1_date;
      g_walls.LoadDate(b1_date);
      g_busy_until    = -1;
      g_in_pos        = false;
      g_entry_bar_idx = -1;
     }

   // Estado atual de posicao
   int    pos_dir = 0;
   double pos_ep = 0.0, pos_sl = 0.0, pos_tp = 0.0;
   ulong  pos_tk = 0;
   bool   has_pos = g_exec.HasPosition(pos_dir, pos_ep, pos_sl, pos_tp, pos_tk);

   // Se estamos na abertura de um novo pregao (b1 pertence ao pregao anterior), garante flat e nao sinaliza
   if(cur_date != b1_date)
     {
      if(has_pos) g_exec.CloseAll();
      g_in_pos = false;
      return;
     }

   int i = g_eng.m_nb - 1;
   if(i < 0) return;

   // Se estava posicionado e foi stopado/realizado na barra b1, dispara cooldown
   if(g_in_pos && !has_pos)
     {
      g_in_pos        = false;
      g_busy_until    = i + InpCooldownBars;
      g_entry_bar_idx = -1;
     }

   // Gerenciamento EOD / Timeout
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

   // Nao abre trade apos EOD ou durante cooldown ou antes de 7 barras (i >= 6)
   if(cur_tmin >= InpEodMin) return;
   if(i < 6 || i <= g_busy_until) return;

   SMWBarState st = g_eng.m_bars[i];
   if(st.tmin < InpStartMin || st.tmin > InpEndMin) return;

   double atr = MathMax(2.0 * g_tick, st.atr14);
   double ci  = st.close;
   double hi  = st.high;
   double li  = st.low;
   double nc  = st.nwe_c;
   double vw  = st.vwap;
   double slp = st.nwe_slope;
   double vslp = st.vwap - g_eng.m_bars[i - 6].vwap;

   int sig_d = 0;
   for(int pass = 0; pass < 2; pass++)
     {
      int d = (pass == 0) ? 1 : -1;

      // Tendencia (NWE slope + VWAP slope6 + Close vs VWAP) + Onda 80/20
      if(d * slp <= 0.0) continue;
      if(d * vslp <= 0.0) continue;
      if(d * (ci - vw) <= 0.0) continue;
      if(d * st.wave <= 0.0) continue;

      // Espaco livre ate Wall principal oposta >= 0.8 ATR
      if(!HasEnoughMainWallSpace(ci, d, InpSpaceWallATR * atr)) continue;

      // Toque / Retracao na Media Gauss (mkt_touch)
      if(d == 1)
        {
         if(!(li <= nc + InpTouchAboveATR * atr && li >= nc - InpTouchDeepATR * atr && ci >= nc - InpCloseTolATR * atr))
            continue;
        }
      else
        {
         if(!(hi >= nc - InpTouchAboveATR * atr && hi <= nc + InpTouchDeepATR * atr && ci <= nc + InpCloseTolATR * atr))
            continue;
        }

      sig_d = d;
      break;
     }

   if(sig_d == 0) return;

   // Calcula SL e TP (Banda Gauss oposta) com filtro de distancia minima
   double risk  = InpSlATR * atr;
   double sl_px = MW_RoundTick(ci - sig_d * risk, g_tick);
   double tp_raw = (sig_d == 1) ? st.nwe_u : st.nwe_l;
   double min_tp = MathMax(InpMinTpATR * atr, InpMinTpR * risk);
   if((tp_raw - ci) * sig_d < min_tp) return;
   double tp_px = MW_RoundTick(tp_raw, g_tick);

   // Validacao estrita contra preco atual de execucao (open[i+1] / bid-ask)
   double ep = (sig_d == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(ep <= 0.0) return;
   if((ep - sl_px) * sig_d < 2.0 * g_tick) return;
   if((tp_px - ep) * sig_d < 2.0 * g_tick) return;

   string cmt = (sig_d == 1) ? "MW_C7_GAUSSPB_L" : "MW_C7_GAUSSPB_S";
   if(g_exec.OpenMarket(sig_d, InpLots, sl_px, tp_px, cmt))
     {
      uint rc = g_exec.m_trade.ResultRetcode();
      if(rc == TRADE_RETCODE_DONE || rc == TRADE_RETCODE_PLACED)
        {
         g_in_pos        = true;
         g_entry_bar_idx = g_eng.m_nb; // indice da barra de entrada (ei = i + 1)
        }
     }
  }
//+------------------------------------------------------------------+
