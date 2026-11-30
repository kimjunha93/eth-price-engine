"""Public alternative sources. Snapshot collection only, not historical PIT data."""
import csv
import datetime as dt
import io
import json
import pathlib
import urllib.request
import urllib.error
import urllib.parse

def now():
    return dt.datetime.now(dt.timezone.utc)

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent":"ETH-research/6"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return r.read()

def collect():
    end = int(now().timestamp()) // 3600 * 3600
    params = urllib.parse.urlencode({"since":end-168*3600,"to":end-1,"interval":3600})
    sources = {
        "kraken_spot_recent_trades":("https://api.kraken.com/0/public/Trades?pair=ETHUSD","spot"),
        **{"kraken_futures_"+metric:("https://futures.kraken.com/api/charts/v1/analytics/PF_ETHUSD/"+metric+"?"+params,"analytics")
           for metric in ("open-interest","cvd","funding","liquidation-volume")},
        **{"fred_snapshot_"+series:("https://fred.stlouisfed.org/graph/fredgraph.csv?id="+series,"csv")
           for series in ("DFF","CPIAUCSL","WALCL","DGS10","UNRATE")}
    }
    out={"version":"v6-alternative-prototype","started_at":now().isoformat(),"sources":{}}
    for name,(url,kind) in sources.items():
        item={"url":url,"requested_at":now().isoformat(),"kind":kind}
        try:
            data=fetch(url)
            if kind=="csv":
                rows=list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
                series=name.removeprefix("fred_snapshot_")
                if not rows or series not in rows[0] or not any(r.get(series) not in (None,"",".") for r in rows):
                    raise ValueError("invalid CSV")
                item["coverage"]="current_vintage_only_not_historical_point_in_time"
                item["raw"]=rows
            else:
                raw=json.loads(data)
                if raw.get("error") or not isinstance(raw.get("result"),dict):
                    raise ValueError("unexpected API response")
                result=raw["result"]
                if kind=="spot":
                    rows=[v for k,v in result.items() if k!="last" and isinstance(v,list)]
                    if len(rows)!=1 or not rows[0]:
                        raise ValueError("no trades")
                    item["row_count"]=len(rows[0])
                    item["coverage"]="recent_trade_sample_not_hourly_cvd"
                else:
                    timestamps=result.get("timestamp")
                    if not isinstance(timestamps,list) or not timestamps or not result.get("data"):
                        raise ValueError("empty analytics")
                    item["row_count"]=len(timestamps)
                    item["coverage"]="provider_buckets_unverified_finality"
                    item["more"]=result.get("more")
                item["raw"]=raw
            item["status"]="ok"
        except urllib.error.HTTPError as e:
            item.update(status="error",error="HTTP Error "+str(e.code))
        except Exception as e:
            item.update(status="error",error=type(e).__name__)
        item["received_at"]=now().isoformat()
        out["sources"][name]=item
    out["completed_at"]=now().isoformat()
    return out

if __name__=="__main__":
    data=collect()
    path=pathlib.Path("eth_data/v6_alternative_raw")/(now().strftime("%Y%m%dT%H%M%S%fZ")+".json")
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x",encoding="utf-8") as f:
        json.dump(data,f,ensure_ascii=False)
    print(path)
    if any(s["status"]!="ok" for s in data["sources"].values()):
        raise SystemExit(1)
