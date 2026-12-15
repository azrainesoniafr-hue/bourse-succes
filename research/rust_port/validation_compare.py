"""Rust's validation (simulate --validate) against the results Python stored in MongoDB, value by value.

    python validation_compare.py <rust out dir> <mongoexport .jsonl of strategy_validations>

Every key the Rust file holds is compared with the stored result, exactly (no tolerance); `controls` only on the keys
Rust computes so far. Read-only: the export is made with mongoexport, nothing is written to the database.
"""
import json
import sys
from pathlib import Path

SKIP = {"load_s", "validate_s", "validated_at", "leaderboard_rank"}   # the clock, and the rank the leaderboard sets after the run


def plain(v):
    """mongoexport's relaxed extended JSON back to plain values."""
    if isinstance(v, dict):
        for tag in ("$numberDouble", "$numberLong", "$numberInt"):
            if tag in v:
                return float(v[tag]) if tag == "$numberDouble" else int(v[tag])
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [plain(x) for x in v]
    return v


def diff(rust, ref, path, out):
    if isinstance(rust, dict):
        if not isinstance(ref, dict):
            out.append((path, rust, ref))
            return
        for k, v in rust.items():
            if k in SKIP:
                continue
            if k not in ref:
                out.append((f"{path}.{k}", v, "<absent>"))
            else:
                diff(v, ref[k], f"{path}.{k}", out)
        if path.endswith("weekly_returns") or path.endswith("years"):
            for k in ref.keys() - rust.keys():
                out.append((f"{path}.{k}", "<absent>", ref[k]))
    elif isinstance(rust, list):
        if not isinstance(ref, list) or len(rust) != len(ref):
            out.append((path + "[len]", len(rust), len(ref) if isinstance(ref, list) else ref))
            return
        for i, (a, b) in enumerate(zip(rust, ref)):
            diff(a, b, f"{path}[{i}]", out)
    elif rust != ref or type(rust) is bool and type(ref) is not bool:
        out.append((path, rust, ref))


def main() -> None:
    rust_dir, export = Path(sys.argv[1]), Path(sys.argv[2])
    refs = {}
    for line in export.read_text(encoding="utf-8").splitlines():
        doc = plain(json.loads(line))
        refs[(doc["strategy_name"], doc["symbol"])] = doc
    same = differ = missing = 0
    by_key = {}
    for (strategy, symbol), ref in sorted(refs.items()):
        path = rust_dir / f"{strategy}_{symbol}_validation.json"
        if not path.exists():
            missing += 1
            continue
        out = []
        diff(json.loads(path.read_text(encoding="utf-8")), ref, "", out)
        if out:
            differ += 1
            keys = sorted({p.split("[")[0] for p, _, _ in out})
            for k in keys:
                by_key[k] = by_key.get(k, 0) + 1
            print(f"DIFF {strategy} {symbol}: {len(out)} values, keys {keys}")
            for p, a, b in out[:4]:
                print(f"     {p}: rust {a!r} python {b!r}")
        else:
            same += 1
    print(f"\n{same} identical, {differ} different, {missing} without a Rust file, of {len(refs)} stored results")
    for k, n in sorted(by_key.items(), key=lambda x: -x[1]):
        print(f"  {k}: {n} pairs")


if __name__ == "__main__":
    main()
