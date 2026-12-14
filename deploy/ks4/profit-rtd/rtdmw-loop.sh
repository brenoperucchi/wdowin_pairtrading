#!/bin/bash
# Cliente RTD unico (substitui o rtdmin-loop.sh). O servidor RTD do Profit so aceita uma sessao: nao rode outro cliente RTD junto.
# Reabre se o Profit ainda nao estiver pronto, se o cliente cair ou se o watchdog (sem dados por 60 s em pregao) sair.
# O fd 9 (lock) NAO pode vazar para o wine: o wineserver/explorer.exe o herdaria e o lock ficaria preso ate o container reiniciar.
#
# Contratos: o loop calcula o WIN e o WDO vigentes pela data (nada de ativo fixo no script). Se o contrato mudar com o
# loop rodando (virada do dia), o vigia derruba o rtdmw e o loop religa com o contrato novo. Para forcar um contrato
# (feriado desloca vencimento), crie /home/mt5/.mt5/rtd/contracts.override com linhas WIN=WING27 e/ou WDO=WDOH27.
# A janela de T&T do Scalper precisa mostrar o mesmo ativo (cabecalho "RTD (WDOF27/Negocios)").

# Regras (B3), sem calendario de feriados:
#  WIN: meses pares (G J M Q V Z); vence na quarta-feira mais proxima do dia 15; vale ate o dia do vencimento.
#  WDO: contrato do mes seguinte; a partir do ultimo dia util do mes (rolagem da liquidez), o do mes seguinte ao seguinte.
#       Mesma regra de gex/engine/mt5_prices.py:get_b3_expected_wdo_contract.
_WDO_LETTERS=(F G H J K M N Q U V X Z)
_WIN_LETTERS=(x G x J x M x Q x V x Z)   # indice = mes - 1; x = mes sem contrato de WIN

_next_weekday() {   # proximo dia de semana depois de $1 (YYYY-MM-DD)
  local d
  d=$(date -d "$1 +1 day" +%F)
  while [ "$(date -d "$d" +%u)" -ge 6 ]; do d=$(date -d "$d +1 day" +%F); done
  echo "$d"
}

wdo_contract() {    # $1 = YYYY-MM-DD
  local day="$1" y m next add nm ny
  while [ "$(date -d "$day" +%u)" -ge 6 ]; do day=$(date -d "$day +1 day" +%F); done
  y=${day:0:4}; m=$((10#${day:5:2}))
  next=$(_next_weekday "$day")
  add=1
  [ "${next:5:2}" != "${day:5:2}" ] && add=2
  nm=$((m + add)); ny=$y
  while [ "$nm" -gt 12 ]; do nm=$((nm - 12)); ny=$((ny + 1)); done
  echo "WDO${_WDO_LETTERS[$((nm - 1))]}${ny:2:2}"
}

win_contract() {    # $1 = YYYY-MM-DD
  local day="$1" y m i idx cm cy dow delta exp
  y=${day:0:4}; m=$((10#${day:5:2}))
  for ((i = 0; i < 14; i++)); do
    idx=$(((m - 1 + i) % 12)); cm=$((idx + 1)); cy=$((y + (m - 1 + i) / 12))
    [ "${_WIN_LETTERS[$idx]}" = "x" ] && continue
    dow=$(date -d "$cy-$(printf %02d "$cm")-15" +%u)
    delta=$((3 - dow))
    [ "$delta" -gt 3 ] && delta=$((delta - 7))
    [ "$delta" -lt -3 ] && delta=$((delta + 7))
    exp=$(printf '%s-%02d-%02d' "$cy" "$cm" $((15 + delta)))
    if [[ ! "$exp" < "$day" ]]; then echo "WIN${_WIN_LETTERS[$idx]}${cy:2:2}"; return; fi
  done
}

OVERRIDE=/home/mt5/.mt5/rtd/contracts.override
resolve_contracts() {   # imprime "WIN WDO" para hoje (BRT)
  local today WIN WDO
  today=$(TZ=America/Sao_Paulo date +%F)
  WIN=$(win_contract "$today"); WDO=$(wdo_contract "$today")
  [ -f "$OVERRIDE" ] && . "$OVERRIDE"
  echo "$WIN $WDO"
}

# permite testar as funcoes sem subir nada: source rtdmw-loop.sh
if [ "${BASH_SOURCE[0]}" != "$0" ]; then return 0; fi

exec 9>/tmp/rtdmw.lock; flock -n 9 || exit 0
export DISPLAY=:99
cd /home/mt5/.mt5/rtd
LOG=/home/mt5/.mt5/rtd/mw-live.log
while true; do
  [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 5000000 ] && : > "$LOG"
  read -r WIN WDO <<< "$(resolve_contracts)"
  echo "$(date '+%F %T') iniciando rtdmw ($WIN, $WDO)" >> "$LOG"
  # vigia: se o contrato vigente mudar, derruba o rtdmw; o loop religa ja com o contrato novo
  ( while sleep 60; do
      [ "$(resolve_contracts)" = "$WIN $WDO" ] && continue
      echo "$(date '+%F %T') contrato mudou, reiniciando rtdmw" >> "$LOG"
      pkill -f 'rtdmw\.exe'
      break
    done ) 9>&- &
  WATCH=$!
  wine rtdmw.exe 'Z:\home\mt5\.mt5\rtd-csv' "${WIN}=${WIN}" "${WDO}=${WDO}" "--tt=T&T0:${WIN}:500" "--tt=T&T1:${WDO}:500" >> "$LOG" 2>&1 9>&-
  RC=$?
  kill "$WATCH" 2>/dev/null
  echo "$(date '+%F %T') rtdmw saiu ($RC), nova tentativa em 20s" >> "$LOG"
  sleep 20
done
