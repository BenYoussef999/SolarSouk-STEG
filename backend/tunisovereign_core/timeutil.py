"""Time helpers. Tunisia is UTC+1 all year (no DST). The solar rules (evening 17:00-22:00, pump
window 10:00-15:00) are defined in LOCAL time, while Django stores UTC."""
import pandas as pd

LOCAL_TZ = "Africa/Tunis"


def to_local_naive(values):
    """tz-aware timestamps -> naive Tunis local time. Naive input is assumed to be local already."""
    ts = pd.to_datetime(values)
    if isinstance(ts, pd.Series):
        if ts.dt.tz is not None:
            ts = ts.dt.tz_convert(LOCAL_TZ).dt.tz_localize(None)
    elif getattr(ts, "tz", None) is not None:  # DatetimeIndex / Timestamp
        ts = ts.tz_convert(LOCAL_TZ).tz_localize(None)
    return ts
