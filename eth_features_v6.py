"""Point-in-time feature alignment. No forecasting or production integration."""
from datetime import datetime, timedelta
from math import isfinite

def timestamp(value):
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if t.tzinfo is None or t.utcoffset() is None:
        raise ValueError("Timezone required")
    return t

def align(origins, records, max_age_hours):
    """Records: feature, event_at, available_at, value.
    available_at must be independently documented, not inferred from event_at.
    Return complete feature rows only, plus rejected origins.
    """
    grouped = {k: [] for k in max_age_hours}
    for r in records:
        name = r["feature"]
        if name not in grouped:
            continue
        event = timestamp(r["event_at"])
        available = timestamp(r["available_at"])
        value = float(r["value"])
        if available < event or not isfinite(value):
            raise ValueError("Invalid feature record")
        grouped[name].append((event, available, value))
    for name, rows in grouped.items():
        keys = [(e,a) for e,a,v in rows]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate feature vintage: " + name)
    accepted, rejected = [], []
    for origin in origins:
        t = timestamp(origin)
        row, missing = {"origin": origin}, []
        for name, rows in grouped.items():
            eligible = [r for r in rows if r[1] <= t and r[0] <= t
                        and t-r[0] <= timedelta(hours=max_age_hours[name])]
            if not eligible:
                missing.append(name)
                continue
            event, available, value = max(eligible, key=lambda r:(r[0],r[1]))
            row[name] = value
        if missing:
            rejected.append({"origin":origin,"missing":missing})
        else:
            accepted.append(row)
    return accepted, rejected
