//+------------------------------------------------------------------+
//|                            MagicWalls_L3_AdaptiveLimit_WIN.mq5   |
//|     Magic Walls - L3 Adaptive Limit WIN (Validado Causal 2026)   |
//|     Vol Normal: Limit W2/W3 (1:1 adapt_thr, max 2 SL/dia)        |
//|     Alta Vol  : Limit W2 estendida (ext_shift, 0.5x, max 1 SL)   |
//+------------------------------------------------------------------+
#property copyright "Magic Walls"
#property description "L3_LIMIT_DEEP_HV_W23 WIN: Ordem Limit em W2/W3 com deslocamento e sizing adaptativos ao Range 20d."
#property version   "1.00"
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
double                 g_open_0900            = 0.0;
bool                   g_levels_ready         = false;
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
int                    g_armed_wall_idx       = -1;
int                    g_active_wall_idx      = -1;
double                 g_last_sl_px           = 0.0;
bool                   g_last_is_sl           = false;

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
   if((flags & SYMBOL_EXPIRATION_GTC) != 0)
      return ORDER_TIME_GTC;
   if((flags & SYMBOL_EXPIRATION_DAY) != 0)
      return ORDER_TIME_DAY;
   return ORDER_TIME_GTC;
  }

//--- Carga de CSVs de Histórico em Memória (OnInit)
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
                      StringFormat("L3 W%d | Wall=%.0f | Entry=%.0f | Thr=%.0f",
                                   g_walls[i].width, g_walls[i].raw_price, g_walls[i].entry_px, g_adapt_thr_pts));
     }
  }

void RenderHud()
  {
   if(!InpShowHud || (MQLInfoInteger(MQL_TESTER) && !MQLInfoInteger(MQL_VISUAL_MODE)))
      return;
   string hv_str = g_high_vol_mode ? "ALTA VOL (0.5x + W2 Ext)" : "VOL NORMAL (1.0x)";
   string txt = StringFormat(
      "\n MAGIC WALLS L3 ADAPTIVE LIMIT WIN [%I64u]\n"
      " Regime: %s | Range20d: %.0f pts | SL/TP: %.0f pts | ExtW2: %.0f pts\n"
      " W2/W3 Carregadas: %d | SL Hoje: %d/%d | PnL Dia: R$ %+.2f\n",
      InpMagicNumber, hv_str, g_range_20d_pts, g_adapt_thr_pts, g_ext_shift_pts,
      ArraySize(g_walls), g_sl_day_cnt, (g_high_vol_mode ? InpMaxSlHighVol : InpMaxSlNormal), g_day_pnl_brl
   );
   Comment(txt);
  }

//--- Gestao de Posicoes e Ordens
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

void CancelAllMyPendings()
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
      g_trade.OrderDelete(ot);
     }
   g_armed_wall_idx = -1;
  }

int CountMyPendings(ulong &first_ticket, double &first_px, int &first_dir)
  {
   int cnt = 0;
   first_ticket = 0;
   first_px = 0.0;
   first_dir = 0;
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong ot = OrderGetTicket(i);
      if(ot == 0)
         continue;
      if(OrderGetString(ORDER_SYMBOL) != _Symbol)
         continue;
      if((ulong)OrderGetInteger(ORDER_MAGIC) != InpMagicNumber)
         continue;
      cnt++;
      if(first_ticket == 0)
        {
         first_ticket = ot;
         first_px     = OrderGetDouble(ORDER_PRICE_OPEN);
         long otype   = OrderGetInteger(ORDER_TYPE);
         first_dir    = (otype == ORDER_TYPE_BUY_LIMIT) ? 1 : -1;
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

//--- Troca de Pregao & Calculo de Entradas
void StartNewTradingDay(const int today_dk, const datetime now_t)
  {
   CancelAllMyPendings();
   g_day_key            = today_dk;
   g_day_open_time      = now_t;
   g_open_0900          = 0.0;
   g_levels_ready       = false;
   g_sl_day_cnt         = 0;
   g_day_pnl_brl        = 0.0;
   g_armed_wall_idx     = -1;
   g_active_wall_idx    = -1;
   g_last_sl_px         = 0.0;
   g_last_m1_bar_time   = 0;

   bool is_tester = (bool)MQLInfoInteger(MQL_TESTER);
   bool ok_w = false;
   if(!is_tester)
      ok_w = LoadDayWallsFromDailyCsv(today_dk);
   if(!ok_w)
      ok_w = LoadDayWallsFromHistoryCache(today_dk, is_tester);

   bool ok_a = LoadDayAdaptiveParams(today_dk, is_tester);
   g_loaded_exact_today = (ok_w && ok_a);
   g_last_live_reload   = now_t;

   PrintFormat("[L3-WIN] Pregao %d | Walls W2/W3=%d | Range20d=%.0f | Thr=%.0f | HV=%s | Ext=%.0f",
               today_dk, ArraySize(g_walls), g_range_20d_pts, g_adapt_thr_pts,
               (g_high_vol_mode ? "SIM" : "NAO"), g_ext_shift_pts);
  }

void FinalizeDayEntryLevels()
  {
   double op = iOpen(_Symbol, PERIOD_M1, 0);
   if(op <= 0.0)
      op = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   if(op <= 0.0)
      return;
   g_open_0900 = op;

   int nw = ArraySize(g_walls);
   for(int i = 0; i < nw; i++)
     {
      double raw = g_walls[i].raw_price;
      double ep  = raw;
      if(g_high_vol_mode && g_walls[i].width == 2)
         ep = (raw <= g_open_0900) ? (raw - g_ext_shift_pts) : (raw + g_ext_shift_pts);
      g_walls[i].entry_px = RoundToTick(ep);
     }
   g_levels_ready = true;
   DrawDayWallLevels();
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

//+------------------------------------------------------------------+
//| Expert initialization / deinitialization / tick / transactions   |
//+------------------------------------------------------------------+
int OnInit()
  {
   g_trade.SetExpertMagicNumber(InpMagicNumber);
   g_trade.SetDeviationInPoints(50);
   g_trade.SetTypeFillingBySymbol(_Symbol);

   g_guard.Configure("WIN", (long)InpMagicNumber, InpBaseLots, 1);
   g_guard.CheckAccountMode(true);

   PreloadWallsHistoryCsv();
   PreloadAdaptiveHistoryCsv();

   g_day_key = 0;
   PrintFormat("[L3-WIN] Inicializado | Magic=%I64u | HistWalls=%d | HistAdapt=%d",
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
      else if(g_armed_wall_idx >= 0 && g_armed_wall_idx < nw)
        {
         g_walls[g_armed_wall_idx].used = true;
         g_active_wall_idx = g_armed_wall_idx;
        }
      g_armed_wall_idx = -1;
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

   // Em Live, se o arquivo diario de hoje chegou apos a abertura do MT5 (08:30+), recarrega
   if(!MQLInfoInteger(MQL_TESTER) && !g_loaded_exact_today && !g_levels_ready && (now_t - g_last_live_reload) >= 60)
     {
      bool ok_w = LoadDayWallsFromDailyCsv(today_dk);
      if(!ok_w) ok_w = LoadDayWallsFromHistoryCache(today_dk, true);
      bool ok_a = LoadDayAdaptiveParams(today_dk, false);
      g_loaded_exact_today = (ok_w && ok_a);
      g_last_live_reload = now_t;
     }

   MqlDateTime dt;
   TimeToStruct(now_t, dt);
   int now_min   = dt.hour * 60 + dt.min;
   int start_min = ParseHHMMMinutes(InpEntryStartHHMM);
   int end_min   = ParseHHMMMinutes(InpEntryEndHHMM);
   int flat_min  = ParseHHMMMinutes(InpFlatHHMM);

   // Fixa abertura do dia assim que a sessao regular comecar
   if(!g_levels_ready && now_min >= 540 && ArraySize(g_walls) > 0)
      FinalizeDayEntryLevels();

   // Verifica se ha posicao aberta deste EA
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

   // 2. Kill-switch / Daily Stop / Perda Maxima Diaria Individual
   bool hard_stop = g_guard.CheckGlobalKill() || g_guard.IsDailyStopActive()
                 || ((g_day_pnl_brl + pos_prof) <= -MathAbs(InpMaxDailyLoss) && InpMaxDailyLoss > 0.0);
   if(hard_stop)
     {
      CancelAllMyPendings();
      if(has_pos && g_guard.IsDailyStopActive())
         g_trade.PositionClose(pos_tk);
      RenderHud();
      return;
     }

   // 3. Se ja existe posicao aberta, garante stops e timeout de 60 minutos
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
   if(!g_levels_ready || ArraySize(g_walls) == 0)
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

   double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
   double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
   if(bid <= 0.0 || ask <= 0.0)
      return;

   double tick = GetTickSize();
   double stop_lvl = (double)SymbolInfoInteger(_Symbol, SYMBOL_TRADE_STOPS_LEVEL) * _Point;
   double min_gap = MathMax(tick, stop_lvl);
   double mid = 0.5 * (bid + ask);

   // Escolhe a Wall armada mais proxima do preco atual e elegivel para Limit
   int best_idx = -1;
   double best_dist = 1e12;
   int nw = ArraySize(g_walls);
   for(int i = 0; i < nw; i++)
     {
      if(g_walls[i].used || g_walls[i].side == 0)
         continue;
      double ep = g_walls[i].entry_px;
      bool side_valid = (g_walls[i].side == 1 && ask > ep + min_gap)
                     || (g_walls[i].side == -1 && bid < ep - min_gap);
      if(!side_valid)
         continue;
      double dist = MathAbs(ep - mid);
      if(dist < best_dist)
        {
         best_dist = dist;
         best_idx  = i;
        }
     }

   ulong pend_tk = 0;
   double pend_px = 0.0;
   int pend_dir = 0;
   int pend_cnt = CountMyPendings(pend_tk, pend_px, pend_dir);

   if(best_idx < 0)
     {
      if(pend_cnt > 0)
         CancelAllMyPendings();
      RenderHud();
      return;
     }

   double target_ep  = g_walls[best_idx].entry_px;
   int    target_dir = g_walls[best_idx].side;

   // Ja existe ordem pendente identica ativa -> mantem sem reenviar
   if(pend_cnt == 1 && pend_dir == target_dir && MathAbs(pend_px - target_ep) < tick * 0.5)
     {
      g_armed_wall_idx = best_idx;
      RenderHud();
      return;
     }

   // Troca de alvo: cancela pendentes anteriores e posiciona nova Limit
   if(pend_cnt > 0)
      CancelAllMyPendings();

   if(!g_guard.AllowOrder(cur_lots, false))
      return;

   double sl_px = RoundToTick(target_ep - target_dir * g_adapt_thr_pts);
   double tp_px = RoundToTick(target_ep + target_dir * g_adapt_thr_pts);
   ENUM_ORDER_TYPE_TIME ttype = GetValidOrderTimeType();
   string cmt = StringFormat("L3_W%d", g_walls[best_idx].width);

   bool sent = false;
   if(target_dir == 1)
      sent = g_trade.BuyLimit(cur_lots, target_ep, _Symbol, sl_px, tp_px, ttype, 0, cmt);
   else
      sent = g_trade.SellLimit(cur_lots, target_ep, _Symbol, sl_px, tp_px, ttype, 0, cmt);

   if(sent)
     {
      g_armed_wall_idx = best_idx;
      g_last_sl_px = sl_px;
     }
   RenderHud();
  }
//+------------------------------------------------------------------+
