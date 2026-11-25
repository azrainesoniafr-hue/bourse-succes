# Independent rewrite of R2 (plain pandas, no engine): points, dollars, R. TEST window 2023-11-12 to 2026-10-31.
import sys; sys.path.insert(0,"../research/chalom"); sys.path.insert(0,"../research/prop_strategies")
import numpy as np, pandas as pd
import rules_chalom as RC
from engine import run
A,B=pd.Timestamp("2023-11-12"),pd.Timestamp("2026-10-31")
def rsi2(c):
    d=np.diff(c,prepend=np.nan); up=np.where(d>0,d,0.); dn=np.where(d<0,-d,0.); au=ad=np.nan; out=np.full(len(c),np.nan)
    for i in range(1,len(c)):
        if i==2: au=(up[1]+up[2])/2; ad=(dn[1]+dn[2])/2
        elif i>2: au=(au*1+up[i])/2; ad=(ad*1+dn[i])/2
        if i>=2: out[i]=100. if ad==0 else 100-100/(1+au/ad)
    return out
def wilder_atr(h,l,c,n=14):
    tr=np.maximum(h-l,np.maximum(abs(h-np.roll(c,1)),abs(l-np.roll(c,1)))); tr[0]=h[0]-l[0]
    a=np.full(len(c),np.nan); a[n-1]=tr[:n].mean()
    for i in range(n,len(c)): a[i]=(a[i-1]*(n-1)+tr[i])/n
    return a
for s in ("US100","US500"):
    z=np.load(f"../research/prop_strategies/data/{s}_M15.npz"); t=pd.DatetimeIndex(z["t"].astype("datetime64[ns]"))
    x=pd.DataFrame({k:z[k].astype(float) for k in "ohlc"},index=t)
    d=x.groupby(x.index.normalize()).agg(o=("o","first"),h=("h","max"),l=("l","min"),c=("c","last"))
    o,h,l,c=(d[k].to_numpy() for k in "ohlc"); a=wilder_atr(h,l,c); r=rsi2(c)
    s200=pd.Series(c).rolling(200).mean().to_numpy(); s5=pd.Series(c).rolling(5).mean().to_numpy()
    rows=[]; busy=-1
    for k in range(205,len(c)-1):
        if k<busy: continue
        sc=int(r[k]<10)+int((c[k]-l[k])<0.2*(h[k]-l[k]))+int(c[k]<min(c[k-3:k]))+int(c[k]<c[k-1]<c[k-2]<c[k-3])
        if sc<2 or c[k]<=s200[k]: continue
        sl=c[k]-3*a[k]; e=o[k+1]; out=None
        for j in range(k+1,len(c)):
            if l[j]<=sl: out=(j,min(o[j],sl) if j>k+1 else sl,"stop"); break
            if j-k>=5 or c[j]>s5[j] or c[j]>h[j-1]:
                if j+1<len(c): out=(j+1,o[j+1],"exit")
                break
        if out is None: continue
        busy=out[0]-(0 if out[2]=="exit" else 0)
        rows.append((d.index[k+1],e,sl,out[1],out[2],e-sl,(out[1]-e),(out[1]-e)/(e-sl)))
    f=pd.DataFrame(rows,columns="jour entree stop sortie motif risque_pts gain_pts R_brut".split())
    f=f[(f.jour>=A)&(f.jour<B)]
    m=RC.market(s); tr=run(m,RC.creux(m,RC.RULES_M15["R2 CHALOM_CREUX"][1])); tr=tr[(tr.entry_time>=A)&(tr.entry_time<B)]
    print(f"== {s}: a la main {len(f)} trades, somme R brute {f.R_brut.sum():+.2f} | moteur {len(tr)} trades, brut {tr.gross_r.sum():+.2f}, net {tr.r.sum():+.2f}, swap {tr.swap_r.sum():+.2f}, commission {tr.comm_r.sum():.2f}")
    print(f"   risque moyen {f.risque_pts.mean():.0f} points = {f.risque_pts.mean():.0f} $ par lot ; pour 100 $ de risque : {100/f.risque_pts.mean():.2f} lot. Gain moyen par trade {f.gain_pts.mean():+.1f} points. Trade gagnant moyen {f.gain_pts[f.gain_pts>0].mean():+.0f} pts = {f.R_brut[f.R_brut>0].mean():+.2f} R ; stops touches {int((f.motif=='stop').sum())}")
    q=tr.assign(d=tr.entry_time.dt.normalize()).merge(f,left_on="d",right_on="jour")
    print(f"   memes jours {len(q)} ; ecart max sur l'entree {abs(q.entry-q.entree).max():.2f} pts, sur R brut {abs(q.gross_r-q.R_brut).max():.4f}")
    print(q[["jour","entree","entry","stop","sortie","exit","risque_pts","R_brut","gross_r","r"]].head(4).round(2).to_string(index=False))
