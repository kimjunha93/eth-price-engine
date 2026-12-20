from concurrent.futures import ThreadPoolExecutor
import pandas as pd,zipfile,io,hashlib,urllib.request as u
from pathlib import Path
def get(d):
 url=f'https://data.binance.vision/data/futures/um/daily/metrics/BTCUSDT/BTCUSDT-metrics-{d}.zip'
 try:
  b=u.urlopen(url,timeout=15).read()
  x=pd.read_csv(io.BytesIO(b),compression='zip')
  x=x[x.create_time.str.startswith(d)].sort_values('create_time')
  return d,x.create_time.iloc[-1],float(x.sum_open_interest.iloc[-1]),hashlib.sha256(b).hexdigest()
 except Exception as ex:return d,'',None,str(ex)
with ThreadPoolExecutor(5) as t:
 pd.DataFrame(t.map(get,pd.date_range('2022-06-01','2026-12-18',freq='W-SUN').strftime('%Y-%m-%d')),columns=['date','last','oi','sha256_or_error']).to_csv(Path(__file__).parent/'external/weekly.csv',index=False)
