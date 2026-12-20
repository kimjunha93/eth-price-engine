from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import urllib.request as u,datetime,hashlib,json
p=Path(__file__).parent/'external';p.mkdir(exist_ok=True)
sources={k:'https://fred.stlouisfed.org/graph/fredgraph.csv?id='+k for k in ['DGS10','SP500','DTWEXBGS','WALCL','M2SL']}
sources.update(stable='https://stablecoins.llama.fi/stablecoincharts/all?stablecoin=1',total='https://stablecoins.llama.fi/stablecoincharts/all',sopr='https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc&metrics=SOPR&start_time=2022-01-01&page_size=10000',cap='https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc,eth&metrics=CapMrktCurUSD&start_time=2022-01-01&page_size=10000',delisted='https://api.bithumb.com/public/candlestick/OMG_KRW/24h',oi='https://fapi.binance.com/futures/data/openInterestHist?symbol=BTCUSDT&period=1d&limit=500',funding='https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&limit=1000')
for k in ['DX-Y.NYB','^GSPC','^TNX']:
 sources[k.replace('^','')]=f'https://query1.finance.yahoo.com/v8/finance/chart/{k}?interval=1d&range=5y'
def fetch(k):
 try:
  b=u.urlopen(u.Request(sources[k],headers={'User-Agent':'Mozilla/5.0'}),timeout=20).read()
  print(k,len(b),b[:55],flush=True);(p/k).write_bytes(b)
  return [sources[k],len(b),hashlib.sha256(b).hexdigest()]
 except Exception as ex:print(k,str(ex),flush=True);return [sources[k],str(ex)]
with ThreadPoolExecutor(8) as t:(p/'sources.json').write_text(json.dumps(dict(zip(sources,t.map(fetch,sources))),indent=2))
