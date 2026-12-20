from pathlib import Path
exec(Path('acquire.py').read_text().split('with ThreadPoolExecutor')[0])
sources={k:'https://min-api.cryptocompare.com/data/v2/histoday?fsym='+k+'&tsym=KRW&e=Bithumb&limit=2000&toTs=1735689600' for k in ['OMG','LTC','XEM','XMR','REP','DASH','BTC']}
sources.update({k+'B':'https://api.bithumb.com/public/candlestick/'+k+'_KRW/24h' for k in ['XEM','XMR','REP','DASH','BTC']})
sources['notice']='https://feed.bithumb.com/notice'
with ThreadPoolExecutor(4) as t:(p/'delisted.json').write_text(json.dumps(dict(zip(sources,t.map(fetch,sources))),indent=2))
