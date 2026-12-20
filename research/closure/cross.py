"""Optional. Place the pinned pickle audit folder next to closure/ before running."""
from pathlib import Path
import sys,numpy as np,pandas as pd
p=Path(__file__).parent
audit=p.parent/'v10-audit-pickle'
sys.path.insert(0,str(audit))
import audit_engine as pk
from sim import make,sim
d=pk.load_data(p.parent.parent)
f=pk.build_features(d)
a=make(basic=True)
v=sim(a,old=True)
for j,k in enumerate(list(a[1])[:8]):
 t=pk.simulate(d,f,k,start_i=d['start_i'])
 err=abs(pk.daily_returns(t)-v['r'][:,j]).max()
 print(k,err);assert err<1e-8
z=pk.simulate(d,f,'FZ')
x=pd.read_csv(audit/'out/ledgers/equity_FZ.csv')
u=pd.read_csv(audit/'out/ledgers/orders_FZ.csv')
print('FZ carry equity and orders',len(x),len(u))
assert np.allclose(z.equity,x.equity,rtol=1e-9)
pd.testing.assert_frame_equal(z.orders.loc[z.orders.date>='2022-10-01'].reset_index(drop=True),u,rtol=1e-8,atol=1e-9)
print('PASS')
