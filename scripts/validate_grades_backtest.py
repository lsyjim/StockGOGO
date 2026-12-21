import pandas as pd, numpy as np
from pathlib import Path
PROJECT=Path(__file__).resolve().parents[1]   # 專案資料夾
d=pd.read_csv(PROJECT/'backtest_results'/'bp16_verify'/'trades.csv',
  usecols=['as_of','symbol','grade','regime','ret_5_net','ret_10_net','ret_20_net'],dtype={'symbol':str},low_memory=False)
d['as_of']=pd.to_datetime(d.as_of)
for h in (5,10,20):
    c=f'ret_{h}_net'
    d[f'ex{h}']=d[c]-d.groupby('as_of')[c].transform('mean')   # 相對同日全體平均
order=['A','B','C','WAIT','SKIP','SELL']
def tab(g):
    r=g.groupby('grade').agg(n=('ret_20_net','count'),
      r5=('ret_5_net','mean'),r20=('ret_20_net','mean'),med20=('ret_20_net','median'),
      win20=('ret_20_net',lambda x:(x>0).mean()*100),ex5=('ex5','mean'),ex20=('ex20','mean'),
      exwin20=('ex20',lambda x:(x>0).mean()*100))
    return r.reindex([o for o in order if o in r.index]).round(2)
print('== 全期間 2019-08~2026-08 (逐日, %) ==');print(tab(d.dropna(subset=['ret_20_net'])))
print('\n0050 in universe:', '0050' in set(d.symbol))
# 首次轉入：前一筆不是同評級
d=d.sort_values(['symbol','as_of'])
d['prev']=d.groupby('symbol').grade.shift()
f=d[(d.grade!=d.prev)]
print('\n== 首次轉入該評級當天（較接近實際進場次數）==');print(tab(f.dropna(subset=['ret_20_net'])))
d['year']=d.as_of.dt.year
print('\n== 各年度 20日超額報酬 ex20 (%) ==')
print(d.pivot_table(index='year',columns='grade',values='ex20',aggfunc='mean').reindex(columns=order).round(2))
print('\n== 各年度 20日報酬 r20 (%) ==')
print(d.pivot_table(index='year',columns='grade',values='ret_20_net',aggfunc='mean').reindex(columns=order).round(2))
print('\n== 依大盤環境 ex20 ==')
print(d.pivot_table(index='regime',columns='grade',values='ex20',aggfunc='mean').reindex(columns=order).round(2))
print(d.pivot_table(index='regime',columns='grade',values='ex20',aggfunc='count').reindex(columns=order))
if '0050' in set(d.symbol):
    z=d[d.symbol=='0050'].dropna(subset=['ret_20_net'])
    print('\n0050 每日進場持有20日平均報酬', round(z.ret_20_net.mean(),2), '勝率', round((z.ret_20_net>0).mean()*100,1))
