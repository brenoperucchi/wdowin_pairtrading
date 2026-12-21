//+------------------------------------------------------------------+
//|                                MagicWalls_WDO10_Stop_Limit_Main_Walls.mq5
//|        Magic Walls - WDO-10 Stop & Limit So nas Walls Principais
//+------------------------------------------------------------------+
#property copyright "Magic Walls"
#property version   "1.00"
#property description "WDO-10 [WDO_S2] Reversao Banda NWE 12:00-14:30 c/ Escudo Candle (Magic 89010)"

#include <MagicWalls_WDO_GEX_NWE_Core.mqh>

input long                     InpBaseMagic        = 89000;                        // Magic Base (Slot 10 -> 89010)
input double                   InpLotMultiplier    = 1.0;                          // Multiplicador de Lotes
input double                   InpMaxDailyLossBRL  = 2000.0;                       // Perda Maxima Diaria (R$)
input ENUM_MW_WDO_EXEC_MODE InpExecMode         = WDO_EXEC_HEDGING_DIRECT_MAGIC;// Modo de Execucao
input bool                     InpDrawGexLevels    = true;                         // Desenhar MagicWalls
input bool                     InpShowHud          = true;                         // Mostrar Painel HUD
input bool                     InpUseFlowFilter    = false;                        // Filtro de Fluxo Institucional Nativo (CopyTicks)
input bool                     InpUseUcFilter      = false;                        // Filtro ULTRA_CLEAN (WDO-10: rumo ao GammaFlip)
input string                   InpMaxEntryTime     = "15:00";                      // Horario Limite Novas Entradas (HH:MM, vazio=off)
input bool                     InpBlockOnStaleWalls = true;                        // Bloquear Novas Entradas se Walls Desatualizadas (>09:00)

CMagicWallsWdoGexNweEngine ExtEngine;

int OnInit()
  {
   ExtEngine.Init(InpBaseMagic, InpLotMultiplier, InpMaxDailyLossBRL,
                  InpDrawGexLevels, InpShowHud, InpExecMode,
                  false, false, false, false, false, false, false, false, false, true, false, false, false, false, false, false);
   ExtEngine.SetUseFlowFilter(InpUseFlowFilter);
   ExtEngine.SetUseUCFilter(InpUseUcFilter);
   ExtEngine.SetMaxEntryTime(InpMaxEntryTime);
   ExtEngine.SetBlockOnStaleWalls(InpBlockOnStaleWalls);
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason)
  {
   ExtEngine.Deinit();
  }

void OnTick()
  {
   ExtEngine.OnTickProcess();
  }
//+------------------------------------------------------------------+
