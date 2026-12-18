"""Python 3.10+, public Bithumb KRW, no keys, no orders.
python top10_bithumb.py [--end 2026-12-17] [--offline path/to/repo]
Outputs contain historical observations, not investment recommendations.
"""
import csv,datetime as dt,json,math,sys,time,statistics as stats,urllib.request,urllib.parse,argparse
from pathlib import Path
KST=dt.timezone(dt.timedelta(hours=9))
DAY=dt.timedelta(days=1)
COINS='BTC ETH XRP SOL DOGE ADA AVAX LINK TRX BCH'.split()
def fetch(symbol,end):
    by_day={}
    cursor=end+DAY
    for _ in range(35):
        url='https://api.bithumb.com/v1/candles/days?'+urllib.parse.urlencode(dict(market='KRW-'+symbol,count=200,to=cursor.isoformat()+'T00:00:00'))
        for retry in range(4):
            try:
                time.sleep(.19)
                with urllib.request.urlopen(url,timeout=12) as r:
                    page=json.load(r)
                if not isinstance(page,list):raise ValueError(str(page)[:120])
                break
            except Exception:
                if retry==3:raise
                time.sleep(2**retry)
        if not page:break
        if len(page)<200 and by_day and min(by_day)<=dt.date(2021,1,1):break
        dates=[]
        for item in page:
            if item['market']!='KRW-'+symbol:raise ValueError('market')
            stamp=dt.datetime.fromisoformat(item['candle_date_time_kst'])
            d=stamp.date()
            dates.append(d)
            if d>end or d<dt.date(2021,1,1):continue
            if stamp.time()!=dt.time():raise ValueError('not midnight '+str(stamp))
            row=tuple(float(item[k]) for k in ('opening_price','high_price','low_price','trade_price','candle_acc_trade_volume'))
            if d in by_day and by_day[d]!=row:raise ValueError('duplicate conflict')
            by_day[d]=row
        if min(dates)<=dt.date(2021,1,1) or len(page)<200:break
        if min(dates)>=cursor:raise ValueError('pagination')
        cursor=min(dates)
    return by_day
def offline(root,s,end):
    out={}
    with open(Path(root)/(s.lower()+'_data')/f'Bithumb_{s}KRW_1d.csv') as fp:
        for row in list(csv.reader(fp))[1:]:
            stamp=dt.datetime.fromisoformat(row[0]).astimezone(KST)
            if dt.date(2021,1,1)<=stamp.date()<=end and stamp.hour==0:
                out[stamp.date()]=tuple(map(float,row[1:6]))
    return out
def calc(s,data,end):
    days=sorted(data)
    if len(days)<60 or days[-1]!=end:raise ValueError('missing latest or short history')
    if (days[-1]-days[0]).days+1!=len(days):raise ValueError('missing days')
    c=[];vol=[];signal=[];ag=al=0
    for i,d in enumerate(days):
        o,h,l,p,v=data[d]
        if not (0<l<=min(o,p)<=max(o,p)<=h and all(math.isfinite(x) and x>0 for x in data[d])):raise ValueError('OHLCV '+str(d))
        if i:
            a=p-c[-1]
            if i<=14:ag+=max(a,0)/14;al+=max(-a,0)/14
            else:ag=(13*ag+max(a,0))/14;al=(13*al+max(-a,0))/14
        c.append(p)
        r=100*ag/(ag+al) if ag+al else 50
        m=sum(c[-20:])/20
        ratio=v/stats.mean(vol[-20:]) if i>=20 else None
        vol.append(v)
        signal.append((i>=19 and p>m and r>50,ratio))
    latest=dict(symbol=s,first=str(days[0]),bars=len(days),asof=str(end),close=p,volume=v,sma20=m,rsi=r,ratio=ratio,long=signal[-1][0])
    results=[];trades=[]
    for rule in ('base','fresh','wait'):
        cash=peak=1;draw=qty=0;count=0
        start=max(dt.date(2022,1,1),days[0]+21*DAY)
        for i,d in enumerate(days):
            if d<start:continue
            state,x=signal[i-1]
            o,h,l,p,v=data[d]
            if qty and not state:
                cash=qty*o*.9995*.9996
                trades.append([s,rule,days[j-1],days[j],d,signal[j-1][1],100*(cash/base-1)])
                qty=0;count+=1
            elif not qty and state and (rule=='base' or (x>=1.2 and (rule=='wait' or not signal[i-2][0]))):
                base=cash;j=i;qty=cash*.9996/(o*1.0005);cash=0
            equity=cash+qty*p*(.9995*.9996 if d==end else 1)
            peak=max(peak,equity);draw=max(draw,1-equity/peak)
        results.append([s,rule,str(start),count,round(100*(equity**(365.25/((end-start).days+1))-1),4),round(100*draw,4)])
    return latest,results,trades
def save(path,cols,rows):
    with path.open('w',newline='') as fp:
        w=csv.writer(fp);w.writerow(cols.split());w.writerows(rows)
def main():
    parser=argparse.ArgumentParser()
    yesterday=dt.datetime.now(KST).date()-DAY
    parser.add_argument('--end',type=dt.date.fromisoformat,default=yesterday)
    parser.add_argument('--offline')
    args=parser.parse_args()
    if not dt.date(2022,1,1)<=args.end<=yesterday:parser.error('closed dates only')
    dest=Path(('offline-' if args.offline else 'bithumb-')+str(args.end)+'-'+str(time.time_ns()))
    dest.mkdir()
    errors={};latest=[];summary=[];trades=[]
    for s in (COINS[:2] if args.offline else COINS):
        try:
            data=offline(args.offline,s,args.end) if args.offline else fetch(s,args.end)
            save(dest/(s+'.csv'),'day open high low close volume',[(k,*data[k]) for k in sorted(data)])
            if data:
                z=sorted(data)
                gaps=[b for a,b in zip(z,z[1:]) if b-a!=DAY]
                if gaps:
                    print('GAP, continuous suffix only',s,len(gaps),str(gaps[-1]))
                    data={k:v for k,v in data.items() if k>=gaps[-1]}
                print('LATEST',s,max(data),data[max(data)])
            last,a,b=calc(s,data,args.end)
            for high in (True,False):
                vals=[z[-1] for z in b if z[1]=='base' and (z[-2]>=1.2)==high]
                if vals:print('VOLUME',s,high,len(vals),sum(x>0 for x in vals),stats.mean(vals))
            latest.append(last);summary.extend(a);trades.extend(b)
            print('SNAPSHOT',json.dumps(last),flush=True)
            print('PERFORMANCE',json.dumps(a),flush=True)
        except Exception as exc:
            errors[s]=str(exc);print('FAILED',s,str(exc),flush=True)
    save(dest/'results.csv','coin rule start closed CAGR MDD',summary)
    save(dest/'trades.csv','coin rule signal entry exit volume_ratio net_pct',trades)
    groups={}
    for high in (False,True):
        vals=[z[-1] for z in trades if z[1]=='base' and (z[-2]>=1.2)==high]
        if vals:groups[str(high)]=dict(n=len(vals),win=100*sum(v>0 for v in vals)/len(vals),mean=stats.mean(vals),median=stats.median(vals))
    report=dict(complete=len(latest)==10,errors=errors,latest=latest,groups=groups)
    (dest/'report.json').write_text(json.dumps(report,indent=2))
    print('COMPLETE',report['complete'],'GROUPS',json.dumps(groups))
    if errors:sys.exit(1)
if __name__=='__main__':main()
