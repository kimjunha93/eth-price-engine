"""python orders.py FZblend > FZblend.csv"""
import numpy as np,pandas as pd,sys
from engine import root,coins,read,raw
v=root/'results'
x=pd.read_csv(v/'curve.csv',index_col=0)
z=np.load(v/'orders.npz',allow_pickle=False)
m=sys.argv[1];rows=z['model']==x.columns.get_loc(m)
i=z['day'][rows];k=z['coin'][rows];w=z['gross'][rows]
px=read(raw/'bithumb_daily.csv').pivot(columns='coin',values='open').loc[pd.to_datetime(x.index),coins].values[i,k]
pd.DataFrame(dict(date=x.index[i],coin=np.array(coins)[k],side=np.where(w>0,'BUY','SELL'),open_krw=px,quantity=abs(w)/px,gross_krw=abs(w),cash_change_krw=-w*np.where(w>0,1.0009002,.9991002))).to_csv(sys.stdout,index=False)
