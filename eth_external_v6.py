"""Experimental external data collector; not a forecasting model."""
import datetime as dt
import json
import os
import pathlib
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent":"ETH-research/6"}), timeout=30) as r:
        return r.read()

def collect():
    out = {"version":"v6-external-prototype", "started_at":now(), "sources":{}}
    key = os.getenv("FRED_API_KEY")
    for series in ("DFF","CPIAUCSL","WALCL","DGS10","UNRATE"):
        item = {"requested_at":now(), "series":series}
        if not key:
            item.update(status="skipped",error="FRED_API_KEY missing",received_at=now())
            out["sources"][series]=item
            continue
        try:
            # ALFRED vintage dates are day-resolution, not exact release times.
            params = urllib.parse.urlencode({"series_id":series,"api_key":key,"file_type":"json","output_type":2,"vintage_dates":dt.datetime.now(dt.timezone.utc).date().isoformat()})
            data = json.loads(fetch("https://api.stlouisfed.org/fred/series/observations?"+params))
            if not data.get("observations"):
                raise ValueError("No observations")
            item.update(status="ok",raw=data)
        except Exception as exc:
            item.update(status="error",error=type(exc).__name__)
        item["received_at"]=now()
        out["sources"][series]=item
    item={"requested_at":now(),"url":"https://www.federalreserve.gov/feeds/press_all.xml"}
    try:
        raw=fetch(item["url"])
        ET.fromstring(raw)
        item.update(status="ok",raw_xml=raw.decode("utf-8"))
    except Exception as exc:
        item.update(status="error",error=type(exc).__name__)
    item["received_at"]=now()
    out["sources"]["fed_news"]=item
    out["completed_at"]=now()
    return out

if __name__=="__main__":
    data=collect()
    path=pathlib.Path("eth_data/v6_external_raw")/(dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")+".json")
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x",encoding="utf-8") as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
    print(path)
    if any(s["status"]=="error" for s in data["sources"].values()):
        raise SystemExit(1)
