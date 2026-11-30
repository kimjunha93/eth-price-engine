"""Probe historical Kraken futures analytics coverage, without claiming point-in-time availability."""
import datetime as dt
import json, pathlib, urllib.parse, urllib.error
from eth_alternative_v6 import fetch, now

def probe():
    out={"version":"v6-history-probe-1","sources":{},"started_at":now().isoformat()}
    for year in (2022,2023,2024,2025,2026):
        start=int(dt.datetime(year,10,1,tzinfo=dt.timezone.utc).timestamp())
        stop=start+7*86400
        for metric in ("open-interest","cvd","funding","liquidation-volume"):
            name=f"{year}_{metric}"
            url="https://futures.kraken.com/api/charts/v1/analytics/PF_ETHUSD/"+metric+"?"+urllib.parse.urlencode({"since":start,"to":stop-1,"interval":3600})
            item={"requested_at":now().isoformat(),"coverage":"retrospective_not_verified_pit"}
            try:
                raw=json.loads(fetch(url))
                result=raw["result"]
                ts=[int(t)//1000 if int(t)>10**12 else int(t) for t in result["timestamp"]]
                if not ts or not result.get("data"):
                    raise ValueError("empty response")
                if len(set(ts))!=len(ts) or any(t<start or t>=stop or t%3600 for t in ts):
                    raise ValueError("invalid time range")
                item.update(status="ok",row_count=len(ts),first_epoch=min(ts),last_epoch=max(ts),missing_hours=168-len(ts),more=result.get("more"),raw=raw)
            except urllib.error.HTTPError as e:
                item.update(status="error",error="HTTP Error "+str(e.code))
            except Exception as e:
                item.update(status="error",error=type(e).__name__)
            item["received_at"]=now().isoformat()
            out["sources"][name]=item
    out["completed_at"]=now().isoformat()
    return out
if __name__=="__main__":
    p=pathlib.Path("eth_data/v6_history_probe_raw")/(now().strftime("%Y%m%dT%H%M%S%fZ")+".json")
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("x") as f: json.dump(probe(),f)
    print(p)
