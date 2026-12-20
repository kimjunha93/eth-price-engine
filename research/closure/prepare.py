from pathlib import Path
import pandas as pd,numpy as np,json,hashlib
p=Path(__file__).parent/'external'
def load(k):return json.loads((p/k).read_bytes())
data={}
for k in ['total','stable']:
 data[k]=pd.Series({pd.Timestamp(int(x['date']),unit='s').normalize():x['totalCirculatingUSD'].get('peggedUSD') for x in load(k)})
for k in ['GSPC','DX-Y.NYB','TNX','world']:
 x=load(k)['chart']['result'][0]
 data[k]=pd.Series(x['indicators']['quote'][0]['close'],pd.to_datetime(x['timestamp'],unit='s').normalize()).groupby(level=0).last()
for k in ['btc','eth']:
 data[k]=pd.Series({pd.Timestamp(x['time'][:10]):float(x['CapMrktCurUSD']) for x in load('cap')['data'] if x['asset']==k})
data['sopr']=pd.Series({pd.Timestamp(x['d']):x['sopr'] for x in load('sopr2')})
rates={pd.Timestamp(x['fundingTime'],unit='ms'):float(x['fundingRate']) for i in range(7) for x in load('fund'+str(i))}
data['fund']=pd.Series(rates).resample('D').sum(min_count=3)
data['oi']=pd.Series({pd.Timestamp(x['timestamp'],unit='ms'):float(x['sumOpenInterest']) for x in load('oi')})
data["dom"]=pd.Series({pd.Timestamp(x["timestamp"][:10]):x["btcDominance"] for x in load("cmc2")["data"]["quotes"]})
bis=pd.read_csv(p/"bis");bis=bis.query("CURR_DENOM=='USD' and BORROWERS_CTY=='3P' and BORROWERS_SECTOR=='N' and LENDERS_SECTOR=='A' and L_POS_TYPE=='I' and L_INSTR=='B' and UNIT_MEASURE=='USD'")
data["bis"]=pd.Series(bis.OBS_VALUE.values,index=pd.PeriodIndex(bis.TIME_PERIOD,freq="Q").to_timestamp(how="end").normalize())
df=pd.DataFrame(data).sort_index().loc['2021-01-01':'2026-12-18']
df.to_csv(p/'panel.csv',index_label='date')
print(df.agg(['count','min','max']).T)
