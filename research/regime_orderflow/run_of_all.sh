#!/bin/bash
# Order-flow pipeline after ticks.py: checks, IC, every setting (base and robustness variants), OF6, walk-forward.
# The final test (of_test.py) is run by hand, once, after this.
set -e
PY="uv run --quiet --project /c/Users/sasha/trading-env python"
S="EURUSD GBPUSD USDJPY GBPJPY XAUUSD US100 US500"
$PY of_checks.py $S EURJPY XAGUSD
$PY of_ic.py $S
for s in $S; do $PY orderflow.py $s | tail -1; done
$PY of_run.py $S
$PY of_run.py --spread 1.5 --slip 2 --tag costs $S
$PY of_run.py --delay 1 --tag delay $S
$PY of_run.py --spread 0 --slip 0 --tag nocost $S
$PY of_ml.py $S
$PY of_ml.py --trades-only --spread 1.5 --slip 2 --tag costs $S
$PY of_ml.py --trades-only --delay 1 --tag delay $S
$PY of_ml.py --trades-only --spread 0 --slip 0 --tag nocost $S
$PY of_wf.py
echo PIPELINE DONE
