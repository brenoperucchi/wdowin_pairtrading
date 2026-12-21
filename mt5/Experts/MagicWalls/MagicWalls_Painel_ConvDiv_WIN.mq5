//+------------------------------------------------------------------+
//|                                       MagicWalls_Painel_ConvDiv.mq5  |
//| Magic Walls Lab — Robo do Painel (WYK80_DELTA20_WALL_F15)        |
//| Fluxo 80/20 MT5 Puro + Divergencia v3.2 + Wall Pierce +          |
//| Convergencia WIN x WDO + Delta Contra + VWAP >= 0.8 ATR +        |
//| Gestao Estrutural SL_ATR10 + TP_NEXT_ANY_F15 (100% Causal)       |
//+------------------------------------------------------------------+
#property copyright "Magic Walls Lab"
#property description "WYK80_DELTA20_WALL_F15: Delta + Div v3.2 + Wall + VWAP + Convergencia WINxWDO"
#property version   "1.00"
#property strict

#include <MagicWalls_MT5Flow_Lib.mqh>

input bool   InpIsWin        = true;     // True=WIN$N | False=WDO$N
input string InpPairSymbol   = "WDO$N";  // Simbolo Par (WDO$N p/ WIN, WIN$N p/ WDO)
input double InpLots         = 1.0;      // Lotes (1 contrato)
input ulong  InpMagicNumber = 88201;    // Magic Number (Hedging)
input int    InpMinEntryMin  = 545;      // Inicio Entradas (09:05 = 545)
input int    InpMaxEntryMin  = 1005;     // Fim Entradas (16:45 = 1005)
input int    InpEodCloseMin  = 1050;     // Encerramento EOD (17:30 = 1050)
input int    InpPairLookback = 6;        // Lookback Convergencia Par (barras M5)
input double InpPairMinTier  = 2.0;      // Tier Minimo Wall Oposta do Par
input double InpVwapMinAtr   = 0.8;      // Afastamento Minimo VWAP (x ATR14)

// Estruturas auxiliares para ZigZag e Divergencia v3.2 (modulo.py)
struct SZZPivot
  {
   int    idx;
   int    side;   // +1 fundo (buy), -1 topo (sell)
   double px;
   int    conf;
  };

struct SPoolItem
  {
   int    idx;
   double px;
  };

CMWFlowHistory   g_flow;
CMWWallsHistory  g_walls;
CMWWallsHistory  g_pair_walls;
CMWSessionEngine g_eng;
CMWLabExec       g_exec;

double   g_tick          = 5.0;
datetime g_last_bar_time = 0;
datetime g_busy_bar_time = 0;
string   g_pair_symbol   = "";

int WdoContractYM(const string sym)
  {
   if(!MW_IsIndividualWdoContract(sym)) return 0;
   string codes = "FGHJKMNQUVXZ";
   int m_idx = StringFind(codes, StringSubstr(sym, 3, 1));
   if(m_idx < 0) return 0;
   int yr = (int)StringToInteger(StringSubstr(sym, 4, 2));
   return yr * 12 + (m_idx + 1);
  }

//+------------------------------------------------------------------+
//| Mediana exata de |wave| em bars[0..upto_idx] (modulo.py L523)    |
//+------------------------------------------------------------------+
double CalcAbsWaveMedian(const SMWBarState &bars[], int upto_idx)
  {
   int cnt = upto_idx + 1;
   if(cnt <= 0)
      return 0.0;
   double tmp[];
   ArrayResize(tmp, cnt);
   for(int i = 0; i < cnt; i++)
      tmp[i] = MathAbs(bars[i].wave);
   ArraySort(tmp);
   if((cnt % 2) == 1)
      return tmp[cnt / 2];
   return 0.5 * (tmp[cnt / 2 - 1] + tmp[cnt / 2]);
  }

//+------------------------------------------------------------------+
//| Extrai niveis ("Wall", "MidWall") para engine_v32 (modulo.py)    |
//+------------------------------------------------------------------+
void BuildDivLevels(const CMWWallsHistory &wh, double &out_lvls[])
  {
   ArrayResize(out_lvls, wh.m_n);
   int k = 0;
   for(int i = 0; i < wh.m_n; i++)
     {
      if(wh.m_walls[i].price <= 0.0)
         continue;
      if(wh.m_walls[i].type == "Wall" || wh.m_walls[i].type == "MidWall")
        {
         out_lvls[k] = wh.m_walls[i].price;
         k++;
        }
     }
   ArrayResize(out_lvls, k);
   if(k > 1)
      ArraySort(out_lvls);
  }

//+------------------------------------------------------------------+
//| Extrai todos os niveis (incl. GammaFlip) ordenados e dedup/tick  |
//+------------------------------------------------------------------+
void BuildAllLevels(const CMWWallsHistory &wh, double tick, double &out_lvls[])
  {
   double raw[];
   int cap = wh.m_n + ((wh.m_gamma_flip > 0.0) ? 1 : 0);
   ArrayResize(raw, cap);
   int nr = 0;
   for(int i = 0; i < wh.m_n; i++)
     {
      if(wh.m_walls[i].price > 0.0)
         raw[nr++] = wh.m_walls[i].price;
     }
   if(wh.m_gamma_flip > 0.0)
      raw[nr++] = wh.m_gamma_flip;
   ArrayResize(raw, nr);
   if(nr > 1)
      ArraySort(raw);

   ArrayResize(out_lvls, nr);
   int nd = 0;
   for(int i = 0; i < nr; i++)
     {
      if(nd == 0 || MathAbs(raw[i] - out_lvls[nd - 1]) >= tick)
         out_lvls[nd++] = raw[i];
     }
   ArrayResize(out_lvls, nd);
  }

//+------------------------------------------------------------------+
//| WallPierceDir exato (phase5 L63-103 + harness_lab L499-500)      |
//| Inclui GammaFlip com tier 2.0 como no dataset_224d               |
//+------------------------------------------------------------------+
int EvalWallPierceDir10(const CMWWallsHistory &wh, double o, double h, double l, double c, bool is_win)
  {
   double tol = is_win ? 120.0 : 4.5;
   double rng = MathMax(h - l, 1e-6);
   double lw  = (MathMin(o, c) - l) / rng;
   double uw  = (h - MathMax(o, c)) / rng;

   double best_bt = 0.0;
   double best_st = 0.0;

   for(int i = 0; i < wh.m_n; i++)
     {
      double wt = wh.m_walls[i].tier;
      if(wt < 0.5)
         continue;
      double wp = wh.m_walls[i].price;
      if(wp <= 0.0)
         continue;
      if((l < wp && wp <= c) || (MathAbs(l - wp) <= tol && c > o && lw >= 0.45))
        {
         if(wt > best_bt)
            best_bt = wt;
        }
      if((h > wp && wp >= c) || (MathAbs(h - wp) <= tol && c < o && uw >= 0.45))
        {
         if(wt > best_st)
            best_st = wt;
        }
     }

   if(wh.m_gamma_flip > 0.0)
     {
      double wp = wh.m_gamma_flip;
      double wt = 2.0;
      if((l < wp && wp <= c) || (MathAbs(l - wp) <= tol && c > o && lw >= 0.45))
        {
         if(wt > best_bt)
            best_bt = wt;
        }
      if((h > wp && wp >= c) || (MathAbs(h - wp) <= tol && c < o && uw >= 0.45))
        {
         if(wt > best_st)
            best_st = wt;
        }
     }

   int w_dir_05 = 0;
   double w_tier = 0.0;
   if(best_bt > 0.0 && best_st <= 0.0)
     {
      w_dir_05 = 1;
      w_tier   = best_bt;
     }
   else if(best_st > 0.0 && best_bt <= 0.0)
     {
      w_dir_05 = -1;
      w_tier   = best_st;
     }
   else if(best_bt > 0.0 && best_st > 0.0)
     {
      if(best_bt > best_st)
        {
         w_dir_05 = 1;
         w_tier   = best_bt;
        }
      else if(best_st > best_bt)
        {
         w_dir_05 = -1;
         w_tier   = best_st;
        }
     }

   return (w_dir_05 != 0 && w_tier >= 1.0) ? w_dir_05 : 0;
  }

//+------------------------------------------------------------------+
//| ZigZag causal 1.2*ATR14 (modulo.py L88-127)                      |
//+------------------------------------------------------------------+
int ComputeZigZag(const SMWBarState &bars[], int nb, double r_atr, double zz_floor, SZZPivot &pivs[])
  {
   ArrayResize(pivs, 0);
   if(nb < 3)
      return 0;

   int    peak_i   = 0;
   double peak     = bars[0].high;
   int    trough_i = 0;
   double trough   = bars[0].low;
   int    dir      = 0;
   int    np       = 0;

   ArrayResize(pivs, nb);
   for(int i = 1; i < nb; i++)
     {
      double R = MathMax(r_atr * bars[i].atr14, zz_floor);
      double h = bars[i].high;
      double l = bars[i].low;

      if(dir == 0)
        {
         if(h > peak)   { peak   = h; peak_i   = i; }
         if(l < trough) { trough = l; trough_i = i; }
         if(peak - trough >= R)
           {
            if(peak_i > trough_i)
              {
               pivs[np].idx  = trough_i;
               pivs[np].side = 1;
               pivs[np].px   = trough;
               pivs[np].conf = i;
               np++;
               dir = 1;
              }
            else if(trough_i > peak_i)
              {
               pivs[np].idx  = peak_i;
               pivs[np].side = -1;
               pivs[np].px   = peak;
               pivs[np].conf = i;
               np++;
               dir = -1;
              }
           }
         continue;
        }

      if(dir == 1)
        {
         if(h >= peak) { peak = h; peak_i = i; }
         if(l <= peak - R)
           {
            pivs[np].idx  = peak_i;
            pivs[np].side = -1;
            pivs[np].px   = peak;
            pivs[np].conf = i;
            np++;
            dir      = -1;
            trough   = l;
            trough_i = i;
           }
        }
      else
        {
         if(l <= trough) { trough = l; trough_i = i; }
         if(h >= trough + R)
           {
            pivs[np].idx  = trough_i;
            pivs[np].side = 1;
            pivs[np].px   = trough;
            pivs[np].conf = i;
            np++;
            dir    = 1;
            peak   = h;
            peak_i = i;
           }
        }
     }

   ArrayResize(pivs, np);
   return np;
  }

//+------------------------------------------------------------------+
//| Anchors revisao (a)+(b) + eligible("common") (modulo.py L159-211)|
//+------------------------------------------------------------------+
bool IsAnchorEligibleCommon(const SMWBarState &bars[], int j, int d,
                            const double &div_levels[], bool is_win)
  {
   double zone       = is_win ? 150.0 : 3.5;
   double pierce_max = is_win ? 220.0 : 6.0;
   double day_tol    = is_win ? 30.0  : 1.0;

   double px = (d == 1) ? bars[j].low : bars[j].high;
   double cj = bars[j].close;
   int    nl = ArraySize(div_levels);

   // Checa C1 ou C2 em ("Wall", "MidWall")
   if(d == 1)
     {
      double c2_hi = MathMin(cj, px + pierce_max);
      for(int i = 0; i < nl; i++)
        {
         double w = div_levels[i];
         if(cj < w && w <= px + pierce_max)
            return true; // C1
         if(px - zone <= w && w <= c2_hi)
            return true; // C2
        }
     }
   else
     {
      double c2_lo = MathMax(cj, px - pierce_max);
      for(int i = 0; i < nl; i++)
        {
         double w = div_levels[i];
         if(px - pierce_max <= w && w < cj)
            return true; // C1
         if(c2_lo <= w && w <= px + zone)
            return true; // C2
        }
     }

   // Checa ancora EXTREMO DO DIA (day_start = 09:30 = 570, j >= 2, bars[:j-1] = 0..j-2)
   if(bars[j].tmin >= 570 && j >= 2)
     {
      if(d == 1)
        {
         double e = bars[0].low;
         for(int i = 1; i < j - 1; i++)
            if(bars[i].low < e) e = bars[i].low;
         if(px <= e + day_tol)
            return true;
        }
      else
        {
         double e = bars[0].high;
         for(int i = 1; i < j - 1; i++)
            if(bars[i].high > e) e = bars[i].high;
         if(px >= e - day_tol)
            return true;
        }
     }

   return false;
  }

//+------------------------------------------------------------------+
//| Insere item no pool mantendo ordem crescente por idx             |
//+------------------------------------------------------------------+
void PoolInsertSorted(SPoolItem &pool[], int &cnt, int idx, double px)
  {
   if(cnt >= ArraySize(pool))
      ArrayResize(pool, cnt + 32);
   int pos = cnt;
   while(pos > 0 && pool[pos - 1].idx > idx)
     {
      pool[pos] = pool[pos - 1];
      pos--;
     }
   pool[pos].idx = idx;
   pool[pos].px  = px;
   cnt++;
  }

//+------------------------------------------------------------------+
//| Motor Divergencia v3.2 V32_PROD (modulo.py L484-568)             |
//| Avalia causalmente 0..nb-1 e retorna d_set para bi = nb - 1      |
//+------------------------------------------------------------------+
void EvalDivV32OnCurrentBar(const SMWBarState &bars[], int nb,
                            const double &div_levels[], bool is_win,
                            bool &out_div_buy, bool &out_div_sell)
  {
   out_div_buy  = false;
   out_div_sell = false;
   if(nb < 3)
      return;

   double r_atr    = 1.2;
   double k_v31    = 0.15;
   int    min_gap  = 2;
   int    max_gap  = 48;
   double zz_floor = is_win ? 80.0 : 2.5;
   double tol      = is_win ? 60.0 : 2.0;

   SZZPivot pivs[];
   int np = ComputeZigZag(bars, nb, r_atr, zz_floor, pivs);
   if(np <= 0)
      return;

   bool seen_b[], seen_s[], tried_b[], tried_s[];
   ArrayResize(seen_b,  nb); ArrayInitialize(seen_b,  false);
   ArrayResize(seen_s,  nb); ArrayInitialize(seen_s,  false);
   ArrayResize(tried_b, nb); ArrayInitialize(tried_b, false);
   ArrayResize(tried_s, nb); ArrayInitialize(tried_s, false);

   SPoolItem pool_b[], pool_s[];
   int nb_pool = 0, ns_pool = 0;

   bool   has_last_b = false, has_last_s = false;
   double last_px_b  = 0.0,   last_px_s  = 0.0;
   int    last_k_b   = -1,    last_k_s   = -1;

   int target_bi = nb - 1;

   for(int p = 0; p < np; p++)
     {
      int    conf = pivs[p].conf;
      int    j    = pivs[p].idx;
      int    d    = pivs[p].side;
      double px2  = (d == 1) ? bars[j].low : bars[j].high;

      bool already_tried = (d == 1) ? tried_b[j] : tried_s[j];
      if(!already_tried)
        {
         if(d == 1) tried_b[j] = true;
         else       tried_s[j] = true;

         if(IsAnchorEligibleCommon(bars, j, d, div_levels, is_win))
           {
            double thr = k_v31 * CalcAbsWaveMedian(bars, conf);
            double w2  = bars[j].wave;

            bool   f1_found = false;
            int    f1_k     = -1;
            double f1_w     = 0.0;

            int pcnt = (d == 1) ? nb_pool : ns_pool;
            for(int m = 0; m < pcnt; m++)
              {
               int    k  = (d == 1) ? pool_b[m].idx : pool_s[m].idx;
               double pk = (d == 1) ? pool_b[m].px  : pool_s[m].px;
               int    gap = j - k;
               if(gap > max_gap || gap < min_gap)
                  continue;
               if(d == 1) { if(!(px2 <= pk + tol)) continue; }
               else       { if(!(px2 >= pk - tol)) continue; }

               double w1 = bars[k].wave; // f1 == "flow"
               if(!((double)d * (w2 - w1) > thr))
                  continue;

               if(!f1_found || (d == 1 ? (w1 < f1_w) : (w1 > f1_w)))
                 {
                  f1_found = true;
                  f1_k     = k;
                  f1_w     = w1;
                 }
              }

            bool ok = f1_found;
            if(ok)
              {
               if(d == 1 && has_last_b)
                 {
                  bool   same = (f1_k == last_k_b);
                  double t_   = same ? 0.0 : tol;
                  ok = (px2 < last_px_b + t_);
                 }
               else if(d == -1 && has_last_s)
                 {
                  bool   same = (f1_k == last_k_s);
                  double t_   = same ? 0.0 : tol;
                  ok = (px2 > last_px_s - t_);
                 }
              }

            if(ok)
              {
               if(d == 1)
                 {
                  last_px_b  = has_last_b ? MathMin(last_px_b, px2) : px2;
                  last_k_b   = f1_k;
                  has_last_b = true;
                 }
               else
                 {
                  last_px_s  = has_last_s ? MathMax(last_px_s, px2) : px2;
                  last_k_s   = f1_k;
                  has_last_s = true;
                 }

               if(conf == target_bi)
                 {
                  if(d == 1) out_div_buy  = true;
                  else       out_div_sell = true;
                 }
              }
           }
        }

      if(d == 1 && !seen_b[j])
        {
         seen_b[j] = true;
         PoolInsertSorted(pool_b, nb_pool, j, px2);
        }
      else if(d == -1 && !seen_s[j])
        {
         seen_s[j] = true;
         PoolInsertSorted(pool_s, ns_pool, j, px2);
        }
     }
  }

//+------------------------------------------------------------------+
//| nearest_wall_side exato (phase0_audit_and_build.py L59-76)       |
//+------------------------------------------------------------------+
void PairBarTouchTiers(const CMWWallsHistory &pw, double h, double l, double c,
                       bool pair_is_win, double &res_t, double &sup_t)
  {
   double tol = pair_is_win ? 120.0 : 4.5;
   res_t = 0.0;
   sup_t = 0.0;

   for(int i = 0; i < pw.m_n; i++)
     {
      double wp = pw.m_walls[i].price;
      double wt = pw.m_walls[i].tier;
      if(wp <= 0.0 || wt <= 0.0)
         continue;
      if(MathAbs(h - wp) <= tol || (l < wp && h >= wp - tol * 0.5 && c <= wp + tol * 0.5))
        {
         if(wt > res_t) res_t = wt;
        }
      if(MathAbs(l - wp) <= tol || (h > wp && l <= wp + tol * 0.5 && c >= wp - tol * 0.5))
        {
         if(wt > sup_t) sup_t = wt;
        }
     }

   if(pw.m_gamma_flip > 0.0)
     {
      double wp = pw.m_gamma_flip;
      double wt = 2.0;
      if(MathAbs(h - wp) <= tol || (l < wp && h >= wp - tol * 0.5 && c <= wp + tol * 0.5))
        {
         if(wt > res_t) res_t = wt;
        }
      if(MathAbs(l - wp) <= tol || (h > wp && l <= wp + tol * 0.5 && c >= wp - tol * 0.5))
        {
         if(wt > sup_t) sup_t = wt;
        }
     }
  }

//+------------------------------------------------------------------+
//| Convergencia WIN x WDO (pair_wall_stats, phase1 L41-65)          |
//| Verifica ultimas pair_lb barras fechadas do par (oi-6..oi)       |
//+------------------------------------------------------------------+
double PairOppWallTier(datetime b1_time, string b1_date, int d)
  {
   int want = MathMax(1, InpPairLookback + 1);
   MqlRates pr[];
   int np = CopyRates(g_pair_symbol, PERIOD_M5, b1_time, want, pr);
   if(np <= 0)
      return 0.0;
   // Garante alinhamento causal estrito (sem barras futuras nem dados obsoletos)
   if(pr[np - 1].time > b1_time || (b1_time - pr[np - 1].time) > 300)
      return 0.0;

   bool pair_is_win = !InpIsWin;
   double opp_t = 0.0;
   for(int k = 0; k < np; k++)
     {
      if(pr[k].time > b1_time)
         continue;
      if(MW_DateStr(pr[k].time) != b1_date)
         continue;
      double rt = 0.0, st = 0.0;
      PairBarTouchTiers(g_pair_walls, pr[k].high, pr[k].low, pr[k].close, pair_is_win, rt, st);
      double ot = (d == 1) ? rt : st;
      if(ot > opp_t)
         opp_t = ot;
     }
   return opp_t;
  }

//+------------------------------------------------------------------+
//| TP_NEXT_ANY_F15 exato (phase7 L179-198, inclui GammaFlip)        |
//+------------------------------------------------------------------+
double CalcNextLevelTP_All(const double &lvls_all[], double entry, int d,
                           double fbuf, double atr, double sl_dist,
                           double min_r, double cap_r, double tick)
  {
   int n = ArraySize(lvls_all);
   if(d == 1)
     {
      for(int i = 0; i < n; i++)
        {
         if(lvls_all[i] <= entry)
            continue;
         double cand = MW_RoundTick(lvls_all[i] - fbuf * atr, tick);
         double dist = cand - entry;
         if(dist >= min_r * sl_dist && dist <= 3.0 * sl_dist)
            return cand;
        }
     }
   else
     {
      for(int i = n - 1; i >= 0; i--)
        {
         if(lvls_all[i] >= entry)
            continue;
         double cand = MW_RoundTick(lvls_all[i] + fbuf * atr, tick);
         double dist = entry - cand;
         if(dist >= min_r * sl_dist && dist <= 3.0 * sl_dist)
            return cand;
        }
     }
   return MW_RoundTick(entry + (double)d * cap_r * sl_dist, tick);
  }

//+------------------------------------------------------------------+
//| OnInit                                                           |
//+------------------------------------------------------------------+
int OnInit()
  {
   g_tick = InpIsWin ? 5.0 : 0.5;
   g_pair_symbol = InpPairSymbol;
   if(!MQLInfoInteger(MQL_TESTER) && MW_IsIndividualWdoContract(g_pair_symbol))
     {
      SymbolSelect(g_pair_symbol, true);
      datetime now_t = TimeCurrent();
      datetime exp_t = (datetime)SymbolInfoInteger(g_pair_symbol, SYMBOL_EXPIRATION_TIME);
      datetime ref_t = (TimeLocal() >= D'2025.01.01') ? TimeLocal() : now_t;
      string active_wdo = MW_GetActiveB3WdoSymbol(ref_t);
      bool expired = (exp_t > 0 && now_t > 0 && now_t >= exp_t);
      int pair_ym   = WdoContractYM(g_pair_symbol);
      int active_ym = WdoContractYM(active_wdo);
      if(active_wdo != "" && active_wdo != g_pair_symbol && (expired || (active_ym > pair_ym)))
        {
         PrintFormat("[MW_PAINEL] Rolagem automatica do par: %s -> %s", g_pair_symbol, active_wdo);
         g_pair_symbol = active_wdo;
        }
     }

   if(!g_flow.Load(InpIsWin))
      PrintFormat("[MW_PAINEL] Aviso: fluxo historico indisponivel (fallback ativo).");
   if(!g_walls.Init(InpIsWin))
      PrintFormat("[MW_PAINEL] Aviso: walls do ativo principal indisponiveis.");
   if(!g_pair_walls.Init(!InpIsWin))
      PrintFormat("[MW_PAINEL] Aviso: walls do ativo par (%s) indisponiveis.", g_pair_symbol);

   g_eng.Init(InpIsWin);
   g_exec.Init(InpMagicNumber, g_tick);
   if(StringLen(g_pair_symbol) > 0)
      SymbolSelect(g_pair_symbol, true);

   g_last_bar_time = 0;
   g_busy_bar_time = 0;
   if(!MQLInfoInteger(MQL_TESTER)) { g_eng.ReplayTodayClosedBars(_Symbol, g_flow, true); if(g_eng.m_nb > 0) g_last_bar_time = g_eng.m_bars[g_eng.m_nb - 1].bar_time; }
   return(INIT_SUCCEEDED);
  }

//+------------------------------------------------------------------+
//| OnDeinit                                                         |
//+------------------------------------------------------------------+
void OnDeinit(const int reason)
  {
  }

//+------------------------------------------------------------------+
//| OnTick                                                           |
//+------------------------------------------------------------------+
void OnTick()
  {
   datetime now_t = TimeCurrent();
   int now_min = MW_TimeMin(now_t);

   // Encerramento EOD as 17:30
   if(now_min >= InpEodCloseMin)
      g_exec.CloseAll();

   datetime cur_bar_time = iTime(_Symbol, PERIOD_M5, 0);
   if(cur_bar_time <= 0)
      return;

   int pos_dir = 0;
   double pos_ent = 0.0, pos_sl = 0.0, pos_tp = 0.0;
   ulong pos_tk = 0;
   bool in_pos = g_exec.HasPosition(pos_dir, pos_ent, pos_sl, pos_tp, pos_tk);
   if(in_pos)
      g_busy_bar_time = cur_bar_time;

   if(g_last_bar_time == 0)
     {
      g_last_bar_time = cur_bar_time;
      return;
     }

   // Avalia estritamente na abertura de nova barra M5
   if(cur_bar_time == g_last_bar_time)
      return;
   g_last_bar_time = cur_bar_time;

   // Le barra M5 recem-fechada b1 (shift = 1)
   MqlRates r1[];
   if(CopyRates(_Symbol, PERIOD_M5, 1, 1, r1) < 1)
      return;
   MqlRates b1 = r1[0];
   string b1_date  = MW_DateStr(b1.time);
   string cur_date = MW_DateStr(cur_bar_time);

   g_walls.LoadDate(b1_date);
   g_pair_walls.LoadDate(b1_date);

   // Atualiza motor causal em TODA barra fechada (mesmo com posicao aberta)
   g_eng.OnClosedBar(_Symbol, b1, g_flow);

   // Regras de elegibilidade para nova entrada
   if(b1_date != cur_date)
      return;
   if(now_min >= InpEodCloseMin)
      return;
   if(in_pos || g_busy_bar_time == b1.time)
      return;
   if(g_eng.m_nb <= 0 || g_walls.m_n <= 0)
      return;

   SMWBarState st = g_eng.m_bars[g_eng.m_nb - 1];
   if(st.tmin < InpMinEntryMin || st.tmin > InpMaxEntryMin)
      return;
   if(st.atr14 <= 0.0)
      return;

   // Sinais primarios: WallPierce(min_tier=1.0) OU Divergencia v3.2
   int w_dir_10 = EvalWallPierceDir10(g_walls, st.open, st.high, st.low, st.close, InpIsWin);

   double div_levels[];
   BuildDivLevels(g_walls, div_levels);
   bool div_buy = false, div_sell = false;
   EvalDivV32OnCurrentBar(g_eng.m_bars, g_eng.m_nb, div_levels, InpIsWin, div_buy, div_sell);

   int valid_dirs[2];
   int n_valid = 0;

   for(int idx_d = 0; idx_d < 2; idx_d++)
     {
      int d = (idx_d == 0) ? 1 : -1;
      bool prim_ok = (w_dir_10 == d) || ((d == 1) ? div_buy : div_sell);
      if(!prim_ok)
         continue;

      // Filtro 1: Convergencia WIN x WDO (Wall oposta tier >= 2.0 nas ultimas 6 barras do par)
      double opp_t = PairOppWallTier(b1.time, b1_date, d);
      if(opp_t < InpPairMinTier)
         continue;

      // Filtro 2: Delta Contra / Absorcao (d * delta < 0)
      if((double)d * st.delta >= 0.0)
         continue;

      // Filtro 3: Afastamento VWAP >= 0.8 ATR a favor
      if((st.vwap - st.close) * (double)d < InpVwapMinAtr * st.atr14)
         continue;

      valid_dirs[n_valid++] = d;
     }

   // Direcao unica
   if(n_valid != 1)
      return;

   int d = valid_dirs[0];

   // Preco de entrada a mercado na abertura da nova barra
   double entry = (d == 1) ? SymbolInfoDouble(_Symbol, SYMBOL_ASK) : SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(entry <= 0.0)
      entry = iOpen(_Symbol, PERIOD_M5, 0);
   if(entry <= 0.0)
      return;

   // SL_ATR10
   double min_stop = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point + g_tick;
   double sl_dist  = MathMax(MW_RoundTick(1.0 * st.atr14, g_tick), MathMax(g_tick, min_stop));
   double sl_px    = MW_RoundTick(entry - (double)d * sl_dist, g_tick);

   // TP_NEXT_ANY_F15 (proxima Wall/MidWall com buffer 0.15 ATR, min_r=0.8, max_r=3.0, fallback 2.5R)
   double lvls_all[];
   BuildAllLevels(g_walls, g_tick, lvls_all);
   double tp_px = CalcNextLevelTP_All(lvls_all, entry, d, 0.15, st.atr14, sl_dist, 0.8, 2.5, g_tick);

   string cmt = StringFormat("PAINEL_%s_%s", (InpIsWin ? "WIN" : "WDO"), (d == 1 ? "BUY" : "SELL"));
   if(g_exec.OpenMarket(d, InpLots, sl_px, tp_px, cmt))
      g_busy_bar_time = cur_bar_time;
  }
//+------------------------------------------------------------------+
