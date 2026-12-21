//+------------------------------------------------------------------+
//|                                              MW_Lab_EST07_UC.mq5 |
//| Magic Walls Lab — EST-07 Breakout Momentum NY + ULTRA_CLEAN      |
//| Filtro UC (Slot 7): dir * imp3 >= 0.0 (Fluxo 80/20 MT5 Puro)     |
//+------------------------------------------------------------------+
#property copyright "Magic Walls Lab"
#property description "EST-07 Breakout Momentum NY + Filtro ULTRA_CLEAN (Lab Isolado)"
#property version   "2.00"
#property strict

#include <MW_Lab_WIN_UC_Core.mqh>

input ENUM_EXECUTION_MODE InpExecMode      = EXEC_HEDGING_DIRECT_MAGIC; // Modo de Execucao
input double              InpLotMultiplier = 1.0;    // Multiplicador de Lotes
input double              InpMaxDailyLoss  = 1000.0; // Perda Maxima Diaria Individual (R$)
input ulong               InpMagicNumber   = 88007;  // Magic Number Base
input bool                InpDrawLevels    = true;   // Desenhar MagicWalls no Grafico
input bool                InpShowHud       = false;  // Mostrar Painel HUD
input string              InpWdoSymbol     = "WDO$N";// Simbolo do Dolar (se usado)
input bool                InpUseFlowFilter = false;  // Filtro de Fluxo Institucional Nativo (CopyTicks)
input bool                InpUseUCFilter   = true;   // Filtro ULTRA_CLEAN (dir * imp3 >= 0)
input string              InpMaxEntryTime  = "16:00";// Horario Limite Novas Entradas (HH:MM, vazio=off)

CMagicWallsGexNweEngine g_engine;

int OnInit()
  {
   g_engine.SetShowHud(InpShowHud);
   g_engine.Init(InpMagicNumber - 7, InpExecMode, InpLotMultiplier, InpMaxDailyLoss, InpDrawLevels, InpWdoSymbol);
   g_engine.ConfigurePreset(
      PRESET_SINGLE_ROBOT, 7,
      false,false,false,false,false,false,false,false,
      false,false,false,false,false,false,false,false
   );
   g_engine.SetUseFlowFilter(InpUseFlowFilter);
   g_engine.SetUseUCFilter(InpUseUCFilter);
   g_engine.SetMaxEntryTime(InpMaxEntryTime);
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason)
  {
   g_engine.Deinit();
  }

void OnTick()
  {
   g_engine.OnTickProcess();
  }
//+------------------------------------------------------------------+
