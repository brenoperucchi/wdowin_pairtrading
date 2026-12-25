//+------------------------------------------------------------------+
//|                                          MagicWalls_SafetyGuard.mqh  |
//|   Kill-switch anti-loop compartilhado pelos motores WIN e WDO    |
//|                                                                  |
//|   Incidente 03/11/2026: 7 EAs WDO em cascata (1->6->36->216...)  |
//|   executaram 8.963 contratos em 258 negocios. Esta trava impede  |
//|   que qualquer EA Magic Walls envie ordem de abertura quando:          |
//|     1) o volume da ordem excede o teto por ordem;                |
//|     2) a exposicao bruta Magic Walls no simbolo excede o teto;         |
//|     3) o EA enviou ordens demais em 60s (taxa de loop);          |
//|     4) outro EA Magic Walls ja acionou o kill-switch no simbolo hoje;  |
//|     5) conta NETTING com EA individual (posicao unica por ativo  |
//|        torna o controle por MagicNumber impossivel).             |
//|   Ao disparar: cancela pendentes proprias, grava a GlobalVariable|
//|   MW_KILL_<SIMBOLO> (vale ate o fim do dia) e emite Alert.    |
//|   Para rearmar no mesmo dia: apague a GlobalVariable (F3) e      |
//|   reinicie os EAs.                                               |
//+------------------------------------------------------------------+
#property strict

#ifndef MAGICWALLS_SAFETY_GUARD_MQH
#define MAGICWALLS_SAFETY_GUARD_MQH

#include "MagicWalls_LicenseGuard.mqh"

class CMagicWallsSafetyGuard
  {
private:
   string            m_tag;            // "WIN" / "WDO" para logs
   long              m_magic_lo;       // faixa de magics Magic Walls deste motor
   long              m_magic_hi;
   double            m_max_order_vol;  // teto por ordem (contratos)
   double            m_max_gross_vol;  // teto de exposicao bruta Magic Walls no simbolo
   int               m_max_orders_60s; // teto de ordens enviadas por este EA em 60s
   ulong             m_order_ms[];     // timestamps (ms) das ultimas ordens
   ulong             m_last_stop_log_ms;
   bool              m_halted;
   string            m_reason;
   double            m_halt_day;       // dia (yyyymmdd) da trava; 0 = erro de configuracao, nao expira
   int               m_reject_streak;  // recusas seguidas da corretora
   double            m_reject_day;     // dia em que o envio foi suspenso por recusas
   bool              m_license_enabled;
   string            m_kill_prefix;
   CMagicWallsLicenseGuard m_license;

   string            KillName()            { return (StringLen(m_kill_prefix) > 0 ? ("MW_KILL_" + m_kill_prefix + "_") : "MW_KILL_") + _Symbol; }
   string            DailyStopGlobalKey()  { return "MW_DAILY_STOP_GLOBAL"; }
   string            DailyStopAssetKey()   { return (StringFind(m_tag, "WDO") >= 0) ? "MW_DAILY_STOP_WDO" : "MW_DAILY_STOP_WIN"; }

   bool              IsDateGvActive(const string gv_name)
     {
      if(MQLInfoInteger(MQL_TESTER))
         return false;
      if(!GlobalVariableCheck(gv_name))
         return false;
      double val = GlobalVariableGet(gv_name);
      double today = TodayKey();
      if(MathAbs(val - today) < 0.5)
         return true;
      if(val > 0.0 && val < today - 0.5)
         GlobalVariableDel(gv_name); // dia anterior: limpa automaticamente
      return false;
     }

   double            TodayKey()
     {
      MqlDateTime dt;
      TimeToStruct(TimeCurrent() > 0 ? TimeCurrent() : TimeLocal(), dt);
      return (double)(dt.year * 10000 + dt.mon * 100 + dt.day);
     }

public:
                     CMagicWallsSafetyGuard()
     {
      m_tag = "MAGIC WALLS";
      m_magic_lo = 0;
      m_magic_hi = 0;
      m_max_order_vol = 3.0;
      m_max_gross_vol = 48.0;
      m_max_orders_60s = 8;
      m_last_stop_log_ms = 0;
      m_halted = false;
      m_reason = "";
      m_halt_day = 0.0;
      m_reject_streak = 0;
      m_reject_day = 0.0;
      m_license_enabled = false;
      m_kill_prefix = "";
      ArrayResize(m_order_ms, 0);
     }

   void              Configure(string tag, long base_magic, double lot_mult, int active_slots)
     {
      m_tag = tag;
      m_magic_lo = base_magic;
      m_magic_hi = base_magic + 16;
      double lm = MathMax(1.0, lot_mult);
      m_max_order_vol = 3.0 * lm;                  // maior lote base de qualquer slot = 3
      m_max_gross_vol = 3.0 * 16.0 * lm;           // 16 slots x 3 lotes x multiplicador
      m_max_orders_60s = 6 + 3 * MathMax(1, active_slots);
      m_last_stop_log_ms = 0;
      m_halted = false;
      m_reason = "";
      m_halt_day = 0.0;
      m_reject_streak = 0;
      m_reject_day = 0.0;
      m_license_enabled = false;
      m_kill_prefix = "";
      ArrayResize(m_order_ms, 0);
     }

   // Isola o kill-switch deste EA (ex.: "L3") para nao derrubar outros EAs no mesmo simbolo
   void              SetKillScope(const string scope_prefix)
     {
      m_kill_prefix = scope_prefix;
     }

   // Opt-in para versoes comerciais (Tier QUANT): ativa verificacao de conta + expiracao via API Cloud
   bool              EnableLicenseCheck(const string api_url, const string license_token, const long expected_login = 0)
     {
      m_license_enabled = true;
      m_license.Configure(api_url, license_token, expected_login);
      return m_license.VerifyRemote();
     }

   bool              IsHalted()   { return m_halted; }
   string            Reason()     { return m_reason; }
   bool              IsDailyStopGlobalActive() { return IsDateGvActive(DailyStopGlobalKey()); }
   bool              IsDailyStopAssetActive()  { return IsDateGvActive(DailyStopAssetKey()); }
   bool              IsDailyStopActive()       { return IsDailyStopGlobalActive() || IsDailyStopAssetActive(); }

   string            DailyStopReason()
     {
      if(IsDailyStopGlobalActive())
         return "STOP DIARIO GLOBAL ATINGIDO";
      if(IsDailyStopAssetActive())
         return (StringFind(m_tag, "WDO") >= 0) ? "STOP DIARIO WDO ATINGIDO" : "STOP DIARIO WIN ATINGIDO";
      return "";
     }

   // Exposicao bruta (soma de |volume|) de todas as posicoes Magic Walls deste motor no simbolo
   double            MagicWallsGrossExposure()
     {
      double gross = 0.0;
      for(int i=PositionsTotal()-1; i>=0; i--)
        {
         ulong t = PositionGetTicket(i);
         if(t == 0 || PositionGetString(POSITION_SYMBOL) != _Symbol)
            continue;
         long mg = PositionGetInteger(POSITION_MAGIC);
         if(mg >= m_magic_lo && mg <= m_magic_hi)
            gross += PositionGetDouble(POSITION_VOLUME);
        }
      return gross;
     }

   void              Halt(string why)
     {
      if(m_halted)
         return;
      m_halted = true;
      m_halt_day = TodayKey();
      m_reason = why;
      if(!MQLInfoInteger(MQL_TESTER))
         GlobalVariableSet(KillName(), TodayKey());
      // Cancela todas as pendentes Magic Walls deste motor no simbolo (nao zera posicoes: decisao manual)
      CTrade tr;
      for(int i=OrdersTotal()-1; i>=0; i--)
        {
         ulong ot = OrderGetTicket(i);
         if(ot == 0 || OrderGetString(ORDER_SYMBOL) != _Symbol)
            continue;
         long mg = OrderGetInteger(ORDER_MAGIC);
         if(mg >= m_magic_lo && mg <= m_magic_hi)
            tr.OrderDelete(ot);
        }
      string msg = StringFormat("[%s KILL-SWITCH] %s | %s | Novas ordens BLOQUEADAS. Verifique posicoes manualmente.",
                                m_tag, _Symbol, why);
      Print(msg);
      if(!MQLInfoInteger(MQL_TESTER))
         Alert(msg);
     }

   // Chamado a cada tick: propaga kill-switch acionado por outro EA no mesmo simbolo
   bool              CheckGlobalKill()
     {
      if(m_halted)
        {
         // Trava diaria expira na virada do dia; erro de configuracao (m_halt_day=0) permanece
         if(MQLInfoInteger(MQL_TESTER) || m_halt_day <= 0.0 || TodayKey() < m_halt_day + 0.5)
            return true;
         PrintFormat("[%s KILL-SWITCH] %s | Trava de %.0f expirada na virada do dia (%s). Rearmado.", m_tag, _Symbol, m_halt_day, m_reason);
         m_halted = false;
         m_halt_day = 0.0;
         m_reason = "";
         ArrayResize(m_order_ms, 0);
        }
      if(MQLInfoInteger(MQL_TESTER))
         return false;
      if(GlobalVariableCheck(KillName()))
        {
         if(GlobalVariableGet(KillName()) == TodayKey())
           {
            Halt("Kill-switch global acionado por outro EA Magic Walls neste simbolo hoje");
            return true;
           }
         GlobalVariableDel(KillName()); // de outro dia: rearma automaticamente
        }
      return false;
     }

   // Trava de conta NETTING com EA individual (chamar no Init / ConfigurePreset)
   void              CheckAccountMode(bool individual_ea)
     {
      if(MQLInfoInteger(MQL_TESTER))
         return;
      long mm = AccountInfoInteger(ACCOUNT_MARGIN_MODE);
      if(individual_ea && mm != ACCOUNT_MARGIN_MODE_RETAIL_HEDGING)
        {
         // Nao grava kill global: e erro de configuracao deste EA, nao loop de mercado
         m_halted = true;
         m_halt_day = 0.0;
         m_reason = "Conta NETTING com EA individual: use o Portfolio Master (um unico EA por ativo)";
         string msg = StringFormat("[%s KILL-SWITCH] %s | %s", m_tag, _Symbol, m_reason);
         Print(msg);
         Alert(msg);
        }
     }

   // Recusa da corretora (ex.: cadastro pendente): apos 3 seguidas, suspende novos envios ate amanha.
   // Reiniciar o EA libera antes, para quando a causa ja foi resolvida.
   void              NoteSendResult(const bool accepted, const uint retcode, const string comment)
     {
      if(MQLInfoInteger(MQL_TESTER))
         return;
      if(accepted)
        {
         m_reject_streak = 0;
         return;
        }
      if(retcode != TRADE_RETCODE_REJECT && retcode != TRADE_RETCODE_TRADE_DISABLED)
         return;
      m_reject_streak++;
      if(m_reject_streak < 3)
         return;
      m_reject_streak = 0;
      m_reject_day = TodayKey();
      string msg = StringFormat("[%s RECUSA] %s | 3 recusas seguidas da corretora (%u: %s). Envio suspenso ate amanha ou ate reiniciar o EA.",
                                m_tag, _Symbol, retcode, comment);
      Print(msg);
      Alert(msg);
     }

   bool              IsRejectBlocked()
     {
      return (!MQLInfoInteger(MQL_TESTER) && m_reject_day > 0.0 && TodayKey() < m_reject_day + 0.5);
     }

   // Gate obrigatorio antes de QUALQUER ordem que possa abrir/aumentar exposicao.
   // reduces_only=true: ordem que apenas reduz exposicao (fechamento) - liberada mesmo com teto bruto.
   bool              AllowOrder(double vol, bool reduces_only=false)
     {
      if(CheckGlobalKill())
         return false;
      if(!reduces_only && IsRejectBlocked())
         return false;
      if(!reduces_only && IsDailyStopActive())
        {
         ulong now_log = GetTickCount64();
         if(now_log - m_last_stop_log_ms >= 60000)
           {
            m_last_stop_log_ms = now_log;
            PrintFormat("[%s DAILY-STOP] %s | Nova ordem bloqueada: %s", m_tag, _Symbol, DailyStopReason());
           }
         return false;
        }
      if(!reduces_only && m_license_enabled && !m_license.IsAuthorized())
        {
         ulong now_lic_log = GetTickCount64();
         if(now_lic_log - m_last_stop_log_ms >= 60000)
           {
            m_last_stop_log_ms = now_lic_log;
            PrintFormat("[%s LICENSE] %s | Nova ordem bloqueada (%s). Renove sua licenca QUANT.", m_tag, _Symbol, m_license.LastReason());
           }
         return false;
        }
      if(vol <= 0.0)
         return false;
      if(vol > m_max_order_vol + 0.01)
        {
         Halt(StringFormat("Volume por ordem %.0f > teto %.0f", vol, m_max_order_vol));
         return false;
        }
      if(!reduces_only)
        {
         double gross = MagicWallsGrossExposure();
         if(gross + vol > m_max_gross_vol + 0.01)
           {
            Halt(StringFormat("Exposicao bruta Magic Walls %.0f + %.0f > teto %.0f", gross, vol, m_max_gross_vol));
            return false;
           }
        }
      if(!MQLInfoInteger(MQL_TESTER))
        {
         ulong now = GetTickCount64();
         int keep = 0;
         int n = ArraySize(m_order_ms);
         for(int i=0; i<n; i++)
            if(now - m_order_ms[i] < 60000)
               m_order_ms[keep++] = m_order_ms[i];
         ArrayResize(m_order_ms, keep);
         if(keep >= m_max_orders_60s)
           {
            Halt(StringFormat("%d ordens em 60s (teto %d): padrao de loop", keep, m_max_orders_60s));
            return false;
           }
         ArrayResize(m_order_ms, keep + 1);
         m_order_ms[keep] = now;
        }
      return true;
     }
  };

//+------------------------------------------------------------------+
//| Calendario Deterministico de Rolagem B3 (WIN e WDO)              |
//+------------------------------------------------------------------+
datetime MW_NormalizeNoon(const datetime t)
  {
   MqlDateTime dt;
   TimeToStruct(t, dt);
   dt.hour = 12;
   dt.min  = 0;
   dt.sec  = 0;
   return StructToTime(dt);
  }

datetime MW_GetEasterNoon(const int year)
  {
   int a = year % 19;
   int b = year / 100;
   int c = year % 100;
   int d = b / 4;
   int e = b % 4;
   int f = (b + 8) / 25;
   int g = (b - f + 1) / 3;
   int h = (19 * a + b - d - g + 15) % 30;
   int i = c / 4;
   int k = c % 4;
   int l = (32 + 2 * e + 2 * i - h - k) % 7;
   int m = (a + 11 * h + 22 * l) / 451;
   int month = (h + l - 7 * m + 114) / 31;
   int day = ((h + l - 7 * m + 114) % 31) + 1;

   MqlDateTime dt;
   ZeroMemory(dt);
   dt.year = year;
   dt.mon  = month;
   dt.day  = day;
   dt.hour = 12;
   dt.min  = 0;
   dt.sec  = 0;
   return StructToTime(dt);
  }

bool MW_IsB3BusinessDay(const datetime t)
  {
   MqlDateTime dt;
   TimeToStruct(t, dt);
   if(dt.day_of_week == 0 || dt.day_of_week == 6)
      return false;
   int m = dt.mon;
   int d = dt.day;
   if((m == 1  && d == 1)  ||
      (m == 4  && d == 21) ||
      (m == 5  && d == 1)  ||
      (m == 9  && d == 7)  ||
      (m == 10 && d == 12) ||
      (m == 11 && d == 2)  ||
      (m == 11 && d == 15) ||
      (m == 11 && d == 20) ||
      (m == 12 && d == 24) ||
      (m == 12 && d == 25) ||
      (m == 12 && d == 31))
      return false;

   datetime day_noon = MW_NormalizeNoon(t);
   datetime easter   = MW_GetEasterNoon(dt.year);
   if(day_noon == easter - 48 * 86400 || // Segunda de Carnaval
      day_noon == easter - 47 * 86400 || // Terca de Carnaval
      day_noon == easter -  2 * 86400 || // Sexta-feira Santa
      day_noon == easter + 60 * 86400)   // Corpus Christi
      return false;

   return true;
  }

datetime MW_NextB3BusinessDay(const datetime t)
  {
   datetime d = MW_NormalizeNoon(t) + 86400;
   while(!MW_IsB3BusinessDay(d))
      d += 86400;
   return d;
  }

datetime MW_GetB3WinExpiryNoon(const int year, const int month)
  {
   MqlDateTime dt15;
   ZeroMemory(dt15);
   dt15.year = year;
   dt15.mon  = month;
   dt15.day  = 15;
   dt15.hour = 12;
   dt15.min  = 0;
   dt15.sec  = 0;
   datetime t15 = StructToTime(dt15);
   TimeToStruct(t15, dt15);

   // MQL5 day_of_week: 0=Dom, 1=Seg, 2=Ter, 3=Qua, 4=Qui, 5=Sex, 6=Sab
   int days_to_wed = 3 - dt15.day_of_week;
   datetime wed = t15 + days_to_wed * 86400;
   datetime cands[3];
   cands[0] = wed - 7 * 86400;
   cands[1] = wed;
   cands[2] = wed + 7 * 86400;

   datetime expiry = cands[0];
   double best_abs = MathAbs((double)(cands[0] - t15));
   for(int i = 1; i < 3; i++)
     {
      double dist = MathAbs((double)(cands[i] - t15));
      if(dist < best_abs)
        {
         best_abs = dist;
         expiry = cands[i];
        }
     }
   while(!MW_IsB3BusinessDay(expiry))
      expiry += 86400;
   return expiry;
  }

string MW_GetActiveB3WinSymbol(const datetime ref_t)
  {
   datetime use_t = (ref_t >= D'2025.01.01') ? ref_t : TimeLocal();
   datetime eff_t = MW_NormalizeNoon(use_t);
   if(!MW_IsB3BusinessDay(eff_t))
      eff_t = MW_NextB3BusinessDay(eff_t);

   MqlDateTime dt;
   TimeToStruct(eff_t, dt);
   int y = dt.year;
   int m = dt.mon;
   int active_m = m;
   int active_y = y;

   if((m % 2) == 1)
     {
      active_m = m + 1;
      active_y = y;
     }
   else
     {
      datetime exp_this = MW_GetB3WinExpiryNoon(y, m);
      if(eff_t >= exp_this)
        {
         if(m == 12)
           {
            active_m = 2;
            active_y = y + 1;
           }
         else
           {
            active_m = m + 2;
            active_y = y;
           }
        }
      else
        {
         active_m = m;
         active_y = y;
        }
     }

   string code = "G";
   if(active_m == 4)       code = "J";
   else if(active_m == 6)  code = "M";
   else if(active_m == 8)  code = "Q";
   else if(active_m == 10) code = "V";
   else if(active_m == 12) code = "Z";
   return StringFormat("WIN%s%02d", code, active_y % 100);
  }

// R-0.5/R-0.6: rolagem WDO antecipada, IGUAL a gex/engine/mt5_prices.py::_WDO_EARLY_ROLL_DATES.
// Sem isto o MQL so troca no ultimo pregao do mes (30/12/2026) e o Python troca em 28/12/2026:
// WDO-05/WDO-10 voltariam o grafico para WDOF27 em 28-29/12 com Walls ja na escala do WDOG27.
// Ao mudar a tabela Python, mude aqui tambem (o teste test_wdo_roll_parity.py compara os dois).
int MW_WdoEarlyRollDay(const int year, const int month)
  {
   if(year == 2026 && month == 12)
      return 28;
   return 0;
  }

string MW_GetActiveB3WdoSymbol(const datetime ref_t)
  {
   datetime use_t = (ref_t >= D'2025.01.01') ? ref_t : TimeLocal();
   datetime eff_t = MW_NormalizeNoon(use_t);
   if(!MW_IsB3BusinessDay(eff_t))
      eff_t = MW_NextB3BusinessDay(eff_t);
   datetime nxt_t = MW_NextB3BusinessDay(eff_t);

   MqlDateTime dt_eff, dt_nxt;
   TimeToStruct(eff_t, dt_eff);
   TimeToStruct(nxt_t, dt_nxt);

   int act_y = dt_eff.year;
   int early_d = MW_WdoEarlyRollDay(dt_eff.year, dt_eff.mon);
   bool early_roll = (early_d > 0 && dt_eff.day >= early_d);
   int act_m = (dt_nxt.mon != dt_eff.mon || early_roll) ? (dt_eff.mon + 2) : (dt_eff.mon + 1);
   if(act_m > 12)
     {
      act_m -= 12;
      act_y += 1;
     }

   string codes[13] = {"", "F", "G", "H", "J", "K", "M", "N", "Q", "U", "V", "X", "Z"};
   return StringFormat("WDO%s%02d", codes[act_m], act_y % 100);
  }

bool MW_IsIndividualWinContract(const string sym)
  {
   if(StringLen(sym) != 6 || StringSubstr(sym, 0, 3) != "WIN")
      return false;
   ushort c3 = StringGetCharacter(sym, 3);
   ushort c4 = StringGetCharacter(sym, 4);
   ushort c5 = StringGetCharacter(sym, 5);
   return (c3 >= 'A' && c3 <= 'Z' && c4 >= '0' && c4 <= '9' && c5 >= '0' && c5 <= '9');
  }

bool MW_IsIndividualWdoContract(const string sym)
  {
   if(StringLen(sym) != 6 || StringSubstr(sym, 0, 3) != "WDO")
      return false;
   ushort c3 = StringGetCharacter(sym, 3);
   ushort c4 = StringGetCharacter(sym, 4);
   ushort c5 = StringGetCharacter(sym, 5);
   return (c3 >= 'A' && c3 <= 'Z' && c4 >= '0' && c4 <= '9' && c5 >= '0' && c5 <= '9');
  }

#endif
