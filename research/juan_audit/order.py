import sys; sys.path.insert(0, sys.argv[1]); sys.path.insert(0,"../research/prop_strategies")
import numpy as np, pandas as pd, analyse as A
d=A.prep(sys.argv[2]+"/juan_long.pkl")
LIVE=["EURUSD","GBPUSD","USDJPY","EURJPY","GBPJPY","XAUUSD","XAGUSD","US100.cash","US500.cash","USOIL.cash","UKOIL.cash","US30.cash","BTCUSD","AUDUSD","USDCAD","USDCHF","NZDUSD","AUDJPY"]
def go(key):
    q=d.assign(k=key).sort_values(["et","k"]).reset_index(drop=True); t,_=A.account(q); dd=t.sort_values("xt").acc_r.cumsum(); day=t.groupby(t.xt.dt.date).acc_r.sum()
    return len(t),t.acc_r.sum(),t.acc_r.mean(),float((dd.cummax()-dd).max()),int((day>=3).sum()),len(day)
print("ordre du Live:",[round(x,2) for x in go(d.sym.map({s:i for i,s in enumerate(LIVE)}))])
rng=np.random.default_rng(3); L=[go(rng.random(len(d))) for _ in range(40)]
a=np.array([x[1] for x in L]); print("40 ordres au hasard: somme R moyenne",round(a.mean(),1),"min",round(a.min(),1),"max",round(a.max(),1),"part positive",round(100*float((a>0).mean())),"%  jours >=3R (moy)",round(np.mean([x[4] for x in L]),1),"sur",round(np.mean([x[5] for x in L])))
y=d.groupby("sym").apply(lambda g: pd.Series({"brut":g.r_raw.sum(),"compte":g.acc_r.sum()})); print("signe different:",[s for s in y.index if np.sign(y.brut[s])!=np.sign(y.compte[s])])
