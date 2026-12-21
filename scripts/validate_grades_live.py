import pandas as pd, numpy as np, os, sqlite3, json
from pathlib import Path
PROJECT=Path(__file__).resolve().parents[1]   # 專案資料夾
d=pd.read_csv(PROJECT/'backtest_results'/'bp16_verify'/'trades.csv',
  usecols=['as_of','symbol','grade','entry','exit_5','exit_20','ret_20_net'],dtype={'symbol':str},low_memory=False)
d['as_of']=pd.to_datetime(d.as_of)
d['ex20']=d.ret_20_net-d.groupby('as_of').ret_20_net.transform('mean')
a=d[d.grade=='A'].dropna(subset=['ret_20_net'])
print('A級 不同股票數',a.symbol.nunique())
s=a.groupby('symbol').agg(n=('ex20','size'),ex=('ex20','mean'),tot=('ex20','sum')).sort_values('tot',ascending=False)
print(s.head(6).round(2)); 
top5=s.index[:5]
print('去掉貢獻最大5檔後 A ex20 =',round(a[~a.symbol.isin(top5)].ex20.mean(),2),' n=',(~a.symbol.isin(top5)).sum())
print('A 2019-2024 ex20 =',round(a[a.as_of<'2025-01-01'].ex20.mean(),2),'n=',(a.as_of<'2025-01-01').sum(),
      '| 2025後 =',round(a[a.as_of>='2025-01-01'].ex20.mean(),2),'n=',(a.as_of>='2025-01-01').sum())
# 以日期聚類的 t 值（避免重疊樣本灌水）
for g in ['A','B','C','SKIP','SELL']:
    x=d[d.grade==g].dropna(subset=['ex20']).groupby('as_of').ex20.mean()
    print(g,'日均ex20',round(x.mean(),2),'t≈',round(x.mean()/x.std()*np.sqrt(len(x)/20),2),'(有效樣本以20日重疊折算)')
# ---- price book ----
d=d.sort_values(['symbol','as_of'])
pb=[]
for sym,g in d.groupby('symbol'):
    dates=g.as_of.values; e5=g.exit_5.values
    for i in range(len(g)-6):
        if not np.isnan(e5[i]): pb.append((sym,pd.Timestamp(dates[i+6]),e5[i]))
c=sqlite3.connect((PROJECT/'watchlist_v4.db').as_uri()+'?mode=ro',uri=True)   # 唯讀
h=pd.read_sql("select id,symbol,analysis_date,recommendation,analysis_data from analysis_history",c)
h['date']=pd.to_datetime(h.analysis_date.str[:10])
h['px']=h.analysis_data.map(lambda s: (json.loads(s) or {}).get('current_price') if s else None)
for r in h.itertuples():
    if r.px: pb.append((r.symbol,r.date,float(r.px)))
for r in c.execute("select symbol,trading_date,result_json from analysis_snapshot"):
    try:
        px=json.loads(r[2]).get('current_price')
        if px: pb.append((r[0],pd.Timestamp(r[1]),float(px)))
    except: pass
for r in c.execute("select symbol,as_of_date,t_close,t1_date,t1_close from recall_cache"):
    if r[2]: pb.append((r[0],pd.Timestamp(r[1]),r[2]))
    if r[4] and r[3]: pb.append((r[0],pd.Timestamp(r[3]),r[4]))
pb=pd.DataFrame(pb,columns=['symbol','date','px']).groupby(['symbol','date']).px.last().reset_index()
print('\nprice book 筆數',len(pb),'最晚',pb.date.max())
# ---- live forward test ----
G={'A','B','C','WAIT','SKIP','SELL'}
h['grade']=h.recommendation.map(lambda s: s.split('|')[-1].strip() if s else None)
h['grade']=h.grade.where(h.grade.isin(G),'舊版格式')
h=h.sort_values('id').groupby(['symbol','date']).last().reset_index()
pbg={k:v.set_index('date').px for k,v in pb.groupby('symbol')}
def fwd(sym,t,p0,cal,tol):
    s=pbg.get(sym)
    if s is None or not p0: return np.nan
    tgt=t+pd.Timedelta(days=cal); w=s[(s.index>=tgt-pd.Timedelta(days=tol))&(s.index<=tgt+pd.Timedelta(days=tol))]
    if w.empty: return np.nan
    i=np.argmin(abs((w.index-tgt).days)); return (w.iloc[i]/p0-1)*100
for cal,lab in ((7,'r5'),(28,'r20'),(84,'r60')):
    h[lab]=[fwd(r.symbol,r.date,r.px,cal,3 if cal<20 else 5) for r in h.itertuples()]
    h['ex_'+lab]=h[lab]-h.groupby('date')[lab].transform('mean')
print('\n== 前瞻驗證：你當時真實存下的判讀（去重後 %d 筆, %s~%s）=='%(len(h),h.date.min().date(),h.date.max().date()))
order=['A','B','C','WAIT','SKIP','SELL','舊版格式']
t=h.groupby('grade').agg(n=('px','size'),n20=('r20','count'),r5=('r5','mean'),r20=('r20','mean'),
   win20=('r20',lambda x:(x.dropna()>0).mean()*100),ex20=('ex_r20','mean'),n60=('r60','count'),r60=('r60','mean'))
print(t.reindex([o for o in order if o in t.index]).round(2))
out=PROJECT/'backtest_results'/'validation'/'live.csv'
out.parent.mkdir(parents=True,exist_ok=True)
h.drop(columns=['analysis_data']).to_csv(out,index=False)
print('\n明細已存到',out)
