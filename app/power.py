"""Stromverbrauch live aus Home Assistant (nur lesen) und Schätzung der nächsten CKW-Rechnung."""
import json
import os
import time
from calendar import monthrange
from datetime import datetime, timedelta

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from .budget import add_months

URL, TOKEN = os.environ.get("HA_URL", "").rstrip("/"), os.environ.get("HA_TOKEN", "")
SENSOR = os.environ.get("HA_POWER_SENSOR", "sensor.stromzahler_bezug")
# Alles inkl. MWST von der eigenen Rechnung, ändert jeweils per 1. Januar. BASE_RP = Grund-, Leistungs- und Messtarif pro Monat.
TARIFF_YEAR, RP_PER_KWH = int(os.environ.get("POWER_YEAR") or 2026), float(os.environ.get("POWER_RP_PER_KWH") or 24)
BASE_RP = int(os.environ.get("POWER_BASE_RP") or 2000)
_cache: dict = {}


class PowerError(RuntimeError):
    pass


def daily() -> list[tuple[datetime, float]]:
    """Verbrauch in kWh pro Tag."""
    if _cache and time.monotonic() - _cache["at"] < 600:
        return _cache["rows"]
    try:
        with connect(URL.replace("http", "ws", 1) + "/api/websocket", open_timeout=5, max_size=2 ** 24) as ws:
            def get():
                return json.loads(ws.recv(timeout=15))
            get()
            ws.send(json.dumps({"type": "auth", "access_token": TOKEN}))
            if get().get("type") != "auth_ok":
                raise PowerError("Home Assistant lehnt den Zugang ab")
            since = (datetime.now().astimezone() - timedelta(days=400)).isoformat()
            ws.send(json.dumps({"id": 1, "type": "recorder/statistics_during_period", "start_time": since,
                                "statistic_ids": [SENSOR], "period": "day", "types": ["change"]}))
            res = get()
        if not res.get("success"):
            raise PowerError("Home Assistant liefert keine Verbrauchsdaten")
        rows = [(datetime.fromtimestamp(r["start"] / 1000), r.get("change") or 0) for r in res["result"].get(SENSOR, [])]
    except (OSError, ValueError, WebSocketException) as e:
        raise PowerError("Home Assistant ist nicht erreichbar") from e
    _cache.update(at=time.monotonic(), rows=rows)
    return rows


def period(month: str) -> tuple[str, str]:
    """CKW rechnet Feb-Mai, Juni-Sept und Okt-Jan ab."""
    start = add_months(month, -((int(month[5:]) - 2) % 4))
    return start, add_months(start, 3)


def overview(rows, now: datetime) -> dict | None:
    if not rows:
        return None
    month = now.strftime("%Y-%m")
    start, end = period(month)
    months: dict[str, float] = {}
    for day, kwh in rows:
        key = day.strftime("%Y-%m")
        months[key] = months.get(key, 0) + kwh
    used = sum(v for k, v in months.items() if start <= k <= end)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    recent = [k for d, k in rows if today - timedelta(days=60) <= d < today]
    per_day = sum(recent) / len(recent) if recent else 0
    y, m = map(int, end.split("-"))
    stop = datetime(y, m, monthrange(y, m)[1]) + timedelta(days=1)
    total = used + per_day * (stop - now).total_seconds() / 86400
    return {"start": start, "end": end, "used_kwh": round(used), "per_day_kwh": round(per_day, 1), "total_kwh": round(total),
            # Fehlt der Anfang der Periode in den Daten, wäre die Summe zu tief.
            "complete": rows[0][0].strftime("%Y-%m-%d") <= f"{start}-01",
            "estimate_rp": round(total * RP_PER_KWH + 4 * BASE_RP), "paid_month": add_months(end, 2),
            "new_tariff": end[:4] > str(TARIFF_YEAR),
            # Der erste Monat der Messung ist meist angebrochen und würde täuschen.
            "months": [{"month": k, "kwh": round(v)} for k, v in sorted(months.items())
                       if k > rows[0][0].strftime("%Y-%m") or rows[0][0].day == 1][-12:]}
