//+------------------------------------------------------------------+
//|                                    MagicWalls_Fluxo_8020_Ind.mq5 |
//|  Magic Walls — Indicador Visual Fluxo 80/20 MT5 Puro (Causal)    |
//|  80% Absorção Kyle-Wyckoff + 20% Saldo de Agressão (CopyTicks)   |
//|  Plota Onda 80/20 (Histograma 4 cores) + Impulso 3b (Linha)      |
//+------------------------------------------------------------------+
#property copyright "Magic Walls"
#property description "Fluxo 100% MT5 Puro: 80% Absorcao Wyckoff + 20% Delta Agressao (CopyTicksRange). Reinicia a cada pregao."
#property version   "1.00"
#property indicator_separate_window
#property indicator_buffers 7
#property indicator_plots   2

// Plot 1: Onda Fluxo 80/20 (Histograma 4 cores: alta forte/fraca, baixa forte/fraca)
#property indicator_label1  "Onda Fluxo 80/20"
#property indicator_type1   DRAW_COLOR_HISTOGRAM
#property indicator_color1  C'32,208,136', C'18,110,74', C'245,84,98', C'138,44,54'
#property indicator_style1  STYLE_SOLID
#property indicator_width1  3

// Plot 2: Impulso 3 Barras (Imp3 80/20 — gatilho rapido / EST-07 UC)
#property indicator_label2  "Impulso 3b (80/20)"
#property indicator_type2   DRAW_LINE
#property indicator_color2  clrGold
#property indicator_style2  STYLE_SOLID
#property indicator_width2  1

#property indicator_level1  0.0
#property indicator_levelcolor C'90,105,125'
#property indicator_levelstyle STYLE_DOT

input int    InpHistoryDays    = 3;     // Dias de Historico para Calcular CopyTicks (1..10)
input bool   InpShowImp3Line   = true;  // Mostrar Linha do Impulso 3b (Dourado)
input bool   InpShowHudLabel   = true;  // Mostrar Leitura Numerica na Subjanela
input double InpWeightWyckoff  = 0.80;  // Peso Absorcao Wyckoff (Padrao: 0.80)
input double InpWeightDelta    = 0.20;  // Peso Saldo Agressao Delta (Padrao: 0.20)
input int    InpLiveThrottleMs = 400;   // Intervalo Minimo Atualizacao Barra Aberta (ms)

// Buffers de plotagem
double ExtWaveBuf[];
double ExtWaveClr[];
double ExtImp3Buf[];

// Buffers internos de cache causal (evita re-chamar CopyTicks em barras ja fechadas)
double ExtForceBuf[];
double ExtBuyVolBuf[];
double ExtSellVolBuf[];
double ExtCachedBarBuf[]; // 1.0 quando barra fechada ja foi lida via CopyTicksRange

string g_obj_hud = "MW_IND_FLX8020_HUD";
ulong  g_last_live_ms = 0;

int DayKey(datetime t)
  {
   MqlDateTime dt;
   TimeToStruct(t, dt);
   return dt.year * 10000 + dt.mon * 100 + dt.day;
  }

void FetchBarBuySell(datetime bar_time, int tf_sec, double fallback_vol, double &bv, double &sv)
  {
   bv = 0.0;
   sv = 0.0;
   MqlTick ticks[];
   ulong from_ms = (ulong)bar_time * 1000;
   ulong to_ms   = from_ms + (ulong)tf_sec * 1000 - 1;
   int n = CopyTicksRange(_Symbol, ticks, COPY_TICKS_TRADE, from_ms, to_ms);
   if(n > 0)
     {
      for(int i = 0; i < n; i++)
        {
         double v = (ticks[i].volume > 0) ? (double)ticks[i].volume : 1.0;
         bool is_b = (ticks[i].flags & TICK_FLAG_BUY) != 0;
         bool is_s = (ticks[i].flags & TICK_FLAG_SELL) != 0;
         if(is_b && !is_s)      bv += v;
         else if(is_s && !is_b) sv += v;
        }
      if(bv + sv > 0.0)
         return;
     }
   // Fallback limpo caso a corretora nao forneca flags em barras antigas
   bv = fallback_vol * 0.5;
   sv = fallback_vol * 0.5;
  }

void UpdateHudLabel(int subwin, double wave, double imp3, double delta, double phi_wyk)
  {
   if(!InpShowHudLabel || subwin < 0)
      return;
   if(ObjectFind(0, g_obj_hud) < 0)
     {
      ObjectCreate(0, g_obj_hud, OBJ_LABEL, subwin, 0, 0);
      ObjectSetInteger(0, g_obj_hud, OBJPROP_CORNER, CORNER_LEFT_UPPER);
      ObjectSetInteger(0, g_obj_hud, OBJPROP_XDISTANCE, 10);
      ObjectSetInteger(0, g_obj_hud, OBJPROP_YDISTANCE, 18);
      ObjectSetString(0, g_obj_hud, OBJPROP_FONT, "Consolas");
      ObjectSetInteger(0, g_obj_hud, OBJPROP_FONTSIZE, 8);
      ObjectSetInteger(0, g_obj_hud, OBJPROP_SELECTABLE, false);
      ObjectSetInteger(0, g_obj_hud, OBJPROP_HIDDEN, true);
     }
   string txt = StringFormat("FLUXO 80/20 MT5 | Wave: %+.0f | Imp3: %+.0f | Delta: %+.0f | Wyk: %+.0f",
                             wave, imp3, delta, phi_wyk);
   color clr = (wave >= 0.0) ? C'60,225,155' : C'250,105,115';
   ObjectSetString(0, g_obj_hud, OBJPROP_TEXT, txt);
   ObjectSetInteger(0, g_obj_hud, OBJPROP_COLOR, clr);
  }

int OnInit()
  {
   SetIndexBuffer(0, ExtWaveBuf,      INDICATOR_DATA);
   SetIndexBuffer(1, ExtWaveClr,      INDICATOR_COLOR_INDEX);
   SetIndexBuffer(2, ExtImp3Buf,      INDICATOR_DATA);
   SetIndexBuffer(3, ExtForceBuf,     INDICATOR_CALCULATIONS);
   SetIndexBuffer(4, ExtBuyVolBuf,    INDICATOR_CALCULATIONS);
   SetIndexBuffer(5, ExtSellVolBuf,   INDICATOR_CALCULATIONS);
   SetIndexBuffer(6, ExtCachedBarBuf, INDICATOR_CALCULATIONS);

   PlotIndexSetDouble(0, PLOT_EMPTY_VALUE, EMPTY_VALUE);
   PlotIndexSetDouble(1, PLOT_EMPTY_VALUE, EMPTY_VALUE);
   if(!InpShowImp3Line)
      PlotIndexSetInteger(1, PLOT_DRAW_TYPE, DRAW_NONE);

   IndicatorSetString(INDICATOR_SHORTNAME, "MagicWalls Fluxo 80/20 MT5");
   IndicatorSetInteger(INDICATOR_DIGITS, 0);
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason)
  {
   ObjectDelete(0, g_obj_hud);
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
   if(rates_total < 3)
      return 0;

   // Throttle na barra aberta [rates_total - 1] para evitar carga de CPU por tick
   if(prev_calculated == rates_total)
     {
      ulong now_ms = GetTickCount64();
      if(now_ms - g_last_live_ms < (ulong)MathMax(100, InpLiveThrottleMs))
         return rates_total;
      g_last_live_ms = now_ms;
     }

   int tf_sec = PeriodSeconds(_Period);
   if(tf_sec <= 0) tf_sec = 300;
   double tick_sz = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   if(tick_sz <= 0.0) tick_sz = _Point;

   // Determina inicio da janela dos ultimos N pregoes
   int days_to_keep = MathMax(1, MathMin(15, InpHistoryDays));
   int start_idx = rates_total - 1;
   int seen_days = 1;
   int last_dk = DayKey(time[start_idx]);
   while(start_idx > 0)
     {
      int dk = DayKey(time[start_idx - 1]);
      if(dk != last_dk)
        {
         if(seen_days >= days_to_keep)
            break;
         seen_days++;
         last_dk = dk;
        }
      start_idx--;
     }

   // Limpa barras fora da janela na primeira passagem
   if(prev_calculated == 0)
     {
      for(int i = 0; i < start_idx; i++)
        {
         ExtWaveBuf[i]      = EMPTY_VALUE;
         ExtWaveClr[i]      = 0.0;
         ExtImp3Buf[i]      = EMPTY_VALUE;
         ExtForceBuf[i]     = 0.0;
         ExtBuyVolBuf[i]    = 0.0;
         ExtSellVolBuf[i]   = 0.0;
         ExtCachedBarBuf[i] = 0.0;
        }
     }

   // Recalcula a partir do inicio do dia da barra alterada (para EMA/cum exato da sessao)
   int calc_from = start_idx;
   if(prev_calculated > 0)
     {
      int cur_dk = DayKey(time[rates_total - 1]);
      calc_from = MathMax(start_idx, prev_calculated - 2);
      while(calc_from > start_idx && DayKey(time[calc_from - 1]) == cur_dk)
         calc_from--;
     }

   double cum_force = 0.0;
   double ema_f     = 0.0;
   double ema_s     = 0.0;
   int    cur_day   = -1;
   int    bar_in_day = 0;
   double last_delta = 0.0;
   double last_wyk   = 0.0;

   for(int i = calc_from; i < rates_total; i++)
     {
      int dk = DayKey(time[i]);
      if(dk != cur_day)
        {
         cur_day    = dk;
         bar_in_day = 0;
         cum_force  = 0.0;
         ema_f      = 0.0;
         ema_s      = 0.0;
        }

      bool is_live_bar = (i == rates_total - 1);
      double bv = 0.0, sv = 0.0;

      // Usa cache se barra fechada ja foi lida; re-le se for barra aberta ou recem-fechada
      if(!is_live_bar && ExtCachedBarBuf[i] == 1.0 && prev_calculated > 0 && i < prev_calculated - 1)
        {
         bv = ExtBuyVolBuf[i];
         sv = ExtSellVolBuf[i];
        }
      else
        {
         double fb = (volume[i] > 0) ? (double)volume[i] : (double)tick_volume[i];
         FetchBarBuySell(time[i], tf_sec, fb, bv, sv);
         ExtBuyVolBuf[i]    = bv;
         ExtSellVolBuf[i]   = sv;
         ExtCachedBarBuf[i] = is_live_bar ? 0.0 : 1.0;
        }

      double o = open[i], h = high[i], l = low[i], c = close[i];
      double rng = MathMax(h - l, tick_sz);
      double lw  = MathMax(0.0, MathMin(o, c) - l);
      double uw  = MathMax(0.0, h - MathMax(o, c));

      double abs_buy  = sv * ((c - l) / rng) * (0.80 + 1.40 * (lw / rng));
      double abs_sell = bv * ((h - c) / rng) * (0.80 + 1.40 * (uw / rng));
      double phi_wyk  = MathRound(abs_buy - abs_sell);
      double delta    = bv - sv;
      double force    = MathRound(InpWeightWyckoff * phi_wyk + InpWeightDelta * delta);

      ExtForceBuf[i] = force;
      double f1 = (bar_in_day >= 1) ? ExtForceBuf[i - 1] : force;
      double f2 = (bar_in_day >= 2) ? ExtForceBuf[i - 2] : f1;
      double imp3 = MathRound(0.45 * force + 0.35 * f1 + 0.20 * f2);

      cum_force += force;
      if(bar_in_day == 0)
        {
         ema_f = cum_force;
         ema_s = cum_force;
        }
      else
        {
         ema_f = 0.50 * cum_force + 0.50 * ema_f;
         ema_s = (2.0 / 11.0) * cum_force + (9.0 / 11.0) * ema_s;
        }

      double wave = MathRound(0.55 * (ema_f - ema_s) + 0.45 * imp3);
      ExtWaveBuf[i] = wave;
      ExtImp3Buf[i] = InpShowImp3Line ? imp3 : EMPTY_VALUE;

      double prev_w = (bar_in_day >= 1) ? ExtWaveBuf[i - 1] : 0.0;
      if(wave >= 0.0)
         ExtWaveClr[i] = (wave >= prev_w) ? 0.0 : 1.0;
      else
         ExtWaveClr[i] = (wave <= prev_w) ? 2.0 : 3.0;

      last_delta = delta;
      last_wyk   = phi_wyk;
      bar_in_day++;
     }

   int subwin = ChartWindowFind(0, "MagicWalls Fluxo 80/20 MT5");
   UpdateHudLabel(subwin, ExtWaveBuf[rates_total - 1], ExtImp3Buf[rates_total - 1], last_delta, last_wyk);

   return rates_total;
  }
//+------------------------------------------------------------------+
