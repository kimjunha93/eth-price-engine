"""Weekly ALFRED vintage research archive. No production integration.
Graph CSV is an undocumented public interface; strict header validation.
Sunday US-date snapshots become eligible Tuesday 00 UTC, conservatively.
"""
import csv, datetime as dt, gzip, io, json, math, pathlib, time, urllib.parse, urllib.request, urllib.error
from calendar import monthrange

SERIES=("DFF","CPIAUCSL","WALCL","DGS10","UNRATE")
START=dt.date(2018,1,7)
END=dt.date(2026,11,22)
ROOT=pathlib.Path("eth_data/v6_macro_raw")
def get(url):
    for attempt in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"ETH-research/6"}),timeout=40) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code not in (429,500,502,503,504) or attempt==2: raise
            time.sleep(3*2**attempt)
        except (urllib.error.URLError,TimeoutError):
            if attempt==2: raise
            time.sleep(3*2**attempt)
def month_ago(d,n):
    i=d.year*12+d.month-1-n
    y,m=divmod(i,12)
    return dt.date(y,m+1,min(d.day,monthrange(y,m+1)[1]))
def derive(series,obs):
    d=max(obs);v=obs[d]
    if series=="CPIAUCSL":
        prev=obs[month_ago(d,12)]
        return 100*(v/prev-1)
    if series=="UNRATE": return v-obs[month_ago(d,3)]
    if series=="WALCL": return 100*math.log(v/obs[d-dt.timedelta(days=28)])
    return v
def main():
    ROOT.mkdir(parents=True,exist_ok=True)
    dates=[START+dt.timedelta(days=i) for i in range(0,(END-START).days+1,7)]
    report={"status":"research_only","availability_rule":"Sunday US-date vintage eligible Tuesday 00 UTC; exact release time not inferred","start":str(START),"end":str(END),"expected_per_series":len(dates),"series":{}}
    for series in SERIES:
        rows=[];errors=[]
        for i in range(0,len(dates),12):
            chunk=dates[i:i+12]
            try:
                params=urllib.parse.urlencode({"id":",".join([series]*len(chunk)),"vintage_date":",".join(map(str,chunk)),"cosd":str(chunk[0]-dt.timedelta(days=400)),"coed":str(chunk[-1])})
                raw=get("https://alfred.stlouisfed.org/graph/alfredgraph.csv?"+params)
                with gzip.open(ROOT/(series+"_"+str(chunk[0])+".csv.gz"),"wb") as f:f.write(raw)
                reader=list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
                expected=[series+"_"+d.strftime("%Y%m%d") for d in chunk]
                if not reader or reader[0][0] not in ("observation_date","DATE") or reader[0][1:]!=expected: raise ValueError("header_mismatch")
                for j,vintage in enumerate(chunk,1):
                    try:
                        obs={}
                        for r in reader[1:]:
                            if len(r)!=len(expected)+1: raise ValueError("row_width")
                            d=dt.date.fromisoformat(r[0])
                            if r[j] in ("","."): continue
                            val=float(r[j])
                            if not math.isfinite(val) or d>vintage or d in obs: raise ValueError("invalid_observation")
                            obs[d]=val
                        latest=max(obs)
                        max_age=62 if series in ("CPIAUCSL","UNRATE") else 21
                        if (vintage-latest).days>max_age: raise ValueError("stale_observation")
                        val=derive(series,obs)
                        if not math.isfinite(val): raise ValueError("invalid_feature")
                        rows.append({"vintage":str(vintage),"available_at":str(vintage+dt.timedelta(days=2))+"T00:00:00Z","latest_observation":str(latest),"value":val})
                    except Exception as e:errors.append({"vintage":str(vintage),"error":str(e)[:100]})
            except Exception as e:errors.append({"batch_start":str(chunk[0]),"batch_n":len(chunk),"error":str(e)[:100]})
            time.sleep(1.5)
        out=pathlib.Path("eth_data/v6_macro_"+series+".csv")
        with out.open("w",newline="") as f:
            w=csv.DictWriter(f,fieldnames=["vintage","available_at","latest_observation","value"]);w.writeheader();w.writerows(rows)
        report["series"][series]={"valid":len(rows),"missing":len(dates)-len(rows),"errors":errors,"first":rows[0]["vintage"] if rows else None,"last":rows[-1]["vintage"] if rows else None}
        pathlib.Path("eth_data/v6_macro_report.json").write_text(json.dumps(report,indent=2)+"\n")
        print(series,len(rows),len(dates),flush=True)
    report["completed_at"]=dt.datetime.now(dt.timezone.utc).isoformat()
    pathlib.Path("eth_data/v6_macro_report.json").write_text(json.dumps(report,indent=2)+"\n")
    if any(x["missing"] for x in report["series"].values()):raise SystemExit(1)
if __name__=="__main__":main()
