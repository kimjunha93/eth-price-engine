from pathlib import Path
exec(Path('acquire.py').read_text().split('with ThreadPoolExecutor')[0])
sources={k:'https://bitcoin-data.com/api/v1/'+k for k in ['btc-dominance','global-m2','m2-global','open-interest']}
sources.update({k:f'https://fred.stlouisfed.org/data/{k}.txt' for k in ['WALCL','M2SL']})
sources['m2world']='https://api.worldbank.org/v2/country/WLD/indicator/FM.LBL.BMNY.CN?format=json'
sources['dom']='https://api.coinpaprika.com/v1/global'
sources['usM2']='https://www.alphavantage.co/query?function=MONEY_SUPPLY&interval=monthly&apikey=demo'
sources['fund_archive']='https://data.binance.vision/data/futures/um/daily/metrics/BTCUSDT/BTCUSDT-metrics-2024-10-01.zip'
with ThreadPoolExecutor(5) as t:(p/'extra.json').write_text(json.dumps(dict(zip(sources,t.map(fetch,sources))),indent=2))
