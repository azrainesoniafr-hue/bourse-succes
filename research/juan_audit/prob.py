import sys; sys.path.insert(0, sys.argv[1]); sys.path.insert(0,"../research/prop_strategies")
import numpy as np, pandas as pd, analyse as A
d=A.prep(sys.argv[2]+"/juan_long.pkl"); tr,_=A.account(d); tr=tr.sort_values("xt")
day=tr.groupby(tr.xt.dt.normalize()).acc_r.sum(); idx=pd.date_range(day.index.min(),day.index.max(),freq="D",tz="UTC"); day=day.reindex(idx,fill_value=0.)
w=day.rolling(19).sum().dropna(); print("fenetres de 19 jours:",len(w),"part a +13,6 R ou plus:",round(100*float((w>=13.6).mean()),1),"%  a -5 R ou moins:",round(100*float((w<=-5).mean()),1),"%  mediane",round(float(w.median()),1))
res={}
for risk in (0.5,1.0):
    out={"pass":0,"fail_total":0,"fail_daily":0,"open":0}; days=[]
    for s in pd.date_range("2022-09-01","2026-06-01",freq="MS",tz="UTC"):
        q=tr[tr.et>=s]; bal=0.; cur=None; start=0.; r="open"
        for t in q.itertuples():
            dd=t.xt.normalize()
            if dd!=cur: cur,start=dd,bal
            eff=risk if bal>=0 else risk*0.5                      # the bot's rule: half the risk in drawdown
            bal+=t.acc_r*eff
            if start-bal>=5.: r="fail_daily"; break
            if bal<=-10.: r="fail_total"; break
            if bal>=10.: r="pass"; days.append((t.xt-s).days); break
        out[r]+=1
    res[risk]=(out,np.median(days) if days else None)
print("challenge phase 1, un depart par mois, P&L realise seulement, 0,5 x le risque sous le capital:"); 
for k,v in res.items(): print(" risque",k,"%",v[0],"jours median pour reussir",v[1])
# live closed + open in R for the report
