#!/bin/bash
# run.sh SCENARIO NAME SYMBOL : one validation of the scratch botcore, JSON to out/SCENARIO/NAME_SYMBOL.json
S="C:/Users/sasha/AppData/Local/Temp/claude/s/734015401000/scratchpad/recost"
R="C:/Users/sasha/Desktop/urus-perf/mikado_kelocks_caramel_cecemel_bot_emergeant_maine_DEC_rentable/bot-emergeant-maine-DEC-rentable"
case "$1" in
  base) ;;
  real) export RECOST_SPREAD_JSON="$S/spread_real.json" RECOST_SLIP=0 RECOST_COMM=real ;;
  zero) export RECOST_SPREAD_JSON="$S/spread_zero.json" RECOST_SLIP=0 RECOST_COMM=zero RECOST_FLAT=0 ;;
esac
f="$S/out/$1/$2_$3.json"
[ -s "$f" ] && exit 0
"$S/crate/target/release/botcore.exe" validate "$2" "$3" 58732 "$R/backtest-data" "$R/backend" > "$f.tmp" 2> "$f.err" && mv "$f.tmp" "$f"
