"""All the nightly strategies on one symbol, with the code on disk. Reads only; one JSON line per test in /out.

Isolated run: --network none, backend on /app, backtest-data on /backtest-data, and FTMO_SMC_ICT_BEST.py on /app: without it the two
SMC_ICT strategies fail on import and return HOLD, so 0 trade and no error (it happened on 2026-11-25). 8 SMC workers need more than 4 GB."""
import json, logging, os, sys, time
logging.disable(logging.CRITICAL)
from strategy_validation.validation_engine import STRATEGIES, SLOW_STRATEGIES
from strategy_validation.validator import StrategyValidator
sym = sys.argv[1]
path = f"/out/{sym}.jsonl"
done = {json.loads(l)["strategy"] for l in open(path)} if os.path.exists(path) else set()
v = StrategyValidator()
for s in [x for x in STRATEGIES if x not in SLOW_STRATEGIES]:
    if s in done:
        continue
    t = time.time()
    try:
        r = v.validate(s, sym)
        row = {"strategy": s, "name": r.get("strategy_name"), "symbol": sym, "tests": r.get("tests"), "error": r.get("error")}
    except Exception as e:
        row = {"strategy": s, "symbol": sym, "tests": None, "error": f"{type(e).__name__}: {e}"}
    row["s"] = round(time.time() - t)
    with open(path, "a") as f:
        f.write(json.dumps(row, default=str) + "\n")
    print(sym, s, row["s"], "s", flush=True)
