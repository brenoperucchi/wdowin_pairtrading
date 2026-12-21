//+------------------------------------------------------------------+
//|                                              MW_Lab_WDO10_UC.mq5 |
//| Magic Walls Lab — WDO-10 Reversao NWE 12h-14h30 + ULTRA_CLEAN    |
//| Filtro UC (Slot 10): dir * (close - m_gamma_flip) <= 0.0         |
//+------------------------------------------------------------------+
#property copyright "Magic Walls Lab"
#property version   "1.00"
#property description "WDO-10 Reversao Banda NWE 12:00-14:30 + Filtro ULTRA_CLEAN (Magic 89010)"
#property strict

#include <MW_Lab_WDO_UC_Core.mqh>

input long                  InpBaseMagic        = 89000;                        // Magic Base (Slot 10 -> 89010)
input double                InpLotMultiplier    = 1.0;                          // Multiplicador de Lotes
input double                InpMaxDailyLossBRL  = 2000.0;                       // Perda Maxima Diaria (R$)
input ENUM_MW_WDO_EXEC_MODE InpExecMode         = WDO_EXEC_HEDGING_DIRECT_MAGIC;// Modo de Execucao
input bool                  InpDrawGexLevels    = true;                         // Desenhar MagicWalls
input bool                  InpShowHud          = false;                        // Mostrar Painel HUD
input bool                  InpUseFlowFilter    = false;                        // Filtro de Fluxo Institucional Nativo (CopyTicks)
input bool                  InpUseUCFilter      = true;                         // Filtro ULTRA_CLEAN (Rumo ao GammaFlip)
input string                InpMaxEntryTime     = "15:00";                      // Horario Limite Novas Entradas (HH:MM, vazio=off)

CMagicWallsWdoGexNweEngine ExtEngine;

int OnInit()
  {
   ExtEngine.Init(InpBaseMagic, InpLotMultiplier, InpMaxDailyLossBRL,
                  InpDrawGexLevels, InpShowHud, InpExecMode,
                  false, false, false, false, false, false, false, false, false, true, false, false, false, false, false, false);
   ExtEngine.SetUseFlowFilter(InpUseFlowFilter);
   ExtEngine.SetUseUCFilter(InpUseUCFilter);
   ExtEngine.SetMaxEntryTime(InpMaxEntryTime);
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
