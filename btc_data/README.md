# BTC data archive
Independent of ETH. Public API only, no trading or credentials.
Five CSVs: Upbit and Bithumb BTC/KRW daily/hourly, Bitstamp BTC/USD daily.
UTC candle-open timestamps, completed candles only, BTC base volume and optional quote volume.
Initial history reaches the oldest available API record (starting search 2010); do not equate API coverage with exchange inception. Gaps and irregular daily boundaries are recorded, never filled synthetically.
Subsequent runs overlap seven days, validate and deduplicate. Inspect audit.json before research. A failed dataset blocks publication. Workflow runs hourly at UTC minute 35 and on manual dispatch. This is collection infrastructure, not a validated BTC forecasting model.
