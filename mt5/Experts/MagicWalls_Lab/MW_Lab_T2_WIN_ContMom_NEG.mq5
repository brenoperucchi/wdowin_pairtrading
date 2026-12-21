//+------------------------------------------------------------------+
//|                                   MW_Lab_T2_WIN_ContMom_NEG.mq5  |
//|   Magic Walls Lab — Arquétipo T2_WIN_cont_mom_NEG_TP2.0          |
//|   WIN Trend Continuation Momentum em Gamma NEG + Fluxo 80/20     |
//|   100% Causal, 100% MT5 Puro, Zero Lookahead                     |
//+------------------------------------------------------------------+
#property strict
#property copyright "Magic Walls Lab"
#property version   "1.00"

#include <MW_Lab_MT5Flow_Lib.mqh>

// ─── Inputs ────────────────────────────────────────────────────────
input ulong  InpMagic       = 88103;  // Magic Number (Hedging)
input double InpLots        = 1.0;    // Volume (contratos)
input double InpSlAtr       = 1.2;    // Stop Loss em ATR(14)
input double InpTpR         = 2.0;    // Take Profit em R
input double InpVslMin      = 0.05;   // Inclinação mínima VWAP (5 barras) em ATR
input double InpNslMin      = 0.03;   // Inclinação mínima NWE (1 barra) em ATR
input double InpDistMin     = 0.2;    // Distância mínima |close - vwap| / atr14
input double InpDistMax     = 1.5;    // Distância máxima |close - vwap| / atr14
input double InpWzMin       = 0.5;    // Mínimo wave_z alinhado
input double InpFzMin       = 0.5;    // Mínimo force_z alinhado
input double InpBodyMin     = 0.35;   // Mínimo body_ratio alinhado
input int    InpNoDivBars   = 8;      // Janela sem divergência MT5 contrária (barras)
input bool   InpUseExactDiv = true;   // true = paridade exata engine.py; false = HasContraDivL2R1
input int    InpStartMin    = 570;    // Início sinais (09:30 = 570)
input int    InpEndMin      = 990;    // Fim sinais (16:30 = 990)
input int    InpEodMin      = 1055;   // Encerramento EOD (17:35 = 1055)
input int    InpMaxTrades   = 2;      // Máximo de trades por dia
input int    InpCooldown    = 4;      // Cooldown em barras M5 após saída

// ─── Estruturas para Detector Causal Exato de Divergência (engine.py)
struct SPivotRec
  {
   int    idx;
   double price;
   double wave;
  };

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

// Estado do detector de divergência causal (engine.py _compute_causal_div_flags)
SPivotRec g_piv_lows[];
SPivotRec g_piv_highs[];
double    g_abs_waves[];
int       g_last_bull_div = -999;
int       g_last_bear_div = -999;
int       g_div_bull_age  = 999;
int       g_div_bear_age  = 999;

//+------------------------------------------------------------------+
double CalcWaveMedian(const double &arr[], int cnt)
  {
   if(cnt <= 0) return 1.0;
   double tmp[];
   ArrayResize(tmp, cnt);
   for(int k = 0; k < cnt; k++) tmp[k] = arr[k];
   ArraySort(tmp);
   double med = (cnt % 2 == 1) ? tmp[cnt / 2] : 0.5 * (tmp[cnt / 2 - 1] + tmp[cnt / 2]);
   return MathMax(med, 1.0);
  }

//+------------------------------------------------------------------+
void UpdateExactCausalDiv(int i)
  {
   // Paridade 100% com engine.py L81-128 (_compute_causal_div_flags)
   int nw = ArraySize(g_abs_waves);
   ArrayResize(g_abs_waves, nw + 1);
   g_abs_waves[nw] = MathAbs(g_eng.m_bars[i].wave);
   double wmed = CalcWaveMedian(g_abs_waves, nw + 1);

   int p = i - 1;
   if(p >= 2)
     {
      double lp = g_eng.m_bars[p].low;
      if(lp <= g_eng.m_bars[p - 1].low && lp <= g_eng.m_bars[p - 2].low && lp <= g_eng.m_bars[i].low)
        {
         double wp = g_eng.m_bars[p].wave;
         int nl = ArraySize(g_piv_lows);
         for(int k = nl - 1; k >= 0; k--)
           {
            int dist = p - g_piv_lows[k].idx;
            if(dist < 3) continue;
            if(dist > 20) break;
            if(lp <= g_piv_lows[k].price + 5.0 * g_tick && wp > g_piv_lows[k].wave + 0.4 * wmed)
              {
               g_last_bull_div = i;
               break;
              }
           }
         ArrayResize(g_piv_lows, nl + 1);
         g_piv_lows[nl].idx   = p;
         g_piv_lows[nl].price = lp;
         g_piv_lows[nl].wave  = wp;
        }

      double hp = g_eng.m_bars[p].high;
      if(hp >= g_eng.m_bars[p - 1].high && hp >= g_eng.m_bars[p - 2].high && hp >= g_eng.m_bars[i].high)
        {
         double wp = g_eng.m_bars[p].wave;
         int nh = ArraySize(g_piv_highs);
         for(int k = nh - 1; k >= 0; k--)
           {
            int dist = p - g_piv_highs[k].idx;
            if(dist < 3) continue;
            if(dist > 20) break;
            if(hp >= g_piv_highs[k].price - 5.0 * g_tick && wp < g_piv_highs[k].wave - 0.4 * wmed)
              {
               g_last_bear_div = i;
               break;
              }
           }
         ArrayResize(g_piv_highs, nh + 1);
         g_piv_highs[nh].idx   = p;
         g_piv_highs[nh].price = hp;
         g_piv_highs[nh].wave  = wp;
        }
     }

   g_div_bull_age = (g_last_bull_div >= 0) ? (i - g_last_bull_div) : 999;
   g_div_bear_age = (g_last_bear_div >= 0) ? (i - g_last_bear_div) : 999;
  }

//+------------------------------------------------------------------+
void ResetSessionState(string dstr)
  {
   g_cur_sess_date     = dstr;
   g_day_trades        = 0;
   g_next_eligible_idx = 0;
   g_in_pos            = false;
   ArrayResize(g_piv_lows, 0);
   ArrayResize(g_piv_highs, 0);
   ArrayResize(g_abs_waves, 0);
   g_last_bull_div = -999;
   g_last_bear_div = -999;
   g_div_bull_age  = 999;
   g_div_bear_age  = 999;
   g_walls.LoadDate(dstr);
  }

//+------------------------------------------------------------------+
int OnInit()
  {
   double ts = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   g_tick = (ts > 0.0) ? ts : 5.0;

   if(!g_flow.Load(true))
     {
      Print("[MW_Lab_T2_WIN_ContMom_NEG] ERRO ao carregar historico de fluxo WIN.");
      return INIT_FAILED;
     }
   if(!g_walls.Init(true))
     {
      Print("[MW_Lab_T2_WIN_ContMom_NEG] ERRO ao carregar historico de walls WIN.");
      return INIT_FAILED;
     }

   g_eng.Init(true);
   g_exec.Init(InpMagic, g_tick);

   g_last_bar_time     = 0;
   g_cur_sess_date     = "";
   g_day_trades        = 0;
   g_next_eligible_idx = 0;
   g_in_pos            = false;
   ArrayResize(g_piv_lows, 0);
   ArrayResize(g_piv_highs, 0);
   ArrayResize(g_abs_waves, 0);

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

   int idx = g_eng.m_nb - 1;
   if(idx >= 0)
      UpdateExactCausalDiv(idx);

   if(bar_date != today_date)
     {
      int pdir = 0; double pent = 0.0, psl = 0.0, ptp = 0.0; ulong ptk = 0;
      if(g_exec.HasPosition(pdir, pent, psl, ptp, ptk))
         g_exec.CloseAll();
      g_in_pos = false;
      return;
     }

   if(idx < 0) return;

   int pos_dir = 0; double pos_ent = 0.0, pos_sl = 0.0, pos_tp = 0.0; ulong pos_tk = 0;
   bool has_pos = g_exec.HasPosition(pos_dir, pos_ent, pos_sl, pos_tp, pos_tk);

   if(g_in_pos && !has_pos)
     {
      // Posição fechou intrabar na barra `idx` (SL ou TP)
      g_in_pos            = false;
      g_next_eligible_idx = idx + InpCooldown;
     }

   if(has_pos)
      return;

   // ─── Elegibilidade ──────────────────────────────────────────────
   if(MW_TimeMin(bar0_time) >= InpEodMin)
      return;
   if(g_day_trades >= InpMaxTrades)
      return;
   if(idx < 8 || idx < g_next_eligible_idx)
      return;

   SMWBarState st = g_eng.m_bars[idx];
   if(st.tmin < InpStartMin || st.tmin > InpEndMin)
      return;
   if(st.atr14 <= 0.0)
      return;

   // ─── Regime Gamma NEG obrigatório (exp_t2.py L66-68) ───────────
   if(g_walls.AboveFlip(st.close))
      return;

   // ─── Direção concordante VWAP + NWE slope (exp_t2.py L70-76) ───
   double nwe_sl_atr = st.nwe_slope / st.atr14;
   int sig_dir = 0;
   if(st.vwap_s5 >= InpVslMin && nwe_sl_atr >= InpNslMin && st.close > st.vwap && st.close > st.nwe_c)
      sig_dir = 1;
   else if(st.vwap_s5 <= -InpVslMin && nwe_sl_atr <= -InpNslMin && st.close < st.vwap && st.close < st.nwe_c)
      sig_dir = -1;

   if(sig_dir == 0)
      return;

   // ─── Distância controlada da VWAP (exp_t2.py L82-85) ───────────
   double dv = ((st.close - st.vwap) / st.atr14) * sig_dir;
   if(dv < InpDistMin || dv > InpDistMax)
      return;

   // ─── Sem divergência MT5 contrária nos últimos 8 candles ───────
   if(InpNoDivBars > 0)
     {
      if(InpUseExactDiv)
        {
         if(sig_dir == 1 && g_div_bear_age <= InpNoDivBars) return;
         if(sig_dir == -1 && g_div_bull_age <= InpNoDivBars) return;
        }
      else
        {
         if(g_eng.HasContraDivL2R1(sig_dir, InpNoDivBars)) return;
        }
     }

   // ─── Gatilho cont_mom (exp_t2.py L119-123) ─────────────────────
   double rng        = MathMax(st.high - st.low, g_tick);
   double body_ratio = (st.close - st.open) / rng;
   if(body_ratio * sig_dir < InpBodyMin)
      return;
   if(st.wave_z * sig_dir < InpWzMin)
      return;
   if(st.force_z * sig_dir < InpFzMin)
      return;

   // ─── Execução a mercado na abertura de i+1 ──────────────────────
   double sl_pts    = MathMax(InpSlAtr * st.atr14, 4.0 * g_tick);
   double entry_est = (sig_dir == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK)
                                     : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(entry_est <= 0.0)
      return;

   double sl_px = entry_est - sig_dir * sl_pts;
   double tp_px = (InpTpR > 0.0) ? (entry_est + sig_dir * InpTpR * sl_pts) : 0.0;

   if(g_exec.OpenMarket(sig_dir, InpLots, sl_px, tp_px, "T2_WIN_ContMom_NEG"))
     {
      g_in_pos = true;
      g_day_trades++;
     }
  }
//+------------------------------------------------------------------+
