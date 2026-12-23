//+------------------------------------------------------------------+
//|                            MagicWalls_L3_AdaptiveLimit_WIN.mq5   |
//|     Magic Walls - L3 Adaptive Limit WIN (Validado Causal 2026)   |
//|     Vol Normal: Limit W2/W3 (1:1 adapt_thr, max 2 SL/dia)        |
//|     Alta Vol  : Limit W2 estendida (ext_shift, 0.5x, max 1 SL)   |
//|     v1.20     : Ancora Fech. D-1 (c/ trava rolagem) + Dupla OCO  |
//+------------------------------------------------------------------+
#property copyright "Magic Walls"
#property description "L3_LIMIT_DEEP_HV_W23 WIN v1.20: Ancora D-1 + Dupla Pendente OCO (Buy+Sell Limit) + Recarga & Recovery."
#property version   "1.20"
#property strict

#include <Trade\Trade.mqh>
#include <MagicWalls_SafetyGuard.mqh>

enum ENUM_HV_LOT_MODE
  {
   HV_HALF_MIN1 = 0, // Reduz 50% em Alta Vol (minimo 1 contrato)
   HV_SKIP_IF_1 = 1  // Se InpBaseLots < 2, pula dias de Alta Vol
  };

input group "=== CONFIGURACAO PRINCIPAL L3 WIN ==="
input ulong            InpMagicNumber      = 88017;       // Magic Number Dedicado (88017)
input double           InpBaseLots         = 1.0;         // Lote Base (Volatilidade Normal)
input ENUM_HV_LOT_MODE InpHighVolLotMode   = HV_HALF_MIN1;// Comportamento do Lote em Alta Vol (0.5x)
input double           InpApproachBufPts   = 100.0;       // Distancia Minima de Aproximacao (pts)
input double           InpSwitchHystPts    = 150.0;       // Histerese Minima p/ Trocar Alvo no Mesmo Lado (pts)
input int              InpSwitchCooldownS  = 15;          // Cooldown Minimo entre Trocas no Mesmo Lado (seg, Live)
input int              InpMaxHoldMinutes   = 60;          // Timeout Maximo da Operacao (minutos)
input int              InpMaxSlNormal      = 2;           // Maximo de Stops no Dia (Vol Normal)
input int              InpMaxSlHighVol     = 1;           // Maximo de Stops no Dia (Alta Vol)
input double           InpMaxDailyLoss     = 600.0;       // Perda Maxima Diaria Individual (R$)

input group "=== JANELA DE HORARIOS (BRT) ==="
input string           InpEntryStartHHMM   = "09:15";     // Inicio Novas Entradas
input string           InpEntryEndHHMM     = "16:30";     // Limite Novas Entradas
input string           InpFlatHHMM         = "17:20";     // Zeragem Obrigatoria EOD

input group "=== VISUAL & MONITOR ==="
input bool             InpDrawLevels       = true;        // Desenhar Niveis W2/W3 no Grafico
input bool             InpShowHud          = false;       // Mostrar Resumo no Canto (Comment)

struct SHistWallItem
  {
   int    date_key;
   double price;
   int    width;
  };

struct SHistAdaptItem
  {
   int    date_key;
   double range_20d_pts;
   double adapt_thr_pts;
   double half_width_pts;
   bool   high_vol;
   double ext_shift_pts;
   double w23_20t_pct;
   double w1_20t_pct;
  };

struct SDayWallState
  {
   double raw_price;
   double entry_px;
   int    width;
   int    side;   // 0=nao armado, +1=veio de cima (BUY LIMIT), -1=veio de baixo (SELL LIMIT)
   bool   used;
  };

CTrade                 g_trade;
CMagicWallsSafetyGuard g_guard;

SHistWallItem          g_hist_walls[];
SHistAdaptItem         g_hist_adapt[];
SDayWallState          g_walls[];

int                    g_day_key              = 0;
datetime               g_day_open_time        = 0;
double                 g_anchor_px            = 0.0;
bool                   g_anchor_is_d1         = false;
bool                   g_levels_ready         = false;
bool                   g_walls_loaded_today   = false;
bool                   g_loaded_exact_today   = false;
datetime               g_last_live_reload     = 0;
datetime               g_last_m1_bar_time     = 0;

double                 g_adapt_thr_pts        = 310.0;
double                 g_range_20d_pts        = 2600.0;
bool                   g_high_vol_mode        = false;
double                 g_ext_shift_pts        = 180.0;
double                 g_w23_20t_pct          = 60.0;

int                    g_sl_day_cnt           = 0;
double                 g_day_pnl_brl          = 0.0;
int                    g_armed_buy_idx        = -1;
int                    g_armed_sell_idx       = -1;
int                    g_active_wall_idx      = -1;
double                 g_last_sl_px           = 0.0;
datetime               g_last_switch_buy_t    = 0;
datetime               g_last_switch_sell_t   = 0;

//--- Auxiliares de Data, Hora e Tick
int ParseIsoDateKey(const string s)
  {
   if(StringLen(s) < 10)
      return 0;
   int y = (int)StringToInteger(StringSubstr(s, 0, 4));
   int m = (int)StringToInteger(StringSubstr(s, 5, 2));
   int d = (int)StringToInteger(StringSubstr(s, 8, 2));
   if(y < 2000 || m < 1 || m > 12 || d < 1 || d > 31)
      return 0;
   return y * 10000 + m * 100 + d;
  }

int TimeToDateKey(const datetime t)
  {
   MqlDateTime dt;
   TimeToStruct(t, dt);
   return dt.year * 10000 + dt.mon * 100 + dt.day;
  }

int ParseHHMMMinutes(const string hhmm)
  {
   if(StringLen(hhmm) < 5)
      return -1;
   int h = (int)StringToInteger(StringSubstr(hhmm, 0, 2));
   int m = (int)StringToInteger(StringSubstr(hhmm, 3, 2));
   return h * 60 + m;
  }

double GetTickSize()
  {
   double tk = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tk <= 0.0)
      tk = 5.0;
   return tk;
  }

double RoundToTick(const double px)
  {
   double tk = GetTickSize();
   return NormalizeDouble(MathRound(px / tk) * tk, _Digits);
  }

double ClampVal(const double v, const double lo, const double hi)
  {
   return MathMax(lo, MathMin(hi, v));
  }

ENUM_ORDER_TYPE_TIME GetValidOrderTimeType()
  {
   long flags = SymbolInfoInteger(_Symbol, SYMBOL_EXPIRATION_MODE);
   if((flags & SYMBOL_EXPIRATION_DAY) != 0)
      return ORDER_TIME_DAY;
   if((flags & SYMBOL_EXPIRATION_GTC) != 0)
      return ORDER_TIME_GTC;
   return ORDER_TIME_DAY;
  }

double ComputeWallsMedian()
  {
   int nw = ArraySize(g_walls);
   if(nw <= 0)
      return 0.0;
   double arr[];
   ArrayResize(arr, nw);
   for(int i = 0; i < nw; i++)
      arr[i] = g_walls[i].raw_price;
   ArraySort(arr);
   return arr[nw / 2];
  }

//--- Carga de CSVs de Historico em Memoria (OnInit)
void PreloadWallsHistoryCsv()
  {
   ArrayResize(g_hist_walls, 0);
   int h = FileOpen("magicwalls_gex_win_history.csv", FILE_READ | FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(h == INVALID_HANDLE)
      return;
   while(!FileIsEnding(h))
     {
      string ln = FileReadString(h);
      if(StringLen(ln) < 10 || StringFind(ln, "session_date") >= 0)
         continue;
      string p[];
      int c = StringSplit(ln, ';', p);
      if(c < 4)
         continue;
      if(p[1] != "Wall")
         continue;
      int wd = (int)StringToInteger(p[3]);
      if(wd < 2)
         continue;
      int dk = ParseIsoDateKey(p[0]);
      double px = StringToDouble(p[2]);
      if(dk <= 0 || px <= 0.0)
         continue;
      int n = ArraySize(g_hist_walls);
      ArrayResize(g_hist_walls, n + 1, 256);
      g_hist_walls[n].date_key = dk;
      g_hist_walls[n].price    = px;
      g_hist_walls[n].width    = wd;
     }
   FileClose(h);
  }

void PreloadAdaptiveHistoryCsv()
  {
   ArrayResize(g_hist_adapt, 0);
   int h = FileOpen("magicwalls_adaptive_win_history.csv", FILE_READ | FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(h == INVALID_HANDLE)
      return;
   while(!FileIsEnding(h))
     {
      string ln = FileReadString(h);
      if(StringLen(ln) < 10 || StringFind(ln, "session_date") >= 0)
         continue;
      string p[];
      int c = StringSplit(ln, ';', p);
      if(c < 8)
         continue;
      int dk = ParseIsoDateKey(p[0]);
      if(dk <= 0)
         continue;
      int n = ArraySize(g_hist_adapt);
      ArrayResize(g_hist_adapt, n + 1, 64);
      g_hist_adapt[n].date_key       = dk;
      g_hist_adapt[n].range_20d_pts  = StringToDouble(p[1]);
      g_hist_adapt[n].adapt_thr_pts  = StringToDouble(p[2]);
      g_hist_adapt[n].half_width_pts = StringToDouble(p[3]);
      g_hist_adapt[n].high_vol       = (StringToInteger(p[4]) != 0);
      g_hist_adapt[n].ext_shift_pts  = StringToDouble(p[5]);
      g_hist_adapt[n].w23_20t_pct    = StringToDouble(p[6]);
      g_hist_adapt[n].w1_20t_pct     = StringToDouble(p[7]);
     }
   FileClose(h);
  }

bool LoadDayWallsFromDailyCsv(const int target_dk)
  {
   int h = FileOpen("magicwalls_gex_win_daily.csv", FILE_READ | FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(h == INVALID_HANDLE)
      return false;
   ArrayResize(g_walls, 0);
   bool matched_date = false;
   while(!FileIsEnding(h))
     {
      string ln = FileReadString(h);
      if(StringLen(ln) < 10 || StringFind(ln, "session_date") >= 0)
         continue;
      string p[];
      int c = StringSplit(ln, ';', p);
      if(c < 5)
         continue;
      int dk = ParseIsoDateKey(p[0]);
      if(dk != target_dk)
         continue;
      matched_date = true;
      if(p[2] != "Wall")
         continue;
      int wd = (int)StringToInteger(p[4]);
      if(wd < 2)
         continue;
      double px = StringToDouble(p[3]);
      if(px <= 0.0)
         continue;
      int n = ArraySize(g_walls);
      ArrayResize(g_walls, n + 1, 16);
      g_walls[n].raw_price = px;
      g_walls[n].entry_px  = RoundToTick(px);
      g_walls[n].width     = wd;
      g_walls[n].side      = 0;
      g_walls[n].used      = false;
     }
   FileClose(h);
   return matched_date;
  }

bool LoadDayWallsFromHistoryCache(const int target_dk, const bool exact_only)
  {
   ArrayResize(g_walls, 0);
   int best_dk = 0;
   int total = ArraySize(g_hist_walls);
   for(int i = 0; i < total; i++)
     {
      int dk = g_hist_walls[i].date_key;
      if(exact_only)
        {
         if(dk == target_dk)
            best_dk = dk;
        }
      else if(dk <= target_dk && dk > best_dk)
        {
         best_dk = dk;
        }
     }
   if(best_dk == 0)
      return false;
   for(int i = 0; i < total; i++)
     {
      if(g_hist_walls[i].date_key != best_dk)
         continue;
      int n = ArraySize(g_walls);
      ArrayResize(g_walls, n + 1, 16);
      g_walls[n].raw_price = g_hist_walls[i].price;
      g_walls[n].entry_px  = RoundToTick(g_hist_walls[i].price);
      g_walls[n].width     = g_hist_walls[i].width;
      g_walls[n].side      = 0;
      g_walls[n].used      = false;
     }
   return (best_dk == target_dk);
  }

bool LoadDayAdaptiveFromDailyCsv(const int target_dk, const bool allow_older)
  {
   int h = FileOpen("magicwalls_adaptive_win_daily.csv", FILE_READ | FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(h == INVALID_HANDLE)
      return false;
   bool ok = false;
   while(!FileIsEnding(h))
     {
      string ln = FileReadString(h);
      if(StringLen(ln) < 10 || StringFind(ln, "session_date") >= 0)
         continue;
      string p[];
      int c = StringSplit(ln, ';', p);
      if(c < 8)
         continue;
      int dk = ParseIsoDateKey(p[0]);
      if(dk == target_dk || (allow_older && dk > 0 && dk <= target_dk))
        {
         g_range_20d_pts = StringToDouble(p[1]);
         g_adapt_thr_pts = MathMax(200.0, RoundToTick(StringToDouble(p[2])));
         g_high_vol_mode = (StringToInteger(p[4]) != 0);
         g_ext_shift_pts = RoundToTick(StringToDouble(p[5]));
         g_w23_20t_pct   = StringToDouble(p[6]);
         ok = true;
         break;
        }
     }
   FileClose(h);
   return ok;
  }

void ComputeNativeD1AdaptiveFallback()
  {
   double sum_r = 0.0, sum_pct = 0.0;
   int cnt = 0;
   for(int s = 1; s <= 20; s++)
     {
      double dhi = iHigh(_Symbol, PERIOD_D1, s);
      double dlo = iLow(_Symbol, PERIOD_D1, s);
      double dop = iOpen(_Symbol, PERIOD_D1, s);
      if(dhi > 0.0 && dlo > 0.0 && dop > 0.0 && dhi >= dlo)
        {
         double rng = dhi - dlo;
         sum_r += rng;
         sum_pct += (rng / dop) * 100.0;
         cnt++;
        }
     }
   if(cnt >= 5)
     {
      g_range_20d_pts = sum_r / cnt;
      double r_pct = sum_pct / cnt;
      g_adapt_thr_pts = MathMax(200.0, RoundToTick(0.12 * g_range_20d_pts));
      g_high_vol_mode = (r_pct >= 2.00);
      double ext_b = MathMin(450.0, RoundToTick(0.14 * g_range_20d_pts));
      g_ext_shift_pts = RoundToTick(0.5 * ext_b);
     }
   else
     {
      g_range_20d_pts = 2600.0;
      g_adapt_thr_pts = 310.0;
      g_high_vol_mode = false;
      g_ext_shift_pts = 180.0;
     }
  }

bool LoadDayAdaptiveParams(const int target_dk, const bool is_tester)
  {
   if(!is_tester)
     {
      if(LoadDayAdaptiveFromDailyCsv(target_dk, false))
         return true;
     }
   // Busca em g_hist_adapt (exata no Tester, <= target_dk em Live)
   int best_idx = -1;
   int best_dk  = 0;
   int n = ArraySize(g_hist_adapt);
   for(int i = 0; i < n; i++)
     {
      int dk = g_hist_adapt[i].date_key;
      if(dk == target_dk)
        {
         best_idx = i;
         best_dk = dk;
         break;
        }
      if(!is_tester && dk <= target_dk && dk > best_dk)
        {
         best_dk = dk;
         best_idx = i;
        }
     }
   if(best_idx >= 0)
     {
      g_range_20d_pts = g_hist_adapt[best_idx].range_20d_pts;
      g_adapt_thr_pts = MathMax(200.0, RoundToTick(g_hist_adapt[best_idx].adapt_thr_pts));
      g_high_vol_mode = g_hist_adapt[best_idx].high_vol;
      g_ext_shift_pts = RoundToTick(g_hist_adapt[best_idx].ext_shift_pts);
      g_w23_20t_pct   = g_hist_adapt[best_idx].w23_20t_pct;
      return (best_dk == target_dk);
     }
   if(!is_tester && LoadDayAdaptiveFromDailyCsv(target_dk, true))
      return false;

   ComputeNativeD1AdaptiveFallback();
   return false;
  }

//--- Desenho no Grafico e HUD
void ClearWallDrawings()
  {
   int tot = ObjectsTotal(0, 0, OBJ_HLINE);
   for(int i = tot - 1; i >= 0; i--)
     {
      string nm = ObjectName(0, i, 0, OBJ_HLINE);
      if(StringFind(nm, "MW_L3_W_") == 0)
         ObjectDelete(0, nm);
     }
  }

void DrawDayWallLevels()
  {
   if(!InpDrawLevels || (MQLInfoInteger(MQL_TESTER) && !MQLInfoInteger(MQL_VISUAL_MODE)))
      return;
   ClearWallDrawings();
   int nw = ArraySize(g_walls);
   for(int i = 0; i < nw; i++)
     {
      string nm = StringFormat("MW_L3_W_%d", i);
      bool shifted = (g_high_vol_mode && g_walls[i].width == 2 && MathAbs(g_walls[i].entry_px - g_walls[i].raw_price) > 0.5);
      color clr = (g_walls[i].width >= 3) ? clrDodgerBlue : (shifted ? clrOrange : clrLimeGreen);
      ObjectCreate(0, nm, OBJ_HLINE, 0, 0, g_walls[i].entry_px);
      ObjectSetInteger(0, nm, OBJPROP_COLOR, clr);
      ObjectSetInteger(0, nm, OBJPROP_WIDTH, g_walls[i].width >= 3 ? 2 : 1);
      ObjectSetInteger(0, nm, OBJPROP_STYLE, shifted ? STYLE_DASH : STYLE_SOLID);
      ObjectSetString(0, nm, OBJPROP_TOOLTIP,
                      StringFormat("L3 W%d | Wall=%.0f | Entry=%.0f | Thr=%.0f | Anc=%s",
                                   g_walls[i].width, g_walls[i].raw_price, g_walls[i].entry_px,
                                   g_adapt_thr_pts, (g_anchor_is_d1 ? "D-1" : "Open")));
     }
  }

void RenderHud()
  {
   if(!InpShowHud || (MQLInfoInteger(MQL_TESTER) && !MQLInfoInteger(MQL_VISUAL_MODE)))
      return;
   string hv_str = g_high_vol_mode ? "ALTA VOL (0.5x + W2 Ext)" : "VOL NORMAL (1.0x)";
   string anc_str = g_anchor_is_d1 ? "Fech. D-1" : "Abertura";
   string txt = StringFormat(
      "\n MAGIC WALLS L3 ADAPTIVE LIMIT WIN v1.20 [%I64u]\n"
      " Regime: %s | Ancora (%s): %.0f | Range20d: %.0f | SL/TP: %.0f | ExtW2: %.0f\n"
      " W2/W3: %d (DiaOk=%s) | SL Hoje: %d/%d | PnL Dia: R$ %+.2f\n",
      InpMagicNumber, hv_str, anc_str, g_anchor_px, g_range_20d_pts, g_adapt_thr_pts, g_ext_shift_pts,
      ArraySize(g_walls), (g_walls_loaded_today ? "SIM" : "AGUARD"),
      g_sl_day_cnt, (g_high_vol_mode ? InpMaxSlHighVol : InpMaxSlNormal), g_day_pnl_brl
   );
   Comment(txt);
  }

//--- Gestao de Posicoes e Ordens (Dupla Pendente OCO)
double GetCurrentLots()
  {
   double vol_step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double vol_min  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double vol_max  = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   if(vol_step <= 0.0) vol_step = 1.0;
   if(vol_min <= 0.0)  vol_min  = 1.0;
   if(vol_max <= 0.0)  vol_max  = 100.0;

   double lots = InpBaseLots;
   if(g_high_vol_mode)
     {
      if(InpHighVolLotMode == HV_SKIP_IF_1 && InpBaseLots < 2.0 * vol_min - 1e-6)
         return 0.0;
      lots = MathMax(vol_min, MathFloor((InpBaseLots * 0.5) / vol_step + 1e-6) * vol_step);
     }
   lots = ClampVal(MathRound(lots / vol_step) * vol_step, vol_min, vol_max);
   return NormalizeDouble(lots, 2);
  }

bool GetOpenPosition(ulong &pos_ticket, int &pos_dir, double &pos_open_px, datetime &pos_open_time, double &pos_sl, double &pos_tp, double &pos_profit)
  {
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong tk = PositionGetTicket(i);
      if(tk == 0)
         continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      if((ulong)PositionGetInteger(POSITION_MAGIC) != InpMagicNumber)
         continue;
      pos_ticket    = tk;
      long pt       = PositionGetInteger(POSITION_TYPE);
      pos_dir       = (pt == POSITION_TYPE_BUY) ? 1 : -1;
      pos_open_px   = PositionGetDouble(POSITION_PRICE_OPEN);
      pos_open_time = (datetime)PositionGetInteger(POSITION_TIME);
      pos_sl        = PositionGetDouble(POSITION_SL);
      pos_tp        = PositionGetDouble(POSITION_TP);
      pos_profit    = PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP);
      return true;
     }
   return false;
  }

bool IsPendingLimitOrStop(const long otype)
  {
   return (otype == ORDER_TYPE_BUY_LIMIT || otype == ORDER_TYPE_SELL_LIMIT ||
           otype == ORDER_TYPE_BUY_STOP  || otype == ORDER_TYPE_SELL_STOP  ||
           otype == ORDER_TYPE_BUY_STOP_LIMIT || otype == ORDER_TYPE_SELL_STOP_LIMIT);
  }

int PendingDirFromType(const long otype)
  {
   if(otype == ORDER_TYPE_BUY_LIMIT || otype == ORDER_TYPE_BUY_STOP || otype == ORDER_TYPE_BUY_STOP_LIMIT)
      return 1;
   if(otype == ORDER_TYPE_SELL_LIMIT || otype == ORDER_TYPE_SELL_STOP || otype == ORDER_TYPE_SELL_STOP_LIMIT)
      return -1;
   return 0;
  }

void CancelMyPendingsForDir(const int dir_filter)
  {
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong ot = OrderGetTicket(i);
      if(ot == 0)
         continue;
      if(OrderGetString(ORDER_SYMBOL) != _Symbol)
         continue;
      if((ulong)OrderGetInteger(ORDER_MAGIC) != InpMagicNumber)
         continue;
      long otype = OrderGetInteger(ORDER_TYPE);
      if(!IsPendingLimitOrStop(otype))
         continue;
      int odir = PendingDirFromType(otype);
      if(dir_filter != 0 && odir != dir_filter)
         continue;
      g_trade.OrderDelete(ot);
     }
   if(dir_filter == 0 || dir_filter == 1)
      g_armed_buy_idx = -1;
   if(dir_filter == 0 || dir_filter == -1)
      g_armed_sell_idx = -1;
  }

void CancelAllMyPendings()
  {
   CancelMyPendingsForDir(0);
  }

int CountMyPendingsForDir(const int dir_filter, ulong &first_ticket, double &first_px)
  {
   int cnt = 0;
   first_ticket = 0;
   first_px = 0.0;
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong ot = OrderGetTicket(i);
      if(ot == 0)
         continue;
      if(OrderGetString(ORDER_SYMBOL) != _Symbol)
         continue;
      if((ulong)OrderGetInteger(ORDER_MAGIC) != InpMagicNumber)
         continue;
      long otype = OrderGetInteger(ORDER_TYPE);
      if(!IsPendingLimitOrStop(otype))
         continue;
      int odir = PendingDirFromType(otype);
      if(dir_filter != 0 && odir != dir_filter)
         continue;
      cnt++;
      if(first_ticket == 0)
        {
         first_ticket = ot;
         first_px     = OrderGetDouble(ORDER_PRICE_OPEN);
        }
     }
   return cnt;
  }

void EnsurePositionStops(const ulong pos_ticket, const int pos_dir, const double pos_open_px, const double pos_sl, const double pos_tp)
  {
   if(pos_sl > 0.0 && pos_tp > 0.0)
      return;
   double new_sl = (pos_sl > 0.0) ? pos_sl : RoundToTick(pos_open_px - pos_dir * g_adapt_thr_pts);
   double new_tp = (pos_tp > 0.0) ? pos_tp : RoundToTick(pos_open_px + pos_dir * g_adapt_thr_pts);
   g_trade.PositionModify(pos_ticket, new_sl, new_tp);
  }

//--- Troca de Pregao, Ancora D-1 & Recovery
double ResolveDayAnchorPrice(bool &used_d1_close)
  {
   double d1_open = iOpen(_Symbol, PERIOD_D1, 0);
   if(d1_open <= 0.0)
      d1_open = iOpen(_Symbol, PERIOD_M1, 0);
   if(d1_open <= 0.0)
      d1_open = SymbolInfoDouble(_Symbol, SYMBOL_BID);

   double prev_close = 0.0;
   for(int s = 1; s <= 3; s++)
     {
      datetime bt = iTime(_Symbol, PERIOD_D1, s);
      if(bt <= 0)
         continue;
      if(TimeToDateKey(bt) < g_day_key)
        {
         double cl = iClose(_Symbol, PERIOD_D1, s);
         if(cl > 0.0)
           {
            prev_close = cl;
            break;
           }
        }
     }

   double med_w = ComputeWallsMedian();
   bool prev_safe = (prev_close > 0.0)
                 && (d1_open <= 0.0 || MathAbs(prev_close - d1_open) / d1_open <= 0.05)
                 && (med_w   <= 0.0 || MathAbs(prev_close - med_w)   / med_w   <= 0.08);
   used_d1_close = prev_safe;
   return prev_safe ? prev_close : d1_open;
  }

void RebuildTodayStateFromHistory()
  {
   if(MQLInfoInteger(MQL_TESTER))
      return;
   MqlDateTime dt_s;
   TimeToStruct(TimeCurrent(), dt_s);
   dt_s.hour = 0;
   dt_s.min  = 0;
   dt_s.sec  = 0;
   datetime day_start = StructToTime(dt_s);
   if(!HistorySelect(day_start, TimeCurrent()))
      return;

   int restored_in  = 0;
   int restored_out = 0;
   double match_tol = MathMax(100.0, 20.0 * GetTickSize());
   int total = HistoryDealsTotal();

   for(int k = 0; k < total; k++)
     {
      ulong tk = HistoryDealGetTicket(k);
      if(tk == 0)
         continue;
      if((ulong)HistoryDealGetInteger(tk, DEAL_MAGIC) != InpMagicNumber)
         continue;
      if(HistoryDealGetString(tk, DEAL_SYMBOL) != _Symbol)
         continue;

      long   entry  = HistoryDealGetInteger(tk, DEAL_ENTRY);
      double dprice = HistoryDealGetDouble(tk, DEAL_PRICE);

      if(entry == DEAL_ENTRY_IN)
        {
         int best_i = -1;
         double best_d = 1e12;
         int nw = ArraySize(g_walls);
         for(int i = 0; i < nw; i++)
           {
            if(g_walls[i].used)
               continue;
            double dist = MathAbs(g_walls[i].entry_px - dprice);
            if(dist <= match_tol && dist < best_d)
              {
               best_d = dist;
               best_i = i;
              }
           }
         if(best_i >= 0)
            g_walls[best_i].used = true;
         int fdir = (HistoryDealGetInteger(tk, DEAL_TYPE) == DEAL_TYPE_BUY) ? 1 : -1;
         g_last_sl_px = RoundToTick(dprice - fdir * g_adapt_thr_pts);
         restored_in++;
        }
      else if(entry == DEAL_ENTRY_OUT || entry == DEAL_ENTRY_OUT_BY)
        {
         double pnl = HistoryDealGetDouble(tk, DEAL_PROFIT)
                    + HistoryDealGetDouble(tk, DEAL_SWAP)
                    + HistoryDealGetDouble(tk, DEAL_COMMISSION);
         g_day_pnl_brl += pnl;
         long reason = HistoryDealGetInteger(tk, DEAL_REASON);
         if(reason == DEAL_REASON_SL || (pnl < -0.5 && MathAbs(pnl) >= 0.5 * g_adapt_thr_pts * 0.20))
            g_sl_day_cnt++;
         restored_out++;
        }
     }

   if(restored_in > 0 || restored_out > 0)
      PrintFormat("[L3-WIN] Estado restaurado do historico de hoje: %d IN, %d OUT | SL=%d | PnL=R$ %+.2f",
                  restored_in, restored_out, g_sl_day_cnt, g_day_pnl_brl);
  }

bool MaybeAutoRollL3Chart(const datetime ref_t)
  {
   if(MQLInfoInteger(MQL_TESTER))
      return false;
   datetime use_t = (TimeLocal() >= D'2025.01.01') ? TimeLocal() : ref_t;
   string active_win = MW_GetActiveB3WinSymbol(use_t);
   SymbolSelect(active_win, true);
   if(StringFind(_Symbol, "$") >= 0 || (MW_IsIndividualWinContract(_Symbol) && _Symbol != active_win))
     {
      ulong tk = 0, p_tk = 0;
      int dir = 0;
      double op = 0.0, sl = 0.0, tp = 0.0, prof = 0.0, p_px = 0.0;
      datetime tm = 0;
      bool has_pos = GetOpenPosition(tk, dir, op, tm, sl, tp, prof);
      int pend_cnt = CountMyPendingsForDir(0, p_tk, p_px);
      if(!has_pos && pend_cnt == 0 && SymbolInfoInteger(active_win, SYMBOL_EXIST) != 0)
        {
         PrintFormat("[L3-WIN v1.20] Rolagem B3: migrando grafico de %s para %s", _Symbol, active_win);
         ChartSetSymbolPeriod(0, active_win, _Period);
         return true;
        }
     }
   return false;
  }

void StartNewTradingDay(const int today_dk, const datetime now_t)
  {
   CancelAllMyPendings();
   MaybeAutoRollL3Chart(now_t);
   g_day_key            = today_dk;
   g_day_open_time      = now_t;
   g_anchor_px          = 0.0;
   g_anchor_is_d1       = false;
   g_levels_ready       = false;
   g_walls_loaded_today = false;
   g_sl_day_cnt         = 0;
   g_day_pnl_brl        = 0.0;
   g_armed_buy_idx      = -1;
   g_armed_sell_idx     = -1;
   g_active_wall_idx    = -1;
   g_last_sl_px         = 0.0;
   g_last_m1_bar_time   = 0;
   g_last_switch_buy_t  = 0;
   g_last_switch_sell_t = 0;

   bool is_tester = (bool)MQLInfoInteger(MQL_TESTER);
   bool ok_w = false;
   if(!is_tester)
     {
      ok_w = LoadDayWallsFromDailyCsv(today_dk);
      if(!ok_w)
         ok_w = LoadDayWallsFromHistoryCache(today_dk, true);
     }
   else
     {
      ok_w = LoadDayWallsFromHistoryCache(today_dk, true);
     }
   g_walls_loaded_today = ok_w;

   bool ok_a = LoadDayAdaptiveParams(today_dk, is_tester);
   g_loaded_exact_today = (g_walls_loaded_today && ok_a);
   g_last_live_reload   = now_t;

   PrintFormat("[L3-WIN v1.20] Pregao %d | WallsHoje=%s (%d) | Range20d=%.0f | Thr=%.0f | HV=%s | Ext=%.0f",
               today_dk, (g_walls_loaded_today ? "OK" : "AGUARD"), ArraySize(g_walls),
               g_range_20d_pts, g_adapt_thr_pts, (g_high_vol_mode ? "SIM" : "NAO"), g_ext_shift_pts);
  }

void FinalizeDayEntryLevels()
  {
   bool used_d1 = false;
   double anc = ResolveDayAnchorPrice(used_d1);
   if(anc <= 0.0)
      return;
   g_anchor_px    = anc;
   g_anchor_is_d1 = used_d1;

   int nw = ArraySize(g_walls);
   for(int i = 0; i < nw; i++)
     {
      double raw = g_walls[i].raw_price;
      double ep  = raw;
      if(g_high_vol_mode && g_walls[i].width == 2)
         ep = (raw <= g_anchor_px) ? (raw - g_ext_shift_pts) : (raw + g_ext_shift_pts);
      g_walls[i].entry_px = RoundToTick(ep);
     }
   g_levels_ready = true;
   RebuildTodayStateFromHistory();
   DrawDayWallLevels();

   PrintFormat("[L3-WIN v1.20] Niveis travados (%s=%.0f) | W2/W3=%d | HV=%s",
               (g_anchor_is_d1 ? "Fech.D-1" : "Abertura"), g_anchor_px, nw, (g_high_vol_mode ? "SIM" : "NAO"));
  }

void UpdateWallApproachSides()
  {
   datetime bt = iTime(_Symbol, PERIOD_M1, 0);
   if(bt == 0 || bt == g_last_m1_bar_time)
      return;
   g_last_m1_bar_time = bt;

   datetime prev_t = iTime(_Symbol, PERIOD_M1, 1);
   if(prev_t <= 0 || TimeToDateKey(prev_t) != g_day_key)
      return;

   double c1 = iClose(_Symbol, PERIOD_M1, 1);
   if(c1 <= 0.0)
      return;

   int nw = ArraySize(g_walls);
   for(int i = 0; i < nw; i++)
     {
      if(g_walls[i].used)
         continue;
      if(c1 >= g_walls[i].entry_px + InpApproachBufPts)
         g_walls[i].side = 1;
      else if(c1 <= g_walls[i].entry_px - InpApproachBufPts)
         g_walls[i].side = -1;
     }
  }

void SyncSidePending(const int want_dir,
                     const int target_idx,
                     const double cur_lots,
                     const double bid,
                     const double ask,
                     const double mid,
                     const double tick,
                     const double min_gap,
                     const datetime now_t)
  {
   ulong pend_tk = 0;
   double pend_px = 0.0;
   int pend_cnt = CountMyPendingsForDir(want_dir, pend_tk, pend_px);

   if(target_idx < 0)
     {
      if(pend_cnt > 0)
         CancelMyPendingsForDir(want_dir);
      return;
     }

   double target_ep = g_walls[target_idx].entry_px;

   if(pend_cnt == 1 && MathAbs(pend_px - target_ep) < tick * 0.5)
     {
      if(want_dir == 1) g_armed_buy_idx  = target_idx;
      else              g_armed_sell_idx = target_idx;
      return;
     }

   // Mesmo lado: histerese e cooldown caso ja exista Limit valida armada nessa direcao
   if(pend_cnt == 1)
     {
      int nw = ArraySize(g_walls);
      int cur_idx = -1;
      for(int i = 0; i < nw; i++)
        {
         if(g_walls[i].used || g_walls[i].side != want_dir)
            continue;
         if(MathAbs(g_walls[i].entry_px - pend_px) < tick * 0.5)
           {
            double cep = g_walls[i].entry_px;
            bool c_valid = (want_dir == 1) ? (ask > cep + min_gap) : (bid < cep - min_gap);
            if(c_valid)
              {
               cur_idx = i;
               break;
              }
           }
        }
      if(cur_idx >= 0)
        {
         double target_dist = MathAbs(target_ep - mid);
         double cur_dist    = MathAbs(g_walls[cur_idx].entry_px - mid);
         datetime last_sw_t = (want_dir == 1) ? g_last_switch_buy_t : g_last_switch_sell_t;
         bool within_hyst   = (target_dist + MathMax(0.0, InpSwitchHystPts) >= cur_dist);
         bool in_cooldown   = (!MQLInfoInteger(MQL_TESTER) && InpSwitchCooldownS > 0 && last_sw_t > 0 && (now_t - last_sw_t) < InpSwitchCooldownS);
         if(within_hyst || in_cooldown)
           {
            if(want_dir == 1) g_armed_buy_idx  = cur_idx;
            else              g_armed_sell_idx = cur_idx;
            return;
           }
        }
     }

   if(pend_cnt > 0)
      CancelMyPendingsForDir(want_dir);

   if(!g_guard.AllowOrder(cur_lots, false))
      return;

   double sl_px = RoundToTick(target_ep - want_dir * g_adapt_thr_pts);
   double tp_px = RoundToTick(target_ep + want_dir * g_adapt_thr_pts);
   ENUM_ORDER_TYPE_TIME ttype = GetValidOrderTimeType();
   string cmt = StringFormat("L3_W%d", g_walls[target_idx].width);

   bool sent = false;
   if(want_dir == 1)
      sent = g_trade.BuyLimit(cur_lots, target_ep, _Symbol, sl_px, tp_px, ttype, 0, cmt);
   else
      sent = g_trade.SellLimit(cur_lots, target_ep, _Symbol, sl_px, tp_px, ttype, 0, cmt);

   uint rc = g_trade.ResultRetcode();
   g_guard.NoteSendResult(sent && (rc == TRADE_RETCODE_PLACED || rc == TRADE_RETCODE_DONE), rc, g_trade.ResultComment());

   if(sent)
     {
      if(want_dir == 1)
        {
         g_armed_buy_idx     = target_idx;
         g_last_switch_buy_t = now_t;
        }
      else
        {
         g_armed_sell_idx     = target_idx;
         g_last_switch_sell_t = now_t;
        }
     }
  }

//+------------------------------------------------------------------+
//| Expert initialization / deinitialization / tick / transactions   |
//+------------------------------------------------------------------+
int OnInit()
  {
   g_trade.SetExpertMagicNumber(InpMagicNumber);
   g_trade.SetDeviationInPoints(50);
   g_trade.SetTypeFillingBySymbol(_Symbol);

   g_guard.Configure("WIN_L3", (long)InpMagicNumber, InpBaseLots, 1);
   g_guard.SetKillScope("L3");
   g_guard.CheckAccountMode(true);

   PreloadWallsHistoryCsv();
   PreloadAdaptiveHistoryCsv();

   g_day_key = 0;
   MaybeAutoRollL3Chart(TimeLocal());
   PrintFormat("[L3-WIN v1.20] Inicializado | Magic=%I64u | HistWalls=%d | HistAdapt=%d",
               InpMagicNumber, ArraySize(g_hist_walls), ArraySize(g_hist_adapt));
   return INIT_SUCCEEDED;
  }

void OnDeinit(const int reason)
  {
   ClearWallDrawings();
   if(InpShowHud)
      Comment("");
  }

void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request, const MqlTradeResult &result)
  {
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD || trans.deal == 0)
      return;
   if(!HistoryDealSelect(trans.deal))
      return;
   if((ulong)HistoryDealGetInteger(trans.deal, DEAL_MAGIC) != InpMagicNumber)
      return;
   if(HistoryDealGetString(trans.deal, DEAL_SYMBOL) != _Symbol)
      return;

   long   entry  = HistoryDealGetInteger(trans.deal, DEAL_ENTRY);
   double dprice = HistoryDealGetDouble(trans.deal, DEAL_PRICE);

   if(entry == DEAL_ENTRY_IN)
     {
      int best_i = -1;
      double best_d = 1e12;
      int nw = ArraySize(g_walls);
      for(int i = 0; i < nw; i++)
        {
         if(g_walls[i].used)
            continue;
         double dist = MathAbs(g_walls[i].entry_px - dprice);
         if(dist < best_d)
           {
            best_d = dist;
            best_i = i;
           }
        }
      if(best_i >= 0)
        {
         g_walls[best_i].used = true;
         g_active_wall_idx = best_i;
        }
      else
        {
         int fb_idx = (HistoryDealGetInteger(trans.deal, DEAL_TYPE) == DEAL_TYPE_BUY) ? g_armed_buy_idx : g_armed_sell_idx;
         if(fb_idx >= 0 && fb_idx < nw)
           {
            g_walls[fb_idx].used = true;
            g_active_wall_idx = fb_idx;
           }
        }
      int fill_dir = (HistoryDealGetInteger(trans.deal, DEAL_TYPE) == DEAL_TYPE_BUY) ? 1 : -1;
      g_last_sl_px = RoundToTick(dprice - fill_dir * g_adapt_thr_pts);
      // OCO imediato: cancela pendente do lado oposto assim que uma ponta executa
      CancelAllMyPendings();
     }
   else if(entry == DEAL_ENTRY_OUT || entry == DEAL_ENTRY_OUT_BY)
     {
      double pnl = HistoryDealGetDouble(trans.deal, DEAL_PROFIT)
                 + HistoryDealGetDouble(trans.deal, DEAL_SWAP)
                 + HistoryDealGetDouble(trans.deal, DEAL_COMMISSION);
      g_day_pnl_brl += pnl;
      long reason = HistoryDealGetInteger(trans.deal, DEAL_REASON);
      if(reason == DEAL_REASON_SL || (pnl < -0.5 && g_last_sl_px > 0.0 && MathAbs(dprice - g_last_sl_px) <= 4.0 * GetTickSize()))
         g_sl_day_cnt++;
      g_active_wall_idx = -1;
     }
  }

void OnTick()
  {
   datetime now_t = TimeCurrent();
   if(now_t <= 0)
      return;

   int today_dk = TimeToDateKey(now_t);
   if(today_dk != g_day_key)
      StartNewTradingDay(today_dk, now_t);

   // Em Live, se os CSVs de hoje chegarem ou forem atualizados apos 08:55 (mesmo apos 09:00), recarrega
   if(!MQLInfoInteger(MQL_TESTER) && !g_loaded_exact_today && (now_t - g_last_live_reload) >= 60)
     {
      if(!g_walls_loaded_today)
        {
         bool ok_w = LoadDayWallsFromDailyCsv(today_dk);
         if(!ok_w) ok_w = LoadDayWallsFromHistoryCache(today_dk, true);
         if(ok_w)
           {
            g_walls_loaded_today = true;
            g_levels_ready = false;
            CancelAllMyPendings();
           }
        }
      bool ok_a = LoadDayAdaptiveParams(today_dk, false);
      g_loaded_exact_today = (g_walls_loaded_today && ok_a);
      g_last_live_reload   = now_t;
     }

   MqlDateTime dt;
   TimeToStruct(now_t, dt);
   int now_min   = dt.hour * 60 + dt.min;
   int start_min = ParseHHMMMinutes(InpEntryStartHHMM);
   int end_min   = ParseHHMMMinutes(InpEntryEndHHMM);
   int flat_min  = ParseHHMMMinutes(InpFlatHHMM);

   // Trava os niveis do dia com ancora Fechamento D-1 (somente se Walls de hoje carregadas)
   if(!g_levels_ready && g_walls_loaded_today && ArraySize(g_walls) > 0 && (MQLInfoInteger(MQL_TESTER) || now_min >= 510))
      FinalizeDayEntryLevels();

   ulong    pos_tk   = 0;
   int      pos_dir  = 0;
   double   pos_op   = 0.0, pos_sl = 0.0, pos_tp = 0.0, pos_prof = 0.0;
   datetime pos_tm   = 0;
   bool     has_pos  = GetOpenPosition(pos_tk, pos_dir, pos_op, pos_tm, pos_sl, pos_tp, pos_prof);

   // 1. Zeragem obrigatoria EOD (17:20)
   if(now_min >= flat_min)
     {
      CancelAllMyPendings();
      if(has_pos)
         g_trade.PositionClose(pos_tk);
      RenderHud();
      return;
     }

   // 2. Daily Stop / Perda Maxima Diaria Individual (zera inclusive posicao flutuante)
   bool daily_loss_hit = (InpMaxDailyLoss > 0.0 && (g_day_pnl_brl + pos_prof) <= -MathAbs(InpMaxDailyLoss));
   if(g_guard.IsDailyStopActive() || daily_loss_hit)
     {
      CancelAllMyPendings();
      if(has_pos)
         g_trade.PositionClose(pos_tk);
      RenderHud();
      return;
     }

   // 2b. Kill-switch externo: bloqueia novas entradas, mas protege posicao ja aberta
   if(g_guard.CheckGlobalKill())
     {
      CancelAllMyPendings();
      if(has_pos)
        {
         EnsurePositionStops(pos_tk, pos_dir, pos_op, pos_sl, pos_tp);
         if((int)(now_t - pos_tm) >= InpMaxHoldMinutes * 60)
            g_trade.PositionClose(pos_tk);
        }
      RenderHud();
      return;
     }

   // 3. Posicao aberta: garante stops + OCO + timeout de 60 minutos
   if(has_pos)
     {
      CancelAllMyPendings();
      EnsurePositionStops(pos_tk, pos_dir, pos_op, pos_sl, pos_tp);
      if((int)(now_t - pos_tm) >= InpMaxHoldMinutes * 60)
         g_trade.PositionClose(pos_tk);
      RenderHud();
      return;
     }

   // Sem posicao aberta: atualiza aproximacao por barra M1 fechada
   if(!g_levels_ready || !g_walls_loaded_today || ArraySize(g_walls) == 0)
     {
      RenderHud();
      return;
     }

   UpdateWallApproachSides();

   int max_sl = g_high_vol_mode ? InpMaxSlHighVol : InpMaxSlNormal;
   double cur_lots = GetCurrentLots();
   if(now_min < start_min || now_min > end_min || g_sl_day_cnt >= max_sl || cur_lots <= 0.0)
     {
      CancelAllMyPendings();
      RenderHud();
      return;
     }

   if(!MQLInfoInteger(MQL_TESTER))
     {
      datetime t_chk = (TimeLocal() >= D'2025.01.01') ? TimeLocal() : now_t;
      string exp_win = MW_GetActiveB3WinSymbol(t_chk);
      if(MW_IsIndividualWinContract(_Symbol) && _Symbol != exp_win)
        {
         CancelAllMyPendings();
         MaybeAutoRollL3Chart(t_chk);
         RenderHud();
         return;
        }
     }

   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   if(bid <= 0.0 || ask <= 0.0)
      return;

   double tick = GetTickSize();
   double stop_lvl = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
   double min_gap = MathMax(tick, stop_lvl);
   double mid = 0.5 * (bid + ask);

   // 4. Dupla Pendente OCO: escolhe independentemente a BUY LIMIT e a SELL LIMIT mais proximas
   int    best_buy_idx   = -1;
   double best_buy_dist  = 1e12;
   int    best_sell_idx  = -1;
   double best_sell_dist = 1e12;
   int nw = ArraySize(g_walls);
   for(int i = 0; i < nw; i++)
     {
      if(g_walls[i].used || g_walls[i].side == 0)
         continue;
      double ep = g_walls[i].entry_px;
      double dist = MathAbs(ep - mid);
      if(g_walls[i].side == 1 && ask > ep + min_gap)
        {
         if(dist < best_buy_dist)
           {
            best_buy_dist = dist;
            best_buy_idx  = i;
           }
        }
      else if(g_walls[i].side == -1 && bid < ep - min_gap)
        {
         if(dist < best_sell_dist)
           {
            best_sell_dist = dist;
            best_sell_idx  = i;
           }
        }
     }

   SyncSidePending(1,  best_buy_idx,  cur_lots, bid, ask, mid, tick, min_gap, now_t);
   SyncSidePending(-1, best_sell_idx, cur_lots, bid, ask, mid, tick, min_gap, now_t);
   RenderHud();
  }
//+------------------------------------------------------------------+
