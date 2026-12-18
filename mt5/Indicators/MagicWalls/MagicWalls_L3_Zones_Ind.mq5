//+------------------------------------------------------------------+
//|                                      MagicWalls_L3_Zones_Ind.mq5 |
//|   Indicador Visual das Zonas Adaptativas e Entradas L3 WIN       |
//|   Mostra: Caixas W2/W3, Shift Alta Vol, Preco Limit & Armacao    |
//+------------------------------------------------------------------+
#property copyright "Magic Walls"
#property version   "1.10"
#property indicator_chart_window
#property indicator_buffers 1
#property indicator_plots   1
#property indicator_type1   DRAW_NONE
#property strict

input int    InpHistoryDays      = 5;     // Pregões Históricos para Desenhar no Gráfico
input double InpApproachBufPts   = 100.0; // Buffer de Armação Limit (pts)
input bool   InpShowZones        = true;  // Desenhar Caixas Sombreadas das Zonas (W2/W3)
input bool   InpShowApproachLine = true;  // Desenhar Linha Discreta de Armação (±100 pts)
input bool   InpShowLabels       = true;  // Mostrar Rótulos de Setup no Gráfico
input bool   InpShowInfoCard     = true;  // Mostrar Card de Regime/Parâmetros no Canto
input int    InpCardX            = 12;    // Posição X do Card
input int    InpCardY            = 24;    // Posição Y do Card
input int    InpFontSize         = 8;     // Tamanho da Fonte

double g_dummy_buf[];
string g_drawn_last_date = "";
long   g_last_gex_mtime  = 0;
long   g_last_adp_mtime  = 0;

struct SL3WallRec
  {
   string date;
   double price;
   int    width;
  };

struct SL3AdaptRec
  {
   string date;
   double range_20d_pts;
   double adapt_thr_pts;
   double half_width_pts;
   bool   high_vol;
   double ext_shift_pts;
   double w23_20t_pct;
   double w1_20t_pct;
  };

string DateIsoFromTime(const datetime t)
  {
   MqlDateTime dt;
   TimeToStruct(t, dt);
   return StringFormat("%04d-%02d-%02d", dt.year, dt.mon, dt.day);
  }

datetime IsoToDateTime(const string d_iso, const string hhmm)
  {
   string s = d_iso;
   StringReplace(s, "-", ".");
   return StringToTime(s + " " + hhmm);
  }

double TickRound5(const double px)
  {
   double tk = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tk <= 0.0)
      tk = 5.0;
   return NormalizeDouble(MathRound(px / tk) * tk, _Digits);
  }

void AddUniqueSortedDate(string &dates[], const string d)
  {
   int n = ArraySize(dates);
   for(int i = 0; i < n; i++)
      if(dates[i] == d)
         return;
   ArrayResize(dates, n + 1, 64);
   dates[n] = d;
  }

void SortStringArrayAsc(string &arr[])
  {
   int n = ArraySize(arr);
   for(int i = 0; i < n - 1; i++)
      for(int j = i + 1; j < n; j++)
         if(arr[j] < arr[i])
           {
            string tmp = arr[i];
            arr[i] = arr[j];
            arr[j] = tmp;
           }
  }

int OpenCsvAuto(const string fname)
  {
   int h = FileOpen(fname, FILE_READ | FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON);
   if(h == INVALID_HANDLE)
      h = FileOpen(fname, FILE_READ | FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_TXT | FILE_ANSI);
   return h;
  }

void LoadWallsWin(SL3WallRec &walls[], string &dates[])
  {
   ArrayResize(walls, 0);
   ArrayResize(dates, 0);

   int hh = OpenCsvAuto("magicwalls_gex_win_history.csv");
   if(hh != INVALID_HANDLE)
     {
      while(!FileIsEnding(hh))
        {
         string ln = FileReadString(hh);
         if(StringLen(ln) < 10 || StringFind(ln, "session_date") >= 0)
            continue;
         string p[];
         if(StringSplit(ln, ';', p) < 4)
            continue;
         if(p[1] != "Wall")
            continue;
         int wd = (int)StringToInteger(p[3]);
         double px = StringToDouble(p[2]);
         if(wd < 2 || px <= 0.0)
            continue;
         int n = ArraySize(walls);
         ArrayResize(walls, n + 1, 256);
         walls[n].date  = p[0];
         walls[n].price = px;
         walls[n].width = wd;
         AddUniqueSortedDate(dates, p[0]);
        }
      FileClose(hh);
     }

   int hd = OpenCsvAuto("magicwalls_gex_win_daily.csv");
   if(hd != INVALID_HANDLE)
     {
      string d_day = "";
      bool has_d = false;
      while(!FileIsEnding(hd))
        {
         string ln = FileReadString(hd);
         if(StringLen(ln) < 10 || StringFind(ln, "session_date") >= 0)
            continue;
         string p[];
         int cnt = StringSplit(ln, ';', p);
         if(cnt < 5)
            continue;
         string d = p[0];
         if(d_day == "")
           {
            d_day = d;
            for(int k = 0; k < ArraySize(dates); k++)
               if(dates[k] == d_day)
                  has_d = true;
           }
         if(has_d || d != d_day)
            continue;
         if(p[2] != "Wall")
            continue;
         int wd = (int)StringToInteger(p[4]);
         double px = StringToDouble(p[3]);
         if(wd < 2 || px <= 0.0)
            continue;
         int n = ArraySize(walls);
         ArrayResize(walls, n + 1, 32);
         walls[n].date  = d;
         walls[n].price = px;
         walls[n].width = wd;
         AddUniqueSortedDate(dates, d);
        }
      FileClose(hd);
     }
   SortStringArrayAsc(dates);
  }

void LoadAdaptiveWin(SL3AdaptRec &adapts[])
  {
   ArrayResize(adapts, 0);
   int hh = OpenCsvAuto("magicwalls_adaptive_win_history.csv");
   if(hh != INVALID_HANDLE)
     {
      while(!FileIsEnding(hh))
        {
         string ln = FileReadString(hh);
         if(StringLen(ln) < 10 || StringFind(ln, "session_date") >= 0)
            continue;
         string p[];
         if(StringSplit(ln, ';', p) < 8)
            continue;
         int n = ArraySize(adapts);
         ArrayResize(adapts, n + 1, 64);
         adapts[n].date           = p[0];
         adapts[n].range_20d_pts  = StringToDouble(p[1]);
         adapts[n].adapt_thr_pts  = MathMax(200.0, TickRound5(StringToDouble(p[2])));
         adapts[n].half_width_pts = MathMax(120.0, TickRound5(StringToDouble(p[3])));
         adapts[n].high_vol       = (StringToInteger(p[4]) != 0);
         adapts[n].ext_shift_pts  = TickRound5(StringToDouble(p[5]));
         adapts[n].w23_20t_pct    = StringToDouble(p[6]);
         adapts[n].w1_20t_pct     = StringToDouble(p[7]);
        }
      FileClose(hh);
     }

   int hd = OpenCsvAuto("magicwalls_adaptive_win_daily.csv");
   if(hd != INVALID_HANDLE)
     {
      while(!FileIsEnding(hd))
        {
         string ln = FileReadString(hd);
         if(StringLen(ln) < 10 || StringFind(ln, "session_date") >= 0)
            continue;
         string p[];
         if(StringSplit(ln, ';', p) < 8)
            continue;
         int idx = -1;
         for(int i = 0; i < ArraySize(adapts); i++)
            if(adapts[i].date == p[0]) { idx = i; break; }
         if(idx < 0)
           {
            idx = ArraySize(adapts);
            ArrayResize(adapts, idx + 1, 16);
           }
         adapts[idx].date           = p[0];
         adapts[idx].range_20d_pts  = StringToDouble(p[1]);
         adapts[idx].adapt_thr_pts  = MathMax(200.0, TickRound5(StringToDouble(p[2])));
         adapts[idx].half_width_pts = MathMax(120.0, TickRound5(StringToDouble(p[3])));
         adapts[idx].high_vol       = (StringToInteger(p[4]) != 0);
         adapts[idx].ext_shift_pts  = TickRound5(StringToDouble(p[5]));
         adapts[idx].w23_20t_pct    = StringToDouble(p[6]);
         adapts[idx].w1_20t_pct     = StringToDouble(p[7]);
        }
      FileClose(hd);
     }
  }

void FindAdaptForDate(const SL3AdaptRec &adapts[], const string d_iso, SL3AdaptRec &out_rec)
  {
   out_rec.date           = d_iso;
   out_rec.range_20d_pts  = 2600.0;
   out_rec.adapt_thr_pts  = 310.0;
   out_rec.half_width_pts = 260.0;
   out_rec.high_vol       = false;
   out_rec.ext_shift_pts  = 180.0;
   out_rec.w23_20t_pct    = 60.0;
   out_rec.w1_20t_pct     = 60.0;

   string best_d = "";
   int n = ArraySize(adapts);
   for(int i = 0; i < n; i++)
     {
      if(adapts[i].date == d_iso)
        {
         out_rec = adapts[i];
         return;
        }
      if(adapts[i].date < d_iso && adapts[i].date > best_d)
        {
         best_d = adapts[i].date;
         out_rec = adapts[i];
        }
     }
  }

double FindSessionAnchorPrevClose(const string d_iso, const SL3WallRec &walls[], bool &used_d1_close)
  {
   datetime t0 = IsoToDateTime(d_iso, "09:00");
   datetime t1 = IsoToDateTime(d_iso, "17:30");

   double open_0900 = 0.0;
   int total_m1 = iBars(_Symbol, PERIOD_M1);
   if(total_m1 > 0)
     {
      int idx = iBarShift(_Symbol, PERIOD_M1, t0, false);
      if(idx >= 0 && idx < total_m1)
        {
         while(idx > 0 && iTime(_Symbol, PERIOD_M1, idx) < t0)
            idx--;
         datetime bt = iTime(_Symbol, PERIOD_M1, idx);
         if(bt >= t0 && bt <= t1)
            open_0900 = iOpen(_Symbol, PERIOD_M1, idx);
        }
     }
   if(open_0900 <= 0.0)
     {
      int d_idx = iBarShift(_Symbol, PERIOD_D1, IsoToDateTime(d_iso, "00:00"), false);
      if(d_idx >= 0)
         open_0900 = iOpen(_Symbol, PERIOD_D1, d_idx);
     }
   if(open_0900 <= 0.0)
      open_0900 = iClose(_Symbol, _Period, 0);

   double prev_close = 0.0;
   int d_bars = iBars(_Symbol, PERIOD_D1);
   int d_ref  = iBarShift(_Symbol, PERIOD_D1, IsoToDateTime(d_iso, "00:00"), false);
   if(d_ref >= 0)
     {
      for(int s = d_ref; s < MathMin(d_bars, d_ref + 4); s++)
        {
         datetime dt_b = iTime(_Symbol, PERIOD_D1, s);
         if(dt_b <= 0)
            continue;
         if(DateIsoFromTime(dt_b) < d_iso)
           {
            double cl = iClose(_Symbol, PERIOD_D1, s);
            if(cl > 0.0)
              {
               prev_close = cl;
               break;
              }
           }
        }
     }

   double day_prices[];
   for(int i = 0; i < ArraySize(walls); i++)
     {
      if(walls[i].date == d_iso && walls[i].price > 0.0)
        {
         int k = ArraySize(day_prices);
         ArrayResize(day_prices, k + 1, 16);
         day_prices[k] = walls[i].price;
        }
     }
   double med_w = 0.0;
   int np = ArraySize(day_prices);
   if(np > 0)
     {
      ArraySort(day_prices);
      med_w = day_prices[np / 2];
     }

   bool prev_safe = (prev_close > 0.0)
                 && (open_0900 <= 0.0 || MathAbs(prev_close - open_0900) / open_0900 <= 0.05)
                 && (med_w     <= 0.0 || MathAbs(prev_close - med_w)     / med_w     <= 0.08);
   used_d1_close = prev_safe;
   return prev_safe ? prev_close : open_0900;
  }

void DrawRectBox(const string name, const datetime t1, const double p1, const datetime t2, const double p2, const color clr)
  {
   ObjectCreate(0, name, OBJ_RECTANGLE, 0, t1, p1, t2, p2);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_FILL, true);
   ObjectSetInteger(0, name, OBJPROP_BACK, true);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
  }

void DrawTrendSeg(const string name, const datetime t1, const double p1, const datetime t2, const double p2, const color clr, const int width, const ENUM_LINE_STYLE style, const string tip)
  {
   ObjectCreate(0, name, OBJ_TREND, 0, t1, p1, t2, p2);
   ObjectSetInteger(0, name, OBJPROP_COLOR, clr);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, width);
   ObjectSetInteger(0, name, OBJPROP_STYLE, style);
   ObjectSetInteger(0, name, OBJPROP_RAY_LEFT, false);
   ObjectSetInteger(0, name, OBJPROP_RAY_RIGHT, false);
   ObjectSetInteger(0, name, OBJPROP_BACK, true);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_HIDDEN, true);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, tip);
  }

void DrawCardPanel(const string ref_day, const SL3AdaptRec &adp, const int day_walls_cnt, const bool used_d1_close)
  {
   if(!InpShowInfoCard)
      return;

   int x0 = InpCardX;
   int y0 = InpCardY;
   int w  = 430;
   int h  = 78;

   color bg_c = C'16,23,34';
   color bd_c = adp.high_vol ? C'235,140,45' : C'45,180,120';

   string rname = "MW_L3Z_CARD_BG";
   ObjectCreate(0, rname, OBJ_RECTANGLE_LABEL, 0, 0, 0);
   ObjectSetInteger(0, rname, OBJPROP_CORNER, CORNER_LEFT_UPPER);
   ObjectSetInteger(0, rname, OBJPROP_XDISTANCE, x0);
   ObjectSetInteger(0, rname, OBJPROP_YDISTANCE, y0);
   ObjectSetInteger(0, rname, OBJPROP_XSIZE, w);
   ObjectSetInteger(0, rname, OBJPROP_YSIZE, h);
   ObjectSetInteger(0, rname, OBJPROP_BGCOLOR, bg_c);
   ObjectSetInteger(0, rname, OBJPROP_BORDER_COLOR, bd_c);
   ObjectSetInteger(0, rname, OBJPROP_BORDER_TYPE, BORDER_FLAT);
   ObjectSetInteger(0, rname, OBJPROP_BACK, false);
   ObjectSetInteger(0, rname, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, rname, OBJPROP_HIDDEN, true);

   string reg = adp.high_vol ? "ALTA VOL (W2 Deslocada | 0.5x | 1 SL)" : "VOL NORMAL (W2/W3 Exata | 1.0x | 2 SL)";
   string anc_lbl = used_d1_close ? "Fech. D-1" : "Abertura";
   string l1 = StringFormat("L3 ADAPTIVE WIN [%s] | W2/W3=%d | Ancora: %s", ref_day, day_walls_cnt, anc_lbl);
   string l2 = StringFormat("Regime: %s", reg);
   string l3 = StringFormat("Range20d: %.0f | Caixa: +-%.0f | SL/TP: %.0f | Arm: +-%.0f",
                            adp.range_20d_pts, adp.half_width_pts, adp.adapt_thr_pts, InpApproachBufPts);
   string l4 = StringFormat("W2 Shift HV: %.0f pts | Placar 20t W2/W3: %.0f%% | W1: %.0f%%",
                            adp.ext_shift_pts, adp.w23_20t_pct, adp.w1_20t_pct);

   string lines[4] = {l1, l2, l3, l4};
   color  clrs[4]  = {
      C'120,210,255',
      adp.high_vol ? C'255,175,75' : C'85,235,155',
      C'220,230,242',
      C'165,185,210'
   };

   for(int i = 0; i < 4; i++)
     {
      string ln = StringFormat("MW_L3Z_CARD_L%d", i);
      ObjectCreate(0, ln, OBJ_LABEL, 0, 0, 0);
      ObjectSetInteger(0, ln, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, ln, OBJPROP_XDISTANCE, x0 + 8);
      ObjectSetInteger(0, ln, OBJPROP_YDISTANCE, y0 + 6 + i * 17);
      ObjectSetInteger(0, ln, OBJPROP_FONTSIZE, InpFontSize);
      ObjectSetString(0, ln, OBJPROP_FONT, "Consolas");
      ObjectSetInteger(0, ln, OBJPROP_COLOR, clrs[i]);
      ObjectSetString(0, ln, OBJPROP_TEXT, lines[i]);
      ObjectSetInteger(0, ln, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, ln, OBJPROP_HIDDEN, true);
     }
  }

string RenderL3Zones()
  {
   ObjectsDeleteAll(0, "MW_L3Z_");

   g_last_gex_mtime = FileGetInteger("magicwalls_gex_win_daily.csv", FILE_MODIFY_DATE, true);
   g_last_adp_mtime = FileGetInteger("magicwalls_adaptive_win_daily.csv", FILE_MODIFY_DATE, true);

   SL3WallRec  walls[];
   string      all_dates[];
   SL3AdaptRec adapts[];
   LoadWallsWin(walls, all_dates);
   LoadAdaptiveWin(adapts);

   int total_d = ArraySize(all_dates);
   if(total_d == 0)
      return "";

   datetime t_chart = iTime(_Symbol, _Period, 0);
   if(t_chart <= 0) t_chart = TimeCurrent();
   if(t_chart <= 0) t_chart = TimeLocal();
   string ref_iso = DateIsoFromTime(t_chart);

   // Filtra datas <= ultima barra do grafico (se houver); senao usa as mais recentes disponiveis
   string valid_dates[];
   for(int i = 0; i < total_d; i++)
     {
      if(all_dates[i] <= ref_iso)
        {
         int k = ArraySize(valid_dates);
         ArrayResize(valid_dates, k + 1, 64);
         valid_dates[k] = all_dates[i];
        }
     }
   if(ArraySize(valid_dates) == 0)
     {
      ArrayCopy(valid_dates, all_dates);
     }

   int nv = ArraySize(valid_dates);
   int show_days = MathMax(1, MathMin(InpHistoryDays, nv));
   int start_di  = nv - show_days;
   string latest_day = valid_dates[nv - 1];

   int obj_id = 0;
   SL3AdaptRec latest_adp;
   int latest_w_cnt = 0;
   bool latest_used_d1 = false;

   for(int di = start_di; di < nv; di++)
     {
      string d_iso = valid_dates[di];
      bool is_latest = (d_iso == latest_day);

      SL3AdaptRec adp;
      FindAdaptForDate(adapts, d_iso, adp);

      bool used_d1_close = false;
      double open_0900 = FindSessionAnchorPrevClose(d_iso, walls, used_d1_close);
      datetime t_start = IsoToDateTime(d_iso, "09:00");
      datetime t_end   = IsoToDateTime(d_iso, "17:30");
      datetime t_box_r = is_latest ? (t_end + 3600) : t_end;
      datetime t_lbl   = is_latest ? (t_end - 900)  : (t_start + 3600);

      double max_dist = 1.6 * MathMax(adp.range_20d_pts, 1800.0);
      int day_cnt = 0;

      for(int wi = 0; wi < ArraySize(walls); wi++)
        {
         if(walls[wi].date != d_iso)
            continue;
         double raw_px = walls[wi].price;
         int    wd     = walls[wi].width;
         if(open_0900 > 0.0 && MathAbs(raw_px - open_0900) > max_dist)
            continue;

         day_cnt++;
         bool is_buy = (raw_px <= open_0900);
         bool shifted = (adp.high_vol && wd == 2);
         double entry_px = raw_px;
         if(shifted)
            entry_px = is_buy ? (raw_px - adp.ext_shift_pts) : (raw_px + adp.ext_shift_pts);
         entry_px = TickRound5(entry_px);

         double hw = adp.half_width_pts;
         double z_lo = TickRound5(MathMin(raw_px, entry_px) - (shifted ? 0.55 * hw : hw));
         double z_hi = TickRound5(MathMax(raw_px, entry_px) + (shifted ? 0.55 * hw : hw));

         // 1. Caixa sombreada da Zona de Reversao
         if(InpShowZones)
           {
            color box_clr = is_buy ? ((wd >= 3) ? C'18,46,72' : C'16,52,40')
                                   : ((wd >= 3) ? C'62,24,48' : C'64,30,22');
            DrawRectBox(StringFormat("MW_L3Z_BOX_%d", obj_id++), t_start, z_hi, t_box_r, z_lo, box_clr);
           }

         // 2. Linha pontilhada da Wall original se W2 estiver deslocada em Alta Vol
         if(shifted)
           {
            color raw_clr = is_buy ? C'75,155,120' : C'175,105,80';
            DrawTrendSeg(StringFormat("MW_L3Z_RAW_%d", obj_id++), t_start, TickRound5(raw_px), t_box_r, TickRound5(raw_px),
                         raw_clr, 1, STYLE_DOT, StringFormat("[%s] Wall W2 Original @ %.0f", d_iso, raw_px));
           }

         // 3. Linha principal de Entrada Limit L3
         color ent_clr = is_buy ? ((wd >= 3) ? C'60,185,255' : C'55,225,145')
                                : ((wd >= 3) ? C'255,110,165' : C'255,155,60');
         string dir_lbl = is_buy ? "BUY LIMIT" : "SELL LIMIT";
         string tier_lbl = shifted ? "W2-HV" : StringFormat("W%d", wd);
         string tip_ent = StringFormat("[%s] L3 %s (%s) @ %.0f | SL/TP=%.0f pts",
                                       d_iso, dir_lbl, tier_lbl, entry_px, adp.adapt_thr_pts);

         DrawTrendSeg(StringFormat("MW_L3Z_ENT_%d", obj_id++), t_start, entry_px, t_box_r, entry_px,
                      ent_clr, 2, STYLE_SOLID, tip_ent);

         if(is_latest)
           {
            // HLINE no dia mais recente exibe a etiqueta de preco no eixo direito
            string hname = StringFormat("MW_L3Z_HL_%d", obj_id++);
            ObjectCreate(0, hname, OBJ_HLINE, 0, 0, entry_px);
            ObjectSetInteger(0, hname, OBJPROP_COLOR, ent_clr);
            ObjectSetInteger(0, hname, OBJPROP_WIDTH, 1);
            ObjectSetInteger(0, hname, OBJPROP_STYLE, STYLE_DASHDOT);
            ObjectSetInteger(0, hname, OBJPROP_BACK, true);
            ObjectSetInteger(0, hname, OBJPROP_SELECTABLE, false);
            ObjectSetString(0, hname, OBJPROP_TOOLTIP, tip_ent);

            // 4. Linha discreta do Buffer de Armacao (+-100 pts)
            if(InpShowApproachLine)
              {
               double buf_px = TickRound5(is_buy ? (entry_px + InpApproachBufPts) : (entry_px - InpApproachBufPts));
               DrawTrendSeg(StringFormat("MW_L3Z_BUF_%d", obj_id++), t_start, buf_px, t_box_r, buf_px,
                            C'95,120,150', 1, STYLE_DOT,
                            StringFormat("Armacao %s: fechar M1 %s %.0f", dir_lbl, (is_buy ? ">=" : "<="), buf_px));
              }
           }

         // 5. Etiqueta de texto no nivel
         if(InpShowLabels && (is_latest || MathAbs(raw_px - open_0900) <= adp.range_20d_pts))
           {
            string tname = StringFormat("MW_L3Z_TXT_%d", obj_id++);
            string ltxt = StringFormat(" %s %s %.0f (SL/TP %.0f)", dir_lbl, tier_lbl, entry_px, adp.adapt_thr_pts);
            ObjectCreate(0, tname, OBJ_TEXT, 0, t_lbl, entry_px);
            ObjectSetString(0, tname, OBJPROP_TEXT, ltxt);
            ObjectSetInteger(0, tname, OBJPROP_COLOR, ent_clr);
            ObjectSetInteger(0, tname, OBJPROP_FONTSIZE, InpFontSize);
            ObjectSetString(0, tname, OBJPROP_FONT, "Consolas");
            ObjectSetInteger(0, tname, OBJPROP_ANCHOR, is_buy ? ANCHOR_LEFT_LOWER : ANCHOR_LEFT_UPPER);
            ObjectSetInteger(0, tname, OBJPROP_SELECTABLE, false);
            ObjectSetInteger(0, tname, OBJPROP_HIDDEN, true);
           }
        }

      if(is_latest)
        {
         latest_adp = adp;
         latest_w_cnt = day_cnt;
         latest_used_d1 = used_d1_close;
        }
     }

   DrawCardPanel(latest_day, latest_adp, latest_w_cnt, latest_used_d1);
   ChartRedraw(0);
   return latest_day;
  }

int OnInit()
  {
   SetIndexBuffer(0, g_dummy_buf, INDICATOR_CALCULATIONS);
   IndicatorSetString(INDICATOR_SHORTNAME, "MagicWalls L3 Zones (W2/W3)");
   ChartSetInteger(0, CHART_SCALEFIX, false);
   g_drawn_last_date = RenderL3Zones();
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason)
  {
   ObjectsDeleteAll(0, "MW_L3Z_");
   ChartRedraw(0);
  }

int OnCalculate(const int rates_total,
                const int prev_calculated,
                const datetime &time[],
                const double &open[],
                const double &high[],
                const double &low[],
                const double &close[],
                const long &tick_volume[],
                const long &volume[],
                const int &spread[])
  {
   if(rates_total <= 0)
      return 0;

   datetime t_last = time[rates_total - 1];
   if(t_last <= 0) t_last = TimeCurrent();
   string d_now = DateIsoFromTime(t_last);
   long m1 = FileGetInteger("magicwalls_gex_win_daily.csv", FILE_MODIFY_DATE, true);
   long m2 = FileGetInteger("magicwalls_adaptive_win_daily.csv", FILE_MODIFY_DATE, true);

   if(prev_calculated == 0 || d_now != g_drawn_last_date || m1 != g_last_gex_mtime || m2 != g_last_adp_mtime)
     {
      string drawn = RenderL3Zones();
      if(drawn != "")
         g_drawn_last_date = drawn;
     }
   return(rates_total);
  }
//+------------------------------------------------------------------+
