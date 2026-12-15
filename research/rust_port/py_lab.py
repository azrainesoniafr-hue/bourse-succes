"""The strategy lab's sheets in Python, for the Rust checks (rust/src/bin/lab_rows and lab_judge).

    python /scratch/py_lab.py run <out dir> [NAME,NAME..]
        param_search.simulate_one for every setting of every market of each registered sheet's last version (the
        registry read from strategy_lab/registry), with RUNS_DIR set to <out dir>: the files land where lab_rows
        reads them, <out dir>/<NAME>/v<n>/<fingerprint[:12]>_<SYMBOL>.json. A file already there is kept.
    python /scratch/py_lab.py judge <runs dir> <cases.json>
        param_search.judge on each sheet's trades read from <runs dir> (no simulation), with every return shifted
        by 0, 0.03 and 0.3 (to reach the branches a losing sheet never does) and two trial counts and p-value
        families; the cases and the verdicts go to <cases.json>.
Run it in an isolated container (no network, USE_REAL_MT5=false, memory cap), backend mounted read-only.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, "/app")

from strategy_lab import param_search  # noqa: E402
from strategy_validation.validator import StrategyValidator  # noqa: E402

REGISTRY = Path("/app/strategy_lab/registry")


def records(only=None):
    for path in sorted(REGISTRY.glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if not only or record["versions"][-1]["sheet"]["name"] in only:
            yield record


def run(out: Path, only) -> None:
    param_search.RUNS_DIR = out
    validator = StrategyValidator(param_search.CutLoader(param_search.HOLDOUT_START))
    t0 = time.time()
    for record in records(only):
        sheet = record["versions"][-1]["sheet"]
        for setting in param_search.settings(sheet):
            for symbol in sheet["markets"]:
                param_search.simulate_one(validator, record, setting, symbol)
            print(f"{time.time() - t0:7.0f}s {sheet['name']} {param_search.key(setting)}", flush=True)


def judge(runs: Path, out: Path) -> None:
    param_search.RUNS_DIR = runs
    cases = []
    for record in records():
        sheet = record["versions"][-1]["sheet"]
        rows = []
        for setting in param_search.settings(sheet):
            for symbol in sheet["markets"]:
                got = json.loads(param_search.cache_path(record, setting, symbol).read_text(encoding="utf-8"))
                rows += [[param_search.key(setting), *r] for r in got]
        trades = param_search.frame(rows)
        for shift in (0.0, 0.03, 0.3):
            t = trades.copy()
            t["ret"] = t["ret"] + shift
            t["stress"] = t["stress"] + shift
            for prior, family in ((0, []), (32000, [0.001] * 40 + [0.6] * 400)):
                v = param_search.judge(t, sheet, prior, family)
                cases.append({"sheet": sheet, "version": len(record["versions"]), "shift": shift, "prior": prior,
                              "family": family, "verdict": json.loads(json.dumps(v, default=lambda o: o.item()))})
                print(sheet["name"], shift, prior, len(v["reasons"]), v["final"], flush=True)
    out.write_text(json.dumps({"holdout_start": int(param_search.HOLDOUT_START.timestamp()), "cases": cases}),
                   encoding="utf-8")


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "run":
        run(Path(sys.argv[2]), set(sys.argv[3].split(",")) if len(sys.argv) > 3 else None)
    elif mode == "judge":
        judge(Path(sys.argv[2]), Path(sys.argv[3]))
    else:
        sys.exit(f"unknown mode {mode}")
    print("done", flush=True)
