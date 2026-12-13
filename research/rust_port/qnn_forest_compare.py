"""QNN_REGIME's forest, Rust against sklearn, field by field. Read-only.

rust/target/release/qnn_forest <SYM> backtest-data 160,2000,-40 <scratch>/qnn_<SYM>.json writes Rust's H4 features,
trees (300 per L) and P(up) on every row; this rebuilds them with the validator's own code in an isolated copy of
the backend image (same docker run as py_ref.py) and compares:
  python /scratch/qnn_forest_compare.py <SYM> /scratch/qnn_<SYM>.json
Features, tree structure, thresholds, leaf values and accuracy must be identical; P(up) is summed here with n_jobs=1
(estimator order, as Rust); the validator sums with n_jobs=-1, whose thread order moves the last bit.
"""
import json, sys
import numpy as np
sys.path.insert(0, "/app")
from strategy_validation.validator import StrategyValidator
from strategies.implementations import qnn_regime_strategy as q

sym, path = sys.argv[1], sys.argv[2]
r = json.load(open(path))
nan = lambda rows: np.array([[np.nan if v is None else v for v in row] for row in rows], dtype=float)
v = StrategyValidator()
h4 = v._ensure_qnn_columns(v._ensure_indicator_columns(v.loader.load(sym, "H4"), "H4"), "H4")
t = h4.index.tz_localize(None).values.astype("datetime64[s]").astype("int64")
assert np.array_equal(t, np.array(r["t"])), "H4 bars differ"
feat = h4[q._QNN_FEAT_COLS].to_numpy()
rf = nan(r["feat"])
same = (feat.view(np.int64) == rf.view(np.int64)) | (np.isnan(feat) & np.isnan(rf))
print(f"{sym}: {len(t)} H4 bars, features identical: {same.all()} ({(~same).sum()} cells differ)")
ok = bool(same.all())
for fit in r["fits"]:
    L = fit["len"]
    clf, acc, classes = q._train_or_load(sym, h4.iloc[:L], cache_ns=f"chk{L}:")
    if clf is None or fit.get("model", 1) is None:
        print(f"  L={L}: python model {clf is not None}, rust model {fit.get('model', 1) is not None}")
        ok &= (clf is None) == (fit.get("model", 1) is None)
        continue
    bad_trees = 0
    for est, rt in zip(clf.estimators_, fit["trees"]):
        tr = est.tree_
        leaf = tr.children_left == -1
        mine = (np.where(leaf, -2, tr.feature), np.where(leaf, -2.0, tr.threshold), tr.children_left, tr.value[:, 0, 1])
        theirs = (np.array(rt["feature"]), np.array(rt["threshold"]), np.array(rt["left"]), np.array(rt["value"]))
        bad_trees += not all(a.shape == b.shape and np.array_equal(a, b) for a, b in zip(mine, theirs))
    rows = ~np.isnan(feat).any(axis=1)
    clf.n_jobs = 1
    p = np.full(len(feat), np.nan)
    p[rows] = clf.predict_proba(feat[rows])[:, list(classes).index(1)]
    rp = np.array([np.nan if x is None else x for x in fit["p_up"]])
    p_same = (p.view(np.int64) == rp.view(np.int64)) | (np.isnan(p) & np.isnan(rp))
    near = np.nanmin(np.minimum(np.abs(p[rows] - 0.52), np.abs(p[rows] - (1 - 0.52))))
    print(f"  L={L}: trees {len(clf.estimators_)}/{len(fit['trees'])}, differing {bad_trees}, acc {acc} vs {fit['acc']}, "
          f"P(up) identical {p_same.all()} ({(~p_same).sum()} differ), closest P(up) to 0.52/0.48: {near:.3g}")
    ok &= bad_trees == 0 and acc == fit["acc"] and bool(p_same.all()) and len(clf.estimators_) == len(fit["trees"])
print(sym, "IDENTICAL" if ok else "DIFFERENT")
