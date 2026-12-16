"""The validation page's reports computed by the backend's own Python on a read-only export, for the Rust port.

    python py_reports.py ref <dump dir> <out.json>      in the isolated backend container (see py_ref.py)
    python py_reports.py compare <python out.json> <rust out.json>

The export is reports_dump.sh: one file per query the reports make. A fake database serves those files to the
report functions themselves (routes.get_pbo, routes._optimizer_bh, forward_report, forward_gate, portfolio_report,
load_best_per_symbol), so the Python run is the route's code, not a copy. `ref` also writes <dump dir>/context.json:
what the reports read from the strategy registry and the settings (strategies live may run, the freeze manifest and
the code fingerprints, the trial count) and the report time. Rust reads it: that part stays Python until the
registry is ported.

best_per_symbol_all_approved runs the same rule with every stored pair approved: no pair is approved today, so the
real run alone never reaches the ranking.
"""
import asyncio
import copy
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, "/app")


def plain(v):
    """mongoexport's relaxed extended JSON back to what Motor returns."""
    if isinstance(v, dict):
        if "$numberDouble" in v:
            return float(v["$numberDouble"])
        if "$numberLong" in v or "$numberInt" in v:
            return int(v.get("$numberLong", v.get("$numberInt")))
        if "$oid" in v:
            return v["$oid"]
        return {k: plain(x) for k, x in v.items()}
    if isinstance(v, list):
        return [plain(x) for x in v]
    return v


def key(collection, query):
    return collection, json.dumps(query, sort_keys=True)


class Cursor:
    def __init__(self, docs):
        self.docs = docs

    def sort(self, *_args, **_kwargs):   # the export is already in the query's order
        return self

    async def to_list(self, length=None):
        return copy.deepcopy(self.docs)


class Collection:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def find(self, query, _fields=None):
        if self.name == "paper_signal_outcomes" and "strategy" in query:   # forward_gate: one pair's followed signals
            names = set(query["strategy"]["$in"])
            docs = [t for t in self.db.files["solo_signals"] if t.get("strategy") in names
                    and t.get("symbol") == query["symbol"]]
            assert query["opened_at"] == {"$gte": self.db.forward_start} and query["closed_at"] == {"$ne": None}
            assert query["gate"] == {"$in": ["taken", "position_rule", "position_open"]}
            return Cursor(docs)
        return Cursor(self.db.files[self.db.queries[key(self.name, query)]])


class FakeDB:
    def __init__(self, dump: Path, forward_start: str):
        self.files = {p.stem: plain(json.loads(p.read_text(encoding="utf-8"))) for p in dump.glob("*.json")
                      if p.stem != "context"}
        self.forward_start = forward_start
        self.queries = {
            key("strategy_validations", {"weekly_returns": {"$exists": True}, "error": None,
                                         "tests.in_sample_trades": {"$gte": 30}}): "weekly",
            key("strategy_validations", {"optimizer.p_value": {"$type": "number"}}): "bh_rows",
            key("paper_accounts", {}): "accounts",
            key("paper_trades", {"opened_at": {"$gte": forward_start}}): "fwd_trades",
            key("strategy_validations", {"controls.return_per_trade": {"$exists": True}}): "rpt",
            key("paper_signal_outcomes", {}): "outcomes",
            key("trade_excursions", {}): "excursions",
            key("strategy_validations", {"portfolio_trades": {"$exists": True}, "error": None}): "portfolio",
        }

    def __getitem__(self, name):
        return Collection(self, name)


async def reference(dump: Path, out: Path) -> None:
    import strategies.implementations  # noqa: F401  registers the strategies, as server.py does
    from api.routes import validation_routes as routes
    from config.settings import get_settings
    from database.repositories.validation_repository import ValidationRepository
    from strategies.strategy_factory import StrategyFactory
    from strategy_validation import best_per_symbol as bps
    from strategy_validation import forward_test as fwd
    from strategy_validation import validator
    from strategy_validation.portfolio import portfolio_report

    now = datetime.now(timezone.utc)
    db = FakeDB(dump, fwd.FORWARD_START)
    disabled = get_settings().live_disabled_strategies
    result = {"pbo": await routes.get_pbo(db=db)}

    docs = db.files["results"]
    result["optimizer_summary"] = await routes._optimizer_bh(ValidationRepository(db), docs)
    result["bh_marks"] = [d["optimizer"].get("bh_survives") if isinstance(d.get("optimizer"), dict) else None for d in docs]

    result["forward"] = await fwd.forward_report(db, now=now)
    result["portfolio"] = await portfolio_report(db)
    result["best_per_symbol"] = await bps.load_best_per_symbol(db, disabled)
    all_approved = FakeDB(dump, fwd.FORWARD_START)
    for v in all_approved.files["rpt"]:
        v.setdefault("tests", {})["approved"] = True
    result["best_per_symbol_all_approved"] = await bps.load_best_per_symbol(all_approved, disabled)
    gates = []   # every stored pair through the gate, half of them approved by their backtest
    for k, v in enumerate(db.files["rpt"]):
        gates.append(await fwd.forward_gate(db, {"strategy_name": v["strategy_name"], "symbol": v["symbol"],
                                                 "controls": v.get("controls"),
                                                 "tests": {"approved": k % 2 == 0}}))
    result["pair_forward"] = gates

    names = {a.get("strategy", "") for a in db.files["accounts"]} | {t.get("strategy", "") for t in db.files["fwd_trades"]}
    names |= {StrategyFactory.resolve_name(v["strategy_name"]) for v in db.files["rpt"]}
    context = {
        "now": now.isoformat(),
        "n_validation_trials": validator.N_VALIDATION_TRIALS,
        "available": bps.live_available_strategies(disabled),
        "frozen": fwd.load_manifest(),
        "fingerprints": {n: fwd.strategy_fingerprint(n) for n in sorted(names)},
    }
    (dump / "context.json").write_text(json.dumps(context, indent=1), encoding="utf-8")
    out.write_text(json.dumps(result, default=float), encoding="utf-8")
    print(f"python reports written: {len(result['forward']['strategies'])} forward strategies, "
          f"{len(result['portfolio']['accounts'])} accounts, {len(gates)} pairs")


def diff(a, b, path, out):
    if isinstance(a, bool) or isinstance(b, bool):
        if a is not b:
            out.append((path, a, b))
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)):
        if not (a == b or (isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b))):
            out.append((path, a, b))
    elif isinstance(a, dict) and isinstance(b, dict):
        for k in a.keys() | b.keys():
            if k not in a or k not in b:
                out.append((f"{path}.{k}", a.get(k, "<absent>"), b.get(k, "<absent>")))
            else:
                diff(a[k], b[k], f"{path}.{k}", out)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append((f"{path}[len]", len(a), len(b)))
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{path}[{i}]", out)
    elif a != b:
        out.append((path, a, b))


def compare(py: Path, rs: Path) -> int:
    a, b = json.loads(py.read_text(encoding="utf-8")), json.loads(rs.read_text(encoding="utf-8"))
    bad = 0
    for section in a:
        out = []
        diff(a[section], b.get(section, "<absent>"), section, out)
        print(f"{section:32s} {'IDENTICAL' if not out else f'{len(out)} DIFFERENCES'}")
        for d in out[:10]:
            print("   ", d)
        bad += len(out)
    return 1 if bad else 0


if __name__ == "__main__":
    if sys.argv[1] == "ref":
        asyncio.run(reference(Path(sys.argv[2]), Path(sys.argv[3])))
    else:
        sys.exit(compare(Path(sys.argv[2]), Path(sys.argv[3])))
