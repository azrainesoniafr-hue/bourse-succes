"""The research rules' raw signal arrays, Python against Rust (rust/src/bin/research_sig.rs). Read-only.

Python side, in an isolated copy of the backend image (see py_ref.py for the docker run line):
    python /scratch/research_sig.py dump <RULE,RULE..> <SYMBOL> --from YYYY-MM-DD --to YYYY-MM-DD --every K [--out dir]
writes <dir>/<RULE>_<SYMBOL>_sig.json: at every K-th M15 close of the period, the arrays run_rule returns on the
windows the adapter hands it (24 000 M15 bars, 1 999 closed M1 bars): entries with fill, stop, target and time exit,
and the bars flagged exit_long / exit_short (paper's exit_due reads those; the validator never does).
Then on the host:
    python research/rust_port/research_sig.py compare <python dir> <rust dir>
Exit code 1 on any difference; floats compared exactly.
"""
import json
import sys
from pathlib import Path


def dump(args):
    import numpy as np
    import pandas as pd
    sys.path.insert(0, "/app")
    from strategy_validation.data_loader import CSVDataLoader
    from strategies.implementations.research_rules_strategy import run_rule

    opt = lambda flag, default=None: args[args.index(flag) + 1] if flag in args else default  # noqa: E731
    names, symbol = args[0].split(","), args[1]
    every = int(opt("--every"))
    out = Path("/scratch") / opt("--out", "py_sig")
    out.mkdir(parents=True, exist_ok=True)
    loader = CSVDataLoader()
    m15, m1 = loader.load(symbol, "M15"), loader.load(symbol, "M1")
    tz = m15.index.tz
    j0, j1 = (int(m15.index.searchsorted(pd.Timestamp(opt(f), tz=tz))) for f in ("--from", "--to"))
    def sec(t):   # naive seconds on the server clock, as Rust stamps bars
        t = pd.Timestamp(t)
        return int((t.tz_localize(None) if t.tzinfo else t).value // 10**9)
    num = lambda x: None if x != x else float(x)  # noqa: E731
    for name in names:
        calls = []
        for j in range(j0, j1, every):
            closed_at = m15.index[j] + pd.Timedelta(minutes=15)
            pos = int(m1.index.searchsorted(closed_at - pd.Timedelta(minutes=1), side="right"))
            df = m15.iloc[max(0, j + 1 - 24_000):j + 1]
            df_m1 = m1.iloc[max(0, pos - 1999):pos]
            sig, m, n = run_rule(name, symbol, df, df_m1)
            ent = np.flatnonzero(sig["entry"] != 0)
            calls.append({
                "t": sec(m15.index[j]), "n": int(n), "mn": int(m.n), "max_per_day": int(sig.get("max_per_day", 1)),
                "entries": [[sec(m.t[k]), int(sig["entry"][k]), num(sig["entry_px"][k]), num(sig["sl"][k]),
                             num(sig["tp"][k]), int(sig["exit_at"][k])] for k in ent],
                "exit_long": [sec(m.t[k]) for k in np.flatnonzero(sig["exit_long"])],
                "exit_short": [sec(m.t[k]) for k in np.flatnonzero(sig["exit_short"])],
            })
        (out / f"{name}_{symbol}_sig.json").write_text(json.dumps(calls))
        print(f"{name} {symbol}: {len(calls)} calls, {sum(len(c['entries']) for c in calls)} entries", flush=True)


def compare(py_dir, rs_dir):
    bad = 0
    for p in sorted(Path(py_dir).glob("*_sig.json")):
        r = Path(rs_dir) / p.name
        if not r.exists():
            print(f"{p.stem}: no Rust file")
            bad += 1
            continue
        a, b = json.loads(p.read_text()), json.loads(r.read_text())
        diffs = [i for i, (x, y) in enumerate(zip(a, b)) if x != y]
        if len(a) != len(b) or diffs:
            bad += 1
            i = diffs[0] if diffs else min(len(a), len(b))
            print(f"{p.stem}: DIFFERENT ({len(a)} vs {len(b)} calls, first at call {i})")
            if diffs:
                for key in a[i]:
                    if a[i][key] != b[i][key]:
                        x, y = a[i][key], b[i][key]
                        if isinstance(x, list):
                            k = next((k for k, (u, v) in enumerate(zip(x, y)) if u != v), min(len(x), len(y)))
                            print(f"   {key}: {len(x)} vs {len(y)}, first at {k}: {x[k:k+1]} vs {y[k:k+1]}")
                        else:
                            print(f"   {key}: {x} vs {y}")
            continue
        n_ent = sum(len(c["entries"]) for c in a)
        n_ex = sum(len(c["exit_long"]) + len(c["exit_short"]) for c in a)
        print(f"{p.stem}: IDENTICAL, {len(a)} calls, {n_ent} entries, {n_ex} exit flags")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    if sys.argv[1] == "dump":
        dump(sys.argv[2:])
    else:
        compare(sys.argv[2], sys.argv[3])
