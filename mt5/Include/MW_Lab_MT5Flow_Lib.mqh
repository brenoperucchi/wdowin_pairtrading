//+------------------------------------------------------------------+
//|                                          MW_Lab_MT5Flow_Lib.mqh  |
//|     Magic Walls Lab — Biblioteca Causal 100% MT5 Puro            |
//|     Fluxo 80/20 (CopyTicks Live / CSV Tester), NWE 40/30/50/100, |
//|     VWAP Intraday, ATR14 Wilder, Walls GEX + Tiers, Execução     |
//+------------------------------------------------------------------+
#ifndef __MW_LAB_MT5FLOW_LIB_MQH__
#define __MW_LAB_MT5FLOW_LIB_MQH__

#include <Trade\Trade.mqh>
#include <MagicWalls_SafetyGuard.mqh>

struct SMWWallLevel
  {
   double price;
   double tier;   // 0.5=MidWall, 1.0=LEVE, 2.0=MEDIA/GammaFlip, 3.0=FORTE/MaxGamma/MinGamma
   string type;
  };

struct SMWFlowRec
  {
   long   key;    // YYYYMMDD * 10000 + HHMM
   double bv;
   double sv;
  };

struct SMWBarState
  {
   datetime bar_time;
   int      tmin;
   double   open, high, low, close;
   double   buy_vol, sell_vol, delta;
   double   phi_wyk, force, imp3, wave;
   double   wave_z, force_z;
   double   atr14;
   double   vwap, vwap_s5, vwap_s6;
   double   nwe_c, nwe_u, nwe_l, nwe_slope, nwe_band_pos;
   double   nwe30_c, nwe30_u, nwe30_l;
   double   nwe50_c, nwe50_u, nwe50_l, nwe50_band_pos;
   double   nwe100_c, nwe100_u, nwe100_l;
   double   day_high, day_low;
   double   prev_day_high, prev_day_low;
  };

// ─────────────────────────────── Helpers Gerais ───────────────────────────────
inline double MW_RoundTick(double px, double tick)
  {
   if(tick <= 0.0) return px;
   return MathRound(px / tick) * tick;
  }

inline string MW_DateStr(datetime t)
  {
   MqlDateTime dt;
   TimeToStruct(t, dt);
   return StringFormat("%04d-%02d-%02d", dt.year, dt.mon, dt.day);
  }

inline int MW_TimeMin(datetime t)
  {
   MqlDateTime dt;
   TimeToStruct(t, dt);
   return dt.hour * 60 + dt.min;
  }

inline long MW_BarKey(datetime t)
  {
   MqlDateTime dt;
   TimeToStruct(t, dt);
   return ((long)dt.year * 10000 + (long)dt.mon * 100 + (long)dt.day) * 10000 + (long)dt.hour * 100 + (long)dt.min;
  }

inline double MW_TodayDayKey()
  {
   MqlDateTime dt;
   TimeToStruct(TimeCurrent(), dt);
   return (double)(dt.year * 10000 + dt.mon * 100 + dt.day);
  }

inline bool MW_IsDailyStopBlocked(bool is_win)
  {
   if(MQLInfoInteger(MQL_TESTER))
      return false;
   double today_k = MW_TodayDayKey();
   if(GlobalVariableCheck("MW_DAILY_STOP_GLOBAL") && MathAbs(GlobalVariableGet("MW_DAILY_STOP_GLOBAL") - today_k) < 0.5)
      return true;
   string sub_gv = is_win ? "MW_DAILY_STOP_WIN" : "MW_DAILY_STOP_WDO";
   if(GlobalVariableCheck(sub_gv) && MathAbs(GlobalVariableGet(sub_gv) - today_k) < 0.5)
      return true;
   return false;
  }

inline double MW_DateStrKey(const string dstr)
  {
   if(StringLen(dstr) < 10) return 0.0;
   long y = StringToInteger(StringSubstr(dstr, 0, 4));
   long m = StringToInteger(StringSubstr(dstr, 5, 2));
   long d = StringToInteger(StringSubstr(dstr, 8, 2));
   if(y <= 0 || m <= 0 || d <= 0) return 0.0;
   return (double)(y * 10000 + m * 100 + d);
  }

inline int MW_LoadDailyIntGV(const string prefix, ulong magic, const string dstr)
  {
   if(MQLInfoInteger(MQL_TESTER)) return -1;
   double dk = MW_DateStrKey(dstr);
   if(dk <= 0.0) return -1;
   string ms = IntegerToString((long)magic);
   string k_dt  = prefix + "_DT_" + ms;
   string k_val = prefix + "_" + ms;
   if(!GlobalVariableCheck(k_dt) || !GlobalVariableCheck(k_val)) return -1;
   if(MathAbs(GlobalVariableGet(k_dt) - dk) >= 0.5) return -1;
   return (int)MathRound(GlobalVariableGet(k_val));
  }

inline void MW_SaveDailyIntGV(const string prefix, ulong magic, const string dstr, int val)
  {
   if(MQLInfoInteger(MQL_TESTER)) return;
   double dk = MW_DateStrKey(dstr);
   if(dk <= 0.0) return;
   string ms = IntegerToString((long)magic);
   GlobalVariableSet(prefix + "_DT_" + ms, dk);
   GlobalVariableSet(prefix + "_" + ms, (double)val);
  }

inline void MW_ClearDailyIntGV(const string prefix, ulong magic)
  {
   if(MQLInfoInteger(MQL_TESTER)) return;
   string ms = IntegerToString((long)magic);
   string k_dt  = prefix + "_DT_" + ms;
   string k_val = prefix + "_" + ms;
   if(GlobalVariableCheck(k_dt))  GlobalVariableDel(k_dt);
   if(GlobalVariableCheck(k_val)) GlobalVariableDel(k_val);
  }

inline long MW_ParseKey(string dstr, string tstr)
  {
   // dstr = YYYY-MM-DD, tstr = HH:MM
   if(StringLen(dstr) < 10 || StringLen(tstr) < 5) return 0;
   long y = StringToInteger(StringSubstr(dstr, 0, 4));
   long m = StringToInteger(StringSubstr(dstr, 5, 2));
   long d = StringToInteger(StringSubstr(dstr, 8, 2));
   long h = StringToInteger(StringSubstr(tstr, 0, 2));
   long mn= StringToInteger(StringSubstr(tstr, 3, 2));
   return (y * 10000 + m * 100 + d) * 10000 + h * 100 + mn;
  }

// ─────────────────────────────── Fluxo M5 (Tester CSV / Live CopyTicks) ───────────────────────────────
class CMWFlowHistory
  {
private:
   SMWFlowRec m_recs[];
   int        m_count;
   bool       m_loaded;
   bool       m_is_win;
   bool       m_exclude_auction;

public:
   CMWFlowHistory() : m_count(0), m_loaded(false), m_is_win(true), m_exclude_auction(true) {}

   void SetExcludeAuction(bool v) { m_exclude_auction = v; }

   bool Load(bool is_win)
     {
      m_is_win = is_win;
      if(!MQLInfoInteger(MQL_TESTER))
        {
         m_loaded = true;
         return true;
        }
      string fn = is_win ? "magicwalls_flow_m5_win_history.csv" : "magicwalls_flow_m5_wdo_history.csv";
      int h = FileOpen(fn, FILE_COMMON | FILE_READ | FILE_TXT | FILE_ANSI);
      if(h == INVALID_HANDLE)
        {
         PrintFormat("[MW_LAB] ERRO: Nao abriu %s em Common\\Files (err=%d)", fn, GetLastError());
         return false;
        }
      ArrayResize(m_recs, 30000);
      m_count = 0;
      bool first = true;
      while(!FileIsEnding(h))
        {
         string line = FileReadString(h);
         if(first) { first = false; continue; }
         if(StringLen(line) < 12) continue;
         string parts[];
         if(StringSplit(line, ';', parts) < 4) continue;
         long k = MW_ParseKey(parts[0], parts[1]);
         if(k <= 0) continue;
         if(m_count >= ArraySize(m_recs)) ArrayResize(m_recs, ArraySize(m_recs) + 10000);
         m_recs[m_count].key = k;
         m_recs[m_count].bv  = StringToDouble(parts[2]);
         m_recs[m_count].sv  = StringToDouble(parts[3]);
         m_count++;
        }
      FileClose(h);
      ArrayResize(m_recs, m_count);
      m_loaded = (m_count > 0);
      return m_loaded;
     }

   bool GetBuySellVol(string sym, datetime bar_time, double fallback_vol, double &bv, double &sv)
     {
      bv = 0.0; sv = 0.0;
      if(MQLInfoInteger(MQL_TESTER))
        {
         long k = MW_BarKey(bar_time);
         int lo = 0, hi = m_count - 1;
         while(lo <= hi)
           {
            int mid = (lo + hi) >> 1;
            if(m_recs[mid].key == k)
              {
               bv = m_recs[mid].bv;
               sv = m_recs[mid].sv;
               return true;
              }
            if(m_recs[mid].key < k) lo = mid + 1;
            else hi = mid - 1;
           }
         // Fallback se data > 2026-12-02 (fora do dataset_224d)
         bv = fallback_vol * 0.5;
         sv = fallback_vol * 0.5;
         return false;
        }

      // Live / Demo: 100% MT5 Puro via CopyTicksRange (sem leilao por padrao, alinhado ao BT 11b)
      int tmin = MW_TimeMin(bar_time);
      if(m_exclude_auction && m_is_win && tmin >= 1105)
        {
         bv = 0.0; sv = 0.0;
         return true;
        }

      MqlTick ticks[];
      ulong from_ms = (ulong)bar_time * 1000;
      ulong to_ms   = from_ms + 300000 - 1;
      int n = CopyTicksRange(sym, ticks, COPY_TICKS_TRADE, from_ms, to_ms);
      if(n > 0)
        {
         long skip_open_ms = -1;
         if(m_exclude_auction && tmin == 540)
           {
            for(int i = 0; i < n; i++)
              {
               long ms = (long)ticks[i].time_msc;
               if(skip_open_ms < 0 || ms < skip_open_ms)
                  skip_open_ms = ms;
              }
           }
         for(int i = 0; i < n; i++)
           {
            if(skip_open_ms >= 0 && (long)ticks[i].time_msc == skip_open_ms)
               continue;
            double v = (ticks[i].volume_real > 0.0) ? ticks[i].volume_real : ((ticks[i].volume > 0) ? (double)ticks[i].volume : 1.0);
            bool is_b = (ticks[i].flags & TICK_FLAG_BUY) != 0;
            bool is_s = (ticks[i].flags & TICK_FLAG_SELL) != 0;
            if(is_b && !is_s) bv += v;
            else if(is_s && !is_b) sv += v;
           }
         if(bv + sv > 0.0 || skip_open_ms >= 0) return true;
        }
      bv = fallback_vol * 0.5;
      sv = fallback_vol * 0.5;
      return false;
     }
  };

// ─────────────────────────────── Walls GEX + Tiers + GammaFlip ───────────────────────────────
class CMWWallsHistory
  {
private:
   struct SAllRow { string dt; string tp; double px; double tier; };
   SAllRow m_all[];
   int     m_all_n;
   bool    m_is_win;
   string  m_cur_date;
   long    m_last_daily_mtime;
   string  m_last_warn_date;
   ulong   m_last_open_attempt_ms;

   bool IsDateToken(const string s) const
     {
      return (StringLen(s) == 10 && StringSubstr(s, 4, 1) == "-" && StringSubstr(s, 7, 1) == "-");
     }

public:
   SMWWallLevel m_walls[];
   int          m_n;
   double       m_gamma_flip;
   double       m_max_gamma;
   double       m_min_gamma;

   CMWWallsHistory() : m_all_n(0), m_is_win(true), m_cur_date(""), m_last_daily_mtime(0), m_last_warn_date(""), m_last_open_attempt_ms(0), m_n(0), m_gamma_flip(0.0), m_max_gamma(0.0), m_min_gamma(0.0) {}

   bool Init(bool is_win)
     {
      m_is_win = is_win;
      if(!MQLInfoInteger(MQL_TESTER)) return true;
      string fn = is_win ? "magicwalls_walls_tier_win_history.csv" : "magicwalls_walls_tier_wdo_history.csv";
      int h = FileOpen(fn, FILE_COMMON | FILE_READ | FILE_TXT | FILE_ANSI);
      if(h == INVALID_HANDLE)
        {
         // Fallback para magicwalls_gex_{win|wdo}_history.csv
         fn = is_win ? "magicwalls_gex_win_history.csv" : "magicwalls_gex_wdo_history.csv";
         h = FileOpen(fn, FILE_COMMON | FILE_READ | FILE_TXT | FILE_ANSI);
         if(h == INVALID_HANDLE) return false;
        }
      ArrayResize(m_all, 12000);
      m_all_n = 0;
      bool first = true;
      while(!FileIsEnding(h))
        {
         string line = FileReadString(h);
         if(first) { first = false; continue; }
         if(StringLen(line) < 12) continue;
         string p[];
         if(StringSplit(line, ';', p) < 4) continue;
         if(m_all_n >= ArraySize(m_all)) ArrayResize(m_all, ArraySize(m_all) + 5000);
         m_all[m_all_n].dt   = p[0];
         m_all[m_all_n].tp   = p[1];
         m_all[m_all_n].px   = StringToDouble(p[2]);
         m_all[m_all_n].tier = StringToDouble(p[3]);
         if(m_all[m_all_n].tp == "MidWall" && m_all[m_all_n].tier > 0.6) m_all[m_all_n].tier = 0.5;
         if((m_all[m_all_n].tp == "MaxGamma" || m_all[m_all_n].tp == "MinGamma") && m_all[m_all_n].tier < 2.5) m_all[m_all_n].tier = 3.0;
         m_all_n++;
        }
      FileClose(h);
      ArrayResize(m_all, m_all_n);
      return (m_all_n > 0);
     }

   void LoadDate(string dstr)
     {
      string daily_fn = m_is_win ? "magicwalls_gex_win_daily.csv" : "magicwalls_gex_wdo_daily.csv";
      long cur_mtime = MQLInfoInteger(MQL_TESTER) ? 0 : FileGetInteger(daily_fn, FILE_MODIFY_DATE, true);
      if(dstr == m_cur_date && (MQLInfoInteger(MQL_TESTER) || (cur_mtime == m_last_daily_mtime && m_n > 0))) return;
      if(!MQLInfoInteger(MQL_TESTER) && dstr == m_cur_date && m_n == 0 && cur_mtime == m_last_daily_mtime &&
         m_last_open_attempt_ms > 0 && (GetTickCount64() - m_last_open_attempt_ms) < 60000)
         return;
      if(!MQLInfoInteger(MQL_TESTER))
         m_last_open_attempt_ms = GetTickCount64();
      m_cur_date = dstr;
      m_last_daily_mtime = cur_mtime;
      m_n = 0; m_gamma_flip = 0.0; m_max_gamma = 0.0; m_min_gamma = 0.0;
      ArrayResize(m_walls, 64);

      if(MQLInfoInteger(MQL_TESTER))
        {
         for(int i = 0; i < m_all_n; i++)
           {
            if(m_all[i].dt != dstr) continue;
            string tp = m_all[i].tp;
            double px = m_all[i].px;
            double tr = m_all[i].tier;
            if(px <= 0.0) continue;
            if(tp == "GammaFlip") { m_gamma_flip = px; continue; }
            if(tp == "MaxGamma")  m_max_gamma = px;
            if(tp == "MinGamma")  m_min_gamma = px;
            if(m_n >= ArraySize(m_walls)) ArrayResize(m_walls, ArraySize(m_walls) + 32);
            m_walls[m_n].price = px;
            m_walls[m_n].tier  = tr;
            m_walls[m_n].type  = tp;
            m_n++;
           }
        }
      else
        {
         int h = FileOpen(daily_fn, FILE_COMMON | FILE_READ | FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_TXT | FILE_ANSI);
         bool opened = (h != INVALID_HANDLE);
         string stale_date = "";
         if(opened)
           {
            int idx_date = -1, idx_type = -1, idx_price = -1, idx_tier = -1;
            bool header_checked = false;
            while(!FileIsEnding(h))
              {
               string line = FileReadString(h);
               StringTrimLeft(line);
               StringTrimRight(line);
               if(StringLen(line) < 3) continue;

               string p[];
               int np = StringSplit(line, ';', p);
               if(np < 2) continue;
               for(int k = 0; k < np; k++)
                 {
                  StringTrimLeft(p[k]);
                  StringTrimRight(p[k]);
                 }

               if(!header_checked)
                 {
                  header_checked = true;
                  bool looks_header = false;
                  for(int k = 0; k < np; k++)
                    {
                     string col = p[k];
                     StringToLower(col);
                     if(col == "session_date" || col == "date" || StringFind(col, "session_date") >= 0) { idx_date = k; looks_header = true; }
                     else if(col == "type")                     { idx_type = k; looks_header = true; }
                     else if(col == "price")                    { idx_price = k; looks_header = true; }
                     else if(col == "tier")                     { idx_tier = k; looks_header = true; }
                     else if(col == "width")                    { if(idx_tier < 0) idx_tier = k; looks_header = true; }
                    }
                  if(looks_header) continue;
                 }

               int col_date = idx_date, col_type = idx_type, col_price = idx_price, col_tier = idx_tier;
               if(col_type < 0 || col_price < 0)
                 {
                  if(np >= 5 && IsDateToken(p[0]) && IsDateToken(p[1]))
                    { col_date = 0; col_type = 2; col_price = 3; col_tier = 4; }
                  else if(np >= 4 && IsDateToken(p[0]))
                    { col_date = 0; col_type = 1; col_price = 2; col_tier = 3; }
                  else if(np >= 3)
                    { col_date = -1; col_type = 0; col_price = 1; col_tier = 2; }
                  else
                     continue;
                 }

               if(col_date >= 0 && col_date < np)
                 {
                  string row_date = p[col_date];
                  if(row_date != dstr)
                    {
                     if(stale_date == "") stale_date = row_date;
                     continue;
                    }
                 }

               if(col_type < 0 || col_type >= np || col_price < 0 || col_price >= np) continue;
               string tp = p[col_type];
               double px = StringToDouble(p[col_price]);
               double tr = (col_tier >= 0 && col_tier < np) ? StringToDouble(p[col_tier]) : 1.0;
               if(px <= 0.0) continue;
               if(tp == "GammaFlip") { m_gamma_flip = px; continue; }
               if(tp == "MaxGamma")  { m_max_gamma = px; tr = 3.0; }
               if(tp == "MinGamma")  { m_min_gamma = px; tr = 3.0; }
               if(tp == "MidWall")   tr = 0.5;
               if(m_n >= ArraySize(m_walls)) ArrayResize(m_walls, ArraySize(m_walls) + 32);
               m_walls[m_n].price = px;
               m_walls[m_n].tier  = tr;
               m_walls[m_n].type  = tp;
               m_n++;
              }
            FileClose(h);
           }

         if(m_n > 0)
           {
            PrintFormat("[MW_WALLS] %s (%s): %d walls | Flip=%.2f | MaxG=%.2f | MinG=%.2f",
                        daily_fn, dstr, m_n, m_gamma_flip, m_max_gamma, m_min_gamma);
           }
         else if(m_last_warn_date != dstr && MW_TimeMin(TimeCurrent()) >= 540)
           {
            m_last_warn_date = dstr;
            string why = !opened
                         ? "arquivo ausente em Common\\Files"
                         : (stale_date != "" ? StringFormat("data desatualizada (%s != %s)", stale_date, dstr) : "0 walls validas");
            string msg = StringFormat("[MW_WALLS ALERTA] %s (%s): %s — EA Lab operando sem Walls do dia!", daily_fn, dstr, why);
            Print(msg);
            Alert(msg);
           }
        }
      ArrayResize(m_walls, m_n);
      // Ordena por preço crescente
      for(int i = 0; i < m_n - 1; i++)
         for(int j = i + 1; j < m_n; j++)
            if(m_walls[j].price < m_walls[i].price)
              { SMWWallLevel tmp = m_walls[i]; m_walls[i] = m_walls[j]; m_walls[j] = tmp; }
     }

   bool AboveFlip(double close_px) const
     {
      if(m_gamma_flip <= 0.0) return true;
      return (close_px >= m_gamma_flip);
     }

   double NextWallDistATR(double px, int dir, double min_tier, double atr) const
     {
      if(atr <= 0.0) return 99.0;
      double best = 999999999.0;
      for(int i = 0; i < m_n; i++)
        {
         if(m_walls[i].tier < min_tier) continue;
         double d = (dir == 1) ? (m_walls[i].price - px) : (px - m_walls[i].price);
         if(d > 0.0 && d < best) best = d;
        }
      if(best > 900000000.0) return 99.0;
      return best / atr;
     }

   double NextWallPrice(double px, int dir, double min_tier) const
     {
      double best_d = 999999999.0;
      double best_p = 0.0;
      for(int i = 0; i < m_n; i++)
        {
         if(m_walls[i].tier < min_tier) continue;
         double d = (dir == 1) ? (m_walls[i].price - px) : (px - m_walls[i].price);
         if(d > 0.0 && d < best_d) { best_d = d; best_p = m_walls[i].price; }
        }
      return best_p;
     }

   double NextLevelTP(double entry, int dir, double min_tier, double fbuf, double atr, double sl_dist, double min_r, double cap_r, double tick) const
     {
      if(dir == 1)
        {
         for(int i = 0; i < m_n; i++)
           {
            if(m_walls[i].tier < min_tier || m_walls[i].price <= entry) continue;
            double cand = MW_RoundTick(m_walls[i].price - fbuf * atr, tick);
            double dist = cand - entry;
            if(dist >= min_r * sl_dist && dist <= 3.0 * sl_dist) return cand;
           }
        }
      else
        {
         for(int i = m_n - 1; i >= 0; i--)
           {
            if(m_walls[i].tier < min_tier || m_walls[i].price >= entry) continue;
            double cand = MW_RoundTick(m_walls[i].price + fbuf * atr, tick);
            double dist = entry - cand;
            if(dist >= min_r * sl_dist && dist <= 3.0 * sl_dist) return cand;
           }
        }
      return MW_RoundTick(entry + dir * cap_r * sl_dist, tick);
     }

   int WallPierceDir(double o, double h, double l, double c, double min_tier, bool is_win, double &out_px, double &out_tier) const
     {
      double tol = is_win ? 120.0 : 4.5;
      double rng = MathMax(h - l, 1e-6);
      double lw = (MathMin(o, c) - l) / rng;
      double uw = (h - MathMax(o, c)) / rng;
      double best_bt = 0.0, best_bp = 0.0;
      double best_st = 0.0, best_sp = 0.0;
      for(int i = 0; i < m_n; i++)
        {
         double wt = m_walls[i].tier;
         if(wt < min_tier) continue;
         double wp = m_walls[i].price;
         if(wp <= 0.0) continue;
         if((l < wp && wp <= c) || (MathAbs(l - wp) <= tol && c > o && lw >= 0.45))
           { if(wt > best_bt) { best_bt = wt; best_bp = wp; } }
         if((h > wp && wp >= c) || (MathAbs(h - wp) <= tol && c < o && uw >= 0.45))
           { if(wt > best_st) { best_st = wt; best_sp = wp; } }
        }
      out_px = 0.0; out_tier = 0.0;
      if(best_bt > 0.0 && best_st <= 0.0) { out_px = best_bp; out_tier = best_bt; return 1; }
      if(best_st > 0.0 && best_bt <= 0.0) { out_px = best_sp; out_tier = best_st; return -1; }
      if(best_bt > 0.0 && best_st > 0.0)
        {
         if(best_bt > best_st) { out_px = best_bp; out_tier = best_bt; return 1; }
         if(best_st > best_bt) { out_px = best_sp; out_tier = best_st; return -1; }
        }
      return 0;
     }

   // Tier de toque/proximidade de resistência (res_t) ou suporte (sup_t) para convergência do ativo par
   void BarTouchTiers(double h, double l, double c, bool is_win, double &res_t, double &sup_t) const
     {
      double tol = is_win ? 150.0 : 4.5;
      res_t = 0.0; sup_t = 0.0;
      for(int i = 0; i < m_n; i++)
        {
         double wp = m_walls[i].price;
         double wt = m_walls[i].tier;
         if(wp <= 0.0 || wt < 0.5) continue;
         // Resistência: preço tocou/aproximou por baixo ou furou para cima
         if(h >= wp - tol && l <= wp + tol)
           {
            if(c <= wp + tol && h >= wp - tol && wt > res_t) res_t = wt;
            if(c >= wp - tol && l <= wp + tol && wt > sup_t) sup_t = wt;
           }
        }
     }
  };

// ─────────────────────────────── Motor Causal de Sessão M5 ───────────────────────────────
class CMWSessionEngine
  {
private:
   bool     m_is_win;
   double   m_tick;
   string   m_cur_date;

   // Fluxo 80/20 acumulado na sessão
   double   m_cum_force;
   double   m_ema_f;
   double   m_ema_s;
   double   m_vwap_num;
   double   m_vwap_den;
   double   m_atr_sum;
   int      m_atr_cnt;
   double   m_atr_cur;

   // Rolling |wave| e |force| para normalização causal z
   double   m_abs_waves[];
   double   m_abs_forces[];

   // Histórico de closes multi-dia (warmup NWE)
   double   m_all_closes[];
   double   m_all_nwe_main[];

   double   CalcMedian(const double &arr[], int cnt)
     {
      if(cnt <= 0) return 1.0;
      double tmp[];
      ArrayResize(tmp, cnt);
      for(int i = 0; i < cnt; i++) tmp[i] = arr[i];
      ArraySort(tmp);
      double med = (cnt % 2 == 1) ? tmp[cnt / 2] : 0.5 * (tmp[cnt / 2 - 1] + tmp[cnt / 2]);
      return MathMax(med, 1.0);
     }

   void CalcNWE(const double &cl[], int n, int lb, double bw, double mult, int mae_lb,
                double &out_c, double &out_u, double &out_l, double &out_prev_c)
     {
      out_c = cl[n - 1]; out_u = out_c; out_l = out_c; out_prev_c = out_c;
      if(n <= 1) return;
      // Calcula últimos mae_lb + 2 centros (causal)
      int start_k = MathMax(0, n - mae_lb - 2);
      int m = n - start_k;
      double ctr[];
      ArrayResize(ctr, m);
      double denom2 = 2.0 * bw * bw;
      for(int j = 0; j < m; j++)
        {
         int t = start_k + j;
         int L = MathMin(t, lb - 1);
         double num = 0.0, den = 0.0;
         for(int k = 0; k <= L; k++)
           {
            double w = MathExp(-(double)(k * k) / denom2);
            num += w * cl[t - k];
            den += w;
           }
         ctr[j] = (den > 0.0) ? (num / den) : cl[t];
        }
      out_c = ctr[m - 1];
      out_prev_c = (m >= 2) ? ctr[m - 2] : out_c;
      int ml = MathMin(m, mae_lb + 1);
      double err_sum = 0.0;
      for(int j = m - ml; j < m; j++)
         err_sum += MathAbs(cl[start_k + j] - ctr[j]);
      double mae = (ml > 0) ? (err_sum / (double)ml) : 0.0;
      out_u = out_c + mult * mae;
      out_l = out_c - mult * mae;
     }

public:
   SMWBarState m_bars[];
   int         m_nb;

   CMWSessionEngine() : m_is_win(true), m_tick(5.0), m_cur_date(""), m_nb(0) {}

   void Init(bool is_win)
     {
      m_is_win = is_win;
      m_tick   = is_win ? 5.0 : 0.5;
      m_cur_date = "";
      m_nb = 0;
      ArrayResize(m_bars, 150);
      ArrayResize(m_abs_waves, 0);
      ArrayResize(m_abs_forces, 0);
      ArrayResize(m_all_closes, 0);
     }

   void WarmupClosesFromChart(string sym, datetime before_time)
     {
      MqlRates r[];
      int c = CopyRates(sym, PERIOD_M5, before_time + 1, 320, r);
      if(c <= 1) return;
      // r[0..c-1] ordem cronológica; remove a barra atual se == before_time
      int use = (r[c - 1].time >= before_time) ? c - 1 : c;
      int take = MathMin(use, 260);
      ArrayResize(m_all_closes, take);
      for(int i = 0; i < take; i++)
         m_all_closes[i] = r[use - take + i].close;
     }

   void ReplayTodayClosedBars(string sym, CMWFlowHistory &flow_hist, bool need_flow = true)
     {
      if(MQLInfoInteger(MQL_TESTER)) return;
      MqlRates r[];
      int c = CopyRates(sym, PERIOD_M5, 1, 140, r);
      if(c <= 0) return;
      string today = MW_DateStr(r[c - 1].time);
      int first_idx = c - 1;
      while(first_idx > 0 && MW_DateStr(r[first_idx - 1].time) == today)
         first_idx--;
      WarmupClosesFromChart(sym, r[first_idx].time);
      for(int i = first_idx; i < c; i++)
         OnClosedBar(sym, r[i], flow_hist, need_flow);
     }

   void OnClosedBar(string sym, const MqlRates &b, CMWFlowHistory &flow_hist, bool need_flow = true)
     {
      string dstr = MW_DateStr(b.time);
      if(dstr != m_cur_date)
        {
         m_cur_date = dstr;
         m_nb = 0;
         m_cum_force = 0.0; m_ema_f = 0.0; m_ema_s = 0.0;
         m_vwap_num = 0.0; m_vwap_den = 0.0;
         m_atr_sum = 0.0; m_atr_cnt = 0; m_atr_cur = 0.0;
         ArrayResize(m_abs_waves, 0);
         ArrayResize(m_abs_forces, 0);
         if(ArraySize(m_all_closes) < 50) WarmupClosesFromChart(sym, b.time);
        }

      // Append close to multi-day buffer (cap 320)
      int nc = ArraySize(m_all_closes);
      if(nc >= 320)
        {
         for(int i = 1; i < nc; i++) m_all_closes[i - 1] = m_all_closes[i];
         m_all_closes[nc - 1] = b.close;
        }
      else
        {
         ArrayResize(m_all_closes, nc + 1);
         m_all_closes[nc] = b.close;
         nc++;
        }

      double bv = 0.0, sv = 0.0;
      double fb_vol = (b.real_volume > 0) ? (double)b.real_volume : (double)b.tick_volume;
      if(need_flow)
         flow_hist.GetBuySellVol(sym, b.time, fb_vol, bv, sv);
      else
        {
         bv = fb_vol * 0.5;
         sv = fb_vol * 0.5;
        }

      // Fluxo 80/20 MT5 Puro (idêntico a core/div_wall_signal.py & phase9b)
      double rng = MathMax(b.high - b.low, m_tick);
      double lw  = MathMax(0.0, MathMin(b.open, b.close) - b.low);
      double uw  = MathMax(0.0, b.high - MathMax(b.open, b.close));
      double abs_buy  = sv * ((b.close - b.low) / rng) * (0.80 + 1.40 * (lw / rng));
      double abs_sell = bv * ((b.high - b.close) / rng) * (0.80 + 1.40 * (uw / rng));
      double phi_wyk  = MathRound(abs_buy - abs_sell);
      double delta    = bv - sv;
      double force    = MathRound(0.80 * phi_wyk + 0.20 * delta);

      double f1 = (m_nb >= 1) ? m_bars[m_nb - 1].force : force;
      double f2 = (m_nb >= 2) ? m_bars[m_nb - 2].force : f1;
      double imp3 = MathRound(0.45 * force + 0.35 * f1 + 0.20 * f2);

      m_cum_force += force;
      if(m_nb == 0) { m_ema_f = m_cum_force; m_ema_s = m_cum_force; }
      else
        {
         m_ema_f = 0.50 * m_cum_force + 0.50 * m_ema_f;
         m_ema_s = (2.0 / 11.0) * m_cum_force + (9.0 / 11.0) * m_ema_s;
        }
      double wave = MathRound(0.55 * (m_ema_f - m_ema_s) + 0.45 * imp3);

      // Medianas causais
      int nw = ArraySize(m_abs_waves);
      ArrayResize(m_abs_waves, nw + 1);  m_abs_waves[nw]  = MathAbs(wave);
      ArrayResize(m_abs_forces, nw + 1); m_abs_forces[nw] = MathAbs(force);
      double med_w = CalcMedian(m_abs_waves, nw + 1);
      double med_f = CalcMedian(m_abs_forces, nw + 1);

      // ATR(14) Wilder por sessão (idêntico a modulo.atr_series)
      if(m_nb == 0)
        {
         m_atr_cur = MathMax(b.high - b.low, m_tick);
        }
      else
        {
         double pc = m_bars[m_nb - 1].close;
         double tr = MathMax(b.high - b.low, MathMax(MathAbs(b.high - pc), MathAbs(b.low - pc)));
         m_atr_cnt++;
         if(m_atr_cnt <= 14) { m_atr_sum += tr; m_atr_cur = m_atr_sum / (double)m_atr_cnt; }
         else m_atr_cur = (m_atr_cur * 13.0 + tr) / 14.0;
         m_atr_cur = MathMax(m_atr_cur, m_tick);
        }

      // VWAP incremental intraday
      double tv = MathMax(1.0, (bv + sv > 0.0) ? (bv + sv) : fb_vol);
      double tp = (b.high + b.low + b.close) / 3.0;
      m_vwap_num += tp * tv;
      m_vwap_den += tv;
      double vwap = (m_vwap_den > 0.0) ? (m_vwap_num / m_vwap_den) : b.close;

      // NWEs exatos (principal 40/8/1.8 mae200, NWE30 30/3/1.6, NWE50 50/8/3.0, NWE100 100/8/3.0)
      double nwe_c, nwe_u, nwe_l, nwe_pc;
      CalcNWE(m_all_closes, nc, 40, 8.0, 1.8, 200, nwe_c, nwe_u, nwe_l, nwe_pc);
      double n30_c, n30_u, n30_l, n30_pc;
      CalcNWE(m_all_closes, nc, 30, 3.0, 1.6, 30, n30_c, n30_u, n30_l, n30_pc);
      double n50_c, n50_u, n50_l, n50_pc;
      CalcNWE(m_all_closes, nc, 50, 8.0, 3.0, 50, n50_c, n50_u, n50_l, n50_pc);
      double n100_c, n100_u, n100_l, n100_pc;
      CalcNWE(m_all_closes, nc, 100, 8.0, 3.0, 100, n100_c, n100_u, n100_l, n100_pc);

      if(m_nb >= ArraySize(m_bars)) ArrayResize(m_bars, ArraySize(m_bars) + 64);
      SMWBarState st;
      st.bar_time = b.time;
      st.tmin     = MW_TimeMin(b.time);
      st.open = b.open; st.high = b.high; st.low = b.low; st.close = b.close;
      st.buy_vol = bv; st.sell_vol = sv; st.delta = delta;
      st.phi_wyk = phi_wyk; st.force = force; st.imp3 = imp3; st.wave = wave;
      st.wave_z  = wave / med_w;
      st.force_z = force / med_f;
      st.atr14   = m_atr_cur;
      st.vwap    = vwap;
      st.vwap_s5 = (m_nb >= 5 && m_atr_cur > 0.0) ? ((vwap - m_bars[m_nb - 5].vwap) / m_atr_cur) : 0.0;
      st.vwap_s6 = (m_nb >= 6 && m_atr_cur > 0.0) ? ((vwap - m_bars[m_nb - 6].vwap) / m_atr_cur) : 0.0;
      st.nwe_c   = nwe_c; st.nwe_u = nwe_u; st.nwe_l = nwe_l;
      st.nwe_slope = nwe_c - nwe_pc;
      st.nwe_band_pos = (nwe_u > nwe_c + 1e-6) ? ((b.close - nwe_c) / (nwe_u - nwe_c)) : 0.0;
      st.nwe30_c = n30_c; st.nwe30_u = n30_u; st.nwe30_l = n30_l;
      st.nwe50_c = n50_c; st.nwe50_u = n50_u; st.nwe50_l = n50_l;
      st.nwe50_band_pos = (n50_u > n50_c + 1e-6) ? ((b.close - n50_c) / (n50_u - n50_c)) : 0.0;
      st.nwe100_c = n100_c; st.nwe100_u = n100_u; st.nwe100_l = n100_l;

      if(m_nb == 0)
        {
         st.prev_day_high = b.high; st.prev_day_low = b.low;
         st.day_high = b.high;      st.day_low = b.low;
        }
      else
        {
         st.prev_day_high = m_bars[m_nb - 1].day_high;
         st.prev_day_low  = m_bars[m_nb - 1].day_low;
         st.day_high = MathMax(st.prev_day_high, b.high);
         st.day_low  = MathMin(st.prev_day_low,  b.low);
        }

      m_bars[m_nb] = st;
      m_nb++;
     }

   // Verifica se houve divergência causal L2/R1 contra `dir` nos últimos `lookback` candles fechados
   bool HasContraDivL2R1(int dir, int lookback) const
     {
      int i = m_nb - 1;
      if(i < 5) return false;
      int contra = -dir;
      int last_p_idx = -1;
      int prev_p_idx = -1;
      for(int j = i - 1; j >= 2; j--)
        {
         bool is_p = false;
         if(contra == 1)
            is_p = (m_bars[j].low <= m_bars[j - 1].low && m_bars[j].low <= m_bars[j - 2].low && m_bars[j].low < m_bars[j + 1].low);
         else
            is_p = (m_bars[j].high >= m_bars[j - 1].high && m_bars[j].high >= m_bars[j - 2].high && m_bars[j].high > m_bars[j + 1].high);
         if(is_p)
           {
            if(last_p_idx < 0)
              {
               if(i - j <= lookback) last_p_idx = j;
               else return false;
              }
            else if(last_p_idx - j >= 3 && last_p_idx - j <= 20)
              {
               prev_p_idx = j;
               break;
              }
           }
        }
      if(last_p_idx < 0 || prev_p_idx < 0) return false;
      if(contra == 1)
         return (m_bars[last_p_idx].low <= m_bars[prev_p_idx].low && m_bars[last_p_idx].wave > m_bars[prev_p_idx].wave);
      else
         return (m_bars[last_p_idx].high >= m_bars[prev_p_idx].high && m_bars[last_p_idx].wave < m_bars[prev_p_idx].wave);
     }
  };

// ─────────────────────────────── Execução Limpa (Hedging Magic) ───────────────────────────────
class CMWLabExec
  {
private:
   datetime m_ord_ts[8];
   int      m_ord_cnt;
   bool     m_is_win;
   double   m_max_lots;
   ulong    m_last_guard_log_ms;
   string   m_roll_warn_date;

   bool RateLimitOK()
     {
      if(MQLInfoInteger(MQL_TESTER)) return true;
      datetime now = TimeCurrent();
      int recent = 0;
      for(int i = 0; i < m_ord_cnt; i++)
         if(now - m_ord_ts[i] <= 60) recent++;
      if(recent >= 6)
        {
         PrintFormat("[MAGIC WALLS SAFETY] Rate limit bloqueou envio (magic=%I64u, %d ordens/60s)", m_magic, recent);
         return false;
        }
      if(m_ord_cnt < 8) { m_ord_ts[m_ord_cnt++] = now; }
      else
        {
         for(int i = 1; i < 8; i++) m_ord_ts[i - 1] = m_ord_ts[i];
         m_ord_ts[7] = now;
        }
      return true;
     }

   bool SafetyGateOK(double lots)
     {
      if(MQLInfoInteger(MQL_TESTER)) return true;
      if(MW_IsDailyStopBlocked(m_is_win)) return false;

      double today_k = MW_TodayDayKey();
      string kill_sym = "MW_KILL_" + _Symbol;
      bool kill_active = (GlobalVariableCheck(kill_sym) && MathAbs(GlobalVariableGet(kill_sym) - today_k) < 0.5) ||
                         (GlobalVariableCheck("MW_KILL_ALL") && MathAbs(GlobalVariableGet("MW_KILL_ALL") - today_k) < 0.5);
      if(kill_active)
        {
         ulong now_ms = GetTickCount64();
         if(now_ms - m_last_guard_log_ms >= 60000)
           {
            m_last_guard_log_ms = now_ms;
            PrintFormat("[MAGIC WALLS SAFETY] Kill-switch ativo em %s (magic=%I64u)", _Symbol, m_magic);
           }
         return false;
        }

      if(AccountInfoInteger(ACCOUNT_MARGIN_MODE) != ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
        {
         ulong now_ms = GetTickCount64();
         if(now_ms - m_last_guard_log_ms >= 60000)
           {
            m_last_guard_log_ms = now_ms;
            PrintFormat("[MAGIC WALLS SAFETY] Conta nao e Hedging; ordem bloqueada em %s (magic=%I64u)", _Symbol, m_magic);
           }
         return false;
        }

      if(lots <= 0.0 || lots > m_max_lots + 0.01)
        {
         string msg = StringFormat("[MAGIC WALLS SAFETY] Lote %.2f fora do teto %.2f em %s (magic=%I64u)", lots, m_max_lots, _Symbol, m_magic);
         Print(msg);
         Alert(msg);
         return false;
        }

      datetime now_t = TimeCurrent();
      datetime exp_t = (datetime)SymbolInfoInteger(_Symbol, SYMBOL_EXPIRATION_TIME);
      if(exp_t > 0 && now_t > 0 && now_t >= exp_t)
        {
         ulong now_ms = GetTickCount64();
         if(now_ms - m_last_guard_log_ms >= 60000)
           {
            m_last_guard_log_ms = now_ms;
            string msg = StringFormat("[MAGIC WALLS SAFETY] Contrato %s VENCIDO (magic=%I64u): ordem bloqueada.", _Symbol, m_magic);
            Print(msg);
            Alert(msg);
           }
         return false;
        }

      string today_str = MW_DateStr(now_t > 0 ? now_t : TimeLocal());
      if(m_roll_warn_date != today_str)
        {
         datetime ref_t = (TimeLocal() >= D'2025.01.01') ? TimeLocal() : now_t;
         string expected_sym = "";
         if(MW_IsIndividualWinContract(_Symbol))
            expected_sym = MW_GetActiveB3WinSymbol(ref_t);
         else if(MW_IsIndividualWdoContract(_Symbol))
            expected_sym = MW_GetActiveB3WdoSymbol(ref_t);
         if(expected_sym != "" && expected_sym != _Symbol)
           {
            m_roll_warn_date = today_str;
            PrintFormat("[MAGIC WALLS ROLAGEM] Simbolo %s difere do contrato ativo esperado %s (magic=%I64u).",
                        _Symbol, expected_sym, m_magic);
           }
        }

      return RateLimitOK();
     }

public:
   CTrade m_trade;
   ulong  m_magic;
   double m_tick;

   void Init(ulong magic, double tick)
     {
      m_magic  = magic;
      m_tick   = tick;
      m_is_win = (tick >= 2.0);
      m_ord_cnt = 0;
      m_max_lots = 5.0;
      m_last_guard_log_ms = 0;
      m_roll_warn_date = "";
      m_trade.SetExpertMagicNumber(magic);
      m_trade.SetDeviationInPoints(20);
     }

   bool HasPosition(int &dir_out, double &entry_out, double &sl_out, double &tp_out, ulong &ticket_out)
     {
      dir_out = 0; entry_out = 0.0; sl_out = 0.0; tp_out = 0.0; ticket_out = 0;
      for(int i = PositionsTotal() - 1; i >= 0; i--)
        {
         ulong tk = PositionGetTicket(i);
         if(tk == 0 || !PositionSelectByTicket(tk)) continue;
         if(PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
         if((ulong)PositionGetInteger(POSITION_MAGIC) != m_magic) continue;
         dir_out    = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? 1 : -1;
         entry_out  = PositionGetDouble(POSITION_PRICE_OPEN);
         sl_out     = PositionGetDouble(POSITION_SL);
         tp_out     = PositionGetDouble(POSITION_TP);
         ticket_out = tk;
         return true;
        }
      return false;
     }

   bool HasPending(ulong &ticket_out)
     {
      ticket_out = 0;
      for(int i = OrdersTotal() - 1; i >= 0; i--)
        {
         ulong tk = OrderGetTicket(i);
         if(tk == 0 || !OrderSelect(tk)) continue;
         if(OrderGetString(ORDER_SYMBOL) != _Symbol) continue;
         if((ulong)OrderGetInteger(ORDER_MAGIC) != m_magic) continue;
         ticket_out = tk;
         return true;
        }
      return false;
     }

   void CancelPendings()
     {
      for(int i = OrdersTotal() - 1; i >= 0; i--)
        {
         ulong tk = OrderGetTicket(i);
         if(tk == 0 || !OrderSelect(tk)) continue;
         if(OrderGetString(ORDER_SYMBOL) != _Symbol) continue;
         if((ulong)OrderGetInteger(ORDER_MAGIC) != m_magic) continue;
         m_trade.OrderDelete(tk);
        }
     }

   void CloseAll()
     {
      for(int i = PositionsTotal() - 1; i >= 0; i--)
        {
         ulong tk = PositionGetTicket(i);
         if(tk == 0 || !PositionSelectByTicket(tk)) continue;
         if(PositionGetString(POSITION_SYMBOL) != _Symbol) continue;
         if((ulong)PositionGetInteger(POSITION_MAGIC) != m_magic) continue;
         m_trade.PositionClose(tk);
        }
     }

   bool OpenMarket(int dir, double lots, double sl_px, double tp_px, string cmt)
     {
      if(!SafetyGateOK(lots)) return false;
      double sl = (sl_px > 0.0) ? MW_RoundTick(sl_px, m_tick) : 0.0;
      double tp = (tp_px > 0.0) ? MW_RoundTick(tp_px, m_tick) : 0.0;
      if(dir == 1) return m_trade.Buy(lots, _Symbol, 0.0, sl, tp, cmt);
      return m_trade.Sell(lots, _Symbol, 0.0, sl, tp, cmt);
     }

   bool PlaceStop(int dir, double lots, double stop_px, double sl_px, double tp_px, datetime exp_time, string cmt)
     {
      if(!SafetyGateOK(lots)) return false;
      double px = MW_RoundTick(stop_px, m_tick);
      double sl = (sl_px > 0.0) ? MW_RoundTick(sl_px, m_tick) : 0.0;
      double tp = (tp_px > 0.0) ? MW_RoundTick(tp_px, m_tick) : 0.0;
      double ask = SymbolInfoDouble(_Symbol, SYMBOL_ASK);
      double bid = SymbolInfoDouble(_Symbol, SYMBOL_BID);
      if(dir == 1)
        {
         if(ask >= px) return OpenMarket(1, lots, sl, tp, cmt);
         return m_trade.BuyStop(lots, px, _Symbol, sl, tp, ORDER_TIME_SPECIFIED, exp_time, cmt);
        }
      else
        {
         if(bid <= px) return OpenMarket(-1, lots, sl, tp, cmt);
         return m_trade.SellStop(lots, px, _Symbol, sl, tp, ORDER_TIME_SPECIFIED, exp_time, cmt);
        }
     }

   bool ModifySL(ulong ticket, double new_sl, double cur_tp)
     {
      return m_trade.PositionModify(ticket, MW_RoundTick(new_sl, m_tick), cur_tp);
     }
  };

#endif
