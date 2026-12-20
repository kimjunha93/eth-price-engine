from pathlib import Path
exec((Path(__file__).parent/'acquire.py').read_text().split('with ThreadPoolExecutor')[0])
sources={f'fund{i}':f'https://fapi.binance.com/fapi/v1/fundingRate?symbol=BTCUSDT&startTime={1640995200000+i*270*86400000}&limit=1000' for i in range(7)}
sources.update({k:'https://fred.stlouisfed.org/graph/fredgraph.csv?id='+k+'&cosd=2021-01-01&coed=2026-12-18' for k in ['WALCL','M2SL']})
sources.update(dominance='https://api.coingecko.com/api/v3/global/market_cap_chart?days=max',sopr2='https://bitcoin-data.com/api/v1/sopr',sopr3='https://api.blockchain.com/charts/sopr?timespan=5years&format=json',delist2='https://api.bithumb.com/v1/candles/days?market=KRW-OMG&count=200',world='https://query1.finance.yahoo.com/v8/finance/chart/ACWI?interval=1d&range=5y',liq='https://api.stlouisfed.org/fred/series/observations?series_id=WALCL&file_type=json',oi2='https://community-api.coinmetrics.io/v4/timeseries/asset-metrics?assets=btc&metrics=OpenInterestFutUSD&start_time=2022-01-01&page_size=10000')
with ThreadPoolExecutor(6) as t:(p/'more.json').write_text(json.dumps(dict(zip(sources,t.map(fetch,sources))),indent=2))
