"""Render recorded price hypotheses, never generate forecasts. Pillow only."""
import argparse, csv, json, math, unittest
from datetime import datetime
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

W,H=1080,1350
L,R,T,B=48,880,245,1150
BG='#14161c'; GRID='#30343d'; TEXT='#f2f3f6'; MUTED='#9ca4b3'
UP='#f15b60'; DOWN='#418ce5'; GREEN='#59d990'; AMBER='#f3c56a'

def load_bars(path):
    with open(path,encoding='utf-8-sig') as f:
        rows=list(csv.DictReader(f))
    bars=[]
    for r in rows:
        dt=datetime.fromisoformat(r['date'].replace('Z','+00:00'))
        if dt.tzinfo is None: raise ValueError('timezone required')
        o,h,l,c=(float(r[k]) for k in ('open','high','low','close'))
        if not all(math.isfinite(v) and v>0 for v in (o,h,l,c)) or not l<=min(o,c)<=max(o,c)<=h: raise ValueError('bad OHLC')
        if bars and dt<=bars[-1][0]: raise ValueError('unordered or duplicate candles')
        bars.append((dt,o,h,l,c))
    if len(bars)<10: raise ValueError('need 10 candles')
    return bars

def geometry(values):
    lo,hi=min(values),max(values)
    step=10**math.floor(math.log10((hi-lo or hi*.1)/6))
    step=next(v*step for v in (1,2,2.5,5,10) if v*step>=(hi-lo or hi*.1)/6)
    low=math.floor((lo-step*.4)/step)*step; high=math.ceil((hi+step*.4)/step)*step
    low=max(0,low)
    return low,high,step

def pixel(price,low,high): return B-(price-low)*(B-T)/(high-low)

def validate(record,bars):
    if record['market'] not in ('Bithumb_ETHKRW','Upbit_ETHKRW'): raise ValueError('market')
    if not record['quote_source'] or not record['fx_source']: raise ValueError('sources required')
    anchor=datetime.fromisoformat(record['as_of'].replace('Z','+00:00'))
    if anchor.tzinfo is None or anchor<bars[-1][0] or (anchor-bars[-1][0]).total_seconds()>72*3600: raise ValueError('incompatible anchor or stale data')
    quote=float(record['quote']); fx=float(record['krw_per_usd']); targets=record['targets']
    if not 1<=len(targets)<=2: raise ValueError('one or two documented targets only')
    vals=[quote,fx]+[float(t['price']) for t in targets]
    if not all(math.isfinite(v) and v>0 for v in vals): raise ValueError('invalid price')
    if any(not t.get('label') or not t.get('basis') for t in targets): raise ValueError('documented targets required')
    if any(a==b for a,b in zip([quote]+vals[2:],vals[2:])): raise ValueError('duplicate consecutive target')
    return quote,fx,targets

def render(csv_path,record,output,font_path):
    if Path(csv_path).stem!=record['market']+'_1d': raise ValueError('CSV market mismatch')
    bars=load_bars(csv_path); quote,fx,targets=validate(record,bars); bars=bars[-36:]
    prices=[p for _,o,h,l,c in bars for p in (h,l)]+[quote]+[float(t['price']) for t in targets]
    low,high,step=geometry(prices); y=lambda p: round(pixel(p,low,high))
    im=Image.new('RGB',(W,H),BG); d=ImageDraw.Draw(im)
    def text(x,yv,s,size=28,color=TEXT,anchor='la'):
        d.text((x,yv),s,font=ImageFont.truetype(font_path,size),fill=color,anchor=anchor)
    def line(x1,x2,yv,color):
        for x in range(int(x1),int(x2),13): d.line((x,yv,min(x+6,x2),yv),fill=color,width=2)
    def arrow(a,b,color):
        d.line((a,b),fill=color,width=5); ang=math.atan2(b[1]-a[1],b[0]-a[0]); n=18
        d.polygon([b,(b[0]-n*math.cos(ang-.5),b[1]-n*math.sin(ang-.5)),(b[0]-n*math.cos(ang+.5),b[1]-n*math.sin(ang+.5))],fill=color)
    def node(x,yv,color): d.ellipse((x-7,yv-7,x+7,yv+7),fill=TEXT,outline=color,width=4)
    text(L,56,'이더리움  ETH',52); text(L,128,f'{record["market"].split("_")[0]}  /  일봉 · KRW',26,MUTED)
    text(L,178,f'{quote:,.0f}원',38,UP); text(R,182,'조건부 가격 경로',25,MUTED,'ra')
    v=low
    while v<=high+step*.01:
        yy=y(v); line(L,R,yy,GRID); text(R+16,yy,f'{v/10000:g}만',23,MUTED,'lm'); v+=step
    d.line((L,T,L,B,R,B),fill=GRID,width=2); d.line((R,T,R,B),fill=GRID,width=2)
    end=445; dx=(end-L)/(len(bars)-1)
    for i,(_,o,h,l,c) in enumerate(bars):
        x=round(L+i*dx); color=UP if c>=o else DOWN
        d.line((x,y(h),x,y(l)),fill=color,width=2)
        d.rectangle((x-4,min(y(o),y(c)),x+4,max(min(y(o),y(c))+1,max(y(o),y(c)))),fill=color)
    i=min(range(len(bars)),key=lambda i:bars[i][3]); lp=bars[i][3]; lx=round(L+i*dx); ly=y(lp)
    node(lx,ly,DOWN)
    text(max(L+5,lx-14) if lx>L+200 else lx+14,min(B-24,ly+12),f'저점 {lp/10000:,.1f}만원',23,DOWN,'ra' if lx>L+200 else 'la')
    anchor=(485,y(quote)); line(end,R,anchor[1],MUTED); node(*anchor,MUTED)
    # The quote is a separate observed point, not an invented daily candle.
    p0=anchor; meta={'quote':{'price':quote,'y':anchor[1]},'targets':[],'axis':{'low':low,'high':high,'top':T,'bottom':B}}
    xs=[650,830] if len(targets)==2 else [745]
    for i,(x,t) in enumerate(zip(xs,targets)):
        p=float(t['price']); yy=y(p); color=UP if p> (quote if i==0 else float(targets[i-1]['price'])) else DOWN
        line(x,R,yy,color); arrow(p0,(x,yy),GREEN if p> (quote if i==0 else float(targets[i-1]['price'])) else AMBER); node(x,yy,color)
        cx=min(R-100,max(L+100,x)); top=max(T+8,yy-112) if i==0 else min(B-108,yy+16)
        if top<=yy<=top+100: top=max(T+8,yy-112)
        d.rounded_rectangle((cx-103,top,cx+103,top+98),radius=13,fill=BG,outline=color,width=2)
        text(cx,top+19,t['label'],21,MUTED,'mm'); text(cx,top+49,f'{p/10000:,.1f}만원',30,TEXT,'mm'); text(cx,top+79,'$'+f'{p/fx:,.0f}',26,TEXT,'mm')
        meta['targets'].append({'price':p,'y':yy,'x':x}); p0=(x,yy)
    text(L,B+28,'실제 일봉',24,MUTED); text(R,B+28,'예상 경로 · 기간 미정',24,MUTED,'ra')
    text(L,1230,f'달러 환산 가정: 1달러 = {fx:,.0f}원',23,MUTED)
    text(L,1264,'거래소 가격 차이 미반영 · 미검증 가설',23,MUTED)
    for item in [meta['quote']]+meta['targets']:
        if abs(item['y']-pixel(item['price'],low,high))>.50001: raise RuntimeError('pixel mismatch')
    Path(output).parent.mkdir(parents=True,exist_ok=True); im.save(output)
    Path(output).with_suffix('.json').write_text(json.dumps({'record':record,'geometry':meta,'last_bar':bars[-1][0].isoformat(),'observed_low':lp},ensure_ascii=False,indent=2),encoding='utf-8')
    return meta

class Tests(unittest.TestCase):
    def test_scale(self):
        a,b=geometry([1744000,1806000,1953000,2074000])[:2]
        q,t,r,l=[pixel(p,a,b) for p in (1953000,2074000,1806000,1744000)]
        self.assertLess(t,q); self.assertLess(q,r); self.assertLess(r,l)
        self.assertAlmostEqual((q-t)/(l-r),121000/62000)
    def test_bounds(self):
        a,b,_=geometry([10,100]); self.assertEqual(pixel(a,a,b),B); self.assertEqual(pixel(b,a,b),T)

if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--self-test',action='store_true'); p.add_argument('--csv'); p.add_argument('--record'); p.add_argument('--output',default='threads.png'); p.add_argument('--font',default='/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf'); args=p.parse_args()
    if args.self_test: unittest.main(argv=['render'],exit=True)
    else: render(args.csv,json.loads(Path(args.record).read_text(encoding='utf-8')),args.output,args.font)
