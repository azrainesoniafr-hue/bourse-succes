import sys, json
sys.path.insert(0,"."); sys.path.insert(0,"../prop_strategies")
import pandas as pd, numpy as np
import rules_chalom as RC, portfolio as P
from stage2 import acc_frame, rule_table, TEST, passing
P.RISK=1.0
frozen=json.load(open("results/basket_frozen.json"))["pairs"]
fr=[]
for pr in frozen:
    rule=next(r for r in passing() if r.split()[1]==pr["rule"]); fn,p,_=rule_table()[rule]; m=RC.market(pr["symbol"])
    fr.append(acc_frame(m,fn(m,p),f"{pr['rule']}_{pr['symbol']}",pr["symbol"]))
c=pd.concat(fr,ignore_index=True); c=c[(c.entry_time>=TEST[0])&(c.entry_time<TEST[1])]
print("candidats",len(c), c.groupby("strategy").r.agg(["size","sum","mean"]).round(3).to_dict("index"))
def go(prio,label):
    d=c.assign(prio=prio); t,why,st,bal=P.account(d,ftmo=False); print(label,"trades",len(t),"R",round(t.r.sum(),2),"par symbole",t.groupby("symbol").r.agg(["size","sum"]).round(2).to_dict("index"))
go(1.0,"mon rapport (ex aequo: US100 d'abord)")
go(np.where(c.symbol=="US500",2.0,1.0),"US500 d'abord")
go(np.where(c.symbol=="US100",2.0,1.0),"US100 d'abord")
rng=np.random.default_rng(1); L=[]
for k in range(300):
    key={(t):rng.random() for t in c.entry_time.unique()}
    pr=[ (1.0 if (key[t]<.5)==(s=="US100") else 2.0) for t,s in zip(c.entry_time,c.symbol)]
    t,_,_,_=P.account(c.assign(prio=pr),ftmo=False); L.append(t.r.sum())
print("tirage au sort a chaque jour: moyenne",round(np.mean(L),2),"min",round(min(L),2),"max",round(max(L),2))
for s in ("US100","US500"):
    d=c[(c.symbol==s)&c.strategy.str.startswith("CHALOM_CREUX_US")]; print("R2 seul",s,len(d),round(d.r.sum(),2))
