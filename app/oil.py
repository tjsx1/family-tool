"""Heizöl: Tankstand schätzen, Verbrauch nach Kälte, und bis wann bestellt sein muss.

Am Tank gibt es keinen Sensor. Zwischen den Ablesungen von Hand rechnet ein Modell: Warmwasser pro Tag plus ein Anteil
pro Heizgradtag 20/12 (an Tagen unter 12 Grad zählt der Abstand zu 20 Grad)."""
import json
import os
from datetime import date, timedelta

import httpx

from . import db, household

MOST, RESERVE = 7000, 200      # Liter; Reserve ist angenommen: darunter saugt der Brenner vielleicht Schlamm an
LEAD_DAYS = 14                 # von der Bestellung bis zur Lieferung
WATER = 1.2                    # Liter pro Tag für Warmwasser, angenommen
PER_HDD = 0.46                 # Liter pro Heizgradtag, bis genug Ablesungen da sind
FIRST = "2016-10-01"
AMOUNTS = (1000, 1500, 2000, 3000)


class OilError(RuntimeError):
    pass


def _fetch(today: date) -> dict[str, float]:
    here = household.get()["oil"]   # auf 2 Stellen: die Gemeinde, nicht die Adresse
    place = {"latitude": round(here["latitude"], 2), "longitude": round(here["longitude"], 2), "timezone": "Europe/Zurich", "daily": "temperature_2m_mean"}
    get = lambda url, **p: httpx.get(url, params={**place, **p}, timeout=20).raise_for_status().json()["daily"]
    out: dict[str, float] = {}
    # Das Archiv hinkt einige Tage nach, die Lücke und die nächsten Tage kommen aus der Vorhersage.
    for d in (get("https://api.open-meteo.com/v1/forecast", past_days=14, forecast_days=14),
              get("https://archive-api.open-meteo.com/v1/archive", start_date=FIRST, end_date=(today - timedelta(days=7)).isoformat())):
        out |= {k: v for k, v in zip(d["time"], d["temperature_2m_mean"]) if v is not None}
    return out


def weather(today: date) -> dict[str, float]:
    """Tagesmittel der Aussentemperatur, einmal pro Tag geholt. Ohne Netz gilt der letzte Stand."""
    file = db.DATA / "weather.json"
    try:
        old = json.loads(file.read_text())
    except (OSError, ValueError):
        old = {}
    if old.get("at") == today.isoformat():
        return old["days"]
    try:
        days = _fetch(today)
    except (httpx.HTTPError, KeyError, ValueError) as e:
        if old.get("days"):
            return old["days"]
        raise OilError("Die Aussentemperaturen sind gerade nicht erreichbar") from e
    tmp = file.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps({"at": today.isoformat(), "days": days}))
    tmp.replace(file)
    return days


def hdd(temp: float) -> float:
    return 20 - temp if temp < 12 else 0.0


def normal(days: dict[str, float], today: date) -> dict[str, float]:
    """Übliche Heizgradtage je Kalendertag, gemittelt über die Jahre und 15 Tage, damit kein Einzeltag ausschlägt."""
    sums: dict[str, list[float]] = {}
    for d, t in days.items():
        if d < today.isoformat() and d[5:] != "02-29":
            sums.setdefault(d[5:], []).append(hdd(t))
    keys = [(date(2025, 1, 1) + timedelta(days=i)).isoformat()[5:] for i in range(365)]
    mean = [sum(sums.get(k, [0])) / len(sums.get(k, [0])) for k in keys]
    out = {k: sum(mean[(i + j) % 365] for j in range(-7, 8)) / 15 for i, k in enumerate(keys)}
    return out | {"02-29": out["02-28"]}


def overview(con, today: date, days: dict[str, float] | None = None) -> dict:
    days, own = weather(today) if days is None else days, household.get(con)["oil"]
    entries = [dict(r) for r in con.execute("SELECT * FROM oil ORDER BY date, id")]
    of = lambda kind: [e for e in entries if e["kind"] == kind]
    readings, deliveries, prices = of("reading"), of("delivery"), of("price")
    usual = normal(days, today)
    cold = lambda d: hdd(days[d.isoformat()]) if d.isoformat() in days else usual[d.isoformat()[5:]]
    span = lambda a, b: [a + timedelta(days=i) for i in range((b - a).days)]
    day = lambda e: date.fromisoformat(e["date"])
    added = lambda a, b=None: sum(e["litres"] for e in deliveries if a <= day(e) and (b is None or day(e) < b))

    steps = [{"from": a, "to": b, "used": a["litres"] + added(day(a), day(b)) - b["litres"], "days": (day(b) - day(a)).days,
              "hdd": sum(cold(d) for d in span(day(a), day(b)))} for a, b in zip(readings, readings[1:]) if day(a) < day(b)]
    # Nur Abschnitte seit der letzten Sanierung (since). Die Anzeige am Tank ist ungenau, darum erst ab 20 Tagen und genug Kälte.
    fit = [s for s in steps if s["from"]["date"] >= own["since"]]
    n, h, used = (sum(s[k] for s in fit) for k in ("days", "hdd", "used"))
    measured = n >= 20 and h >= 150 and 0.2 <= (used - WATER * n) / h <= 1
    rate = (used - WATER * n) / h if measured else PER_HDD
    use = lambda d: WATER + rate * cold(d)

    year = round(WATER * 365 + rate * sum(v for k, v in usual.items() if k != "02-29"))
    price = prices[-1] if prices else None
    cost = lambda litres: round(litres * price["amount_rp"] / 100) if price else None
    plan = con.execute("SELECT id, name, amount_rp, start_month AS month FROM recurring WHERE interval='once' AND name LIKE 'Heizöl % Liter' "
                       "AND start_month>=? ORDER BY id DESC LIMIT 1", (today.isoformat()[:7],)).fetchone()
    out = {"tank": own["tank"], "reserve": RESERVE, "lead_days": LEAD_DAYS, "rate": round(rate, 2), "measured": measured, "year": year, "year_before": own["year_before"], "since": own["since"],
           "year_rp": cost(year), "price": price, "entries": entries[::-1], "plan": dict(plan) if plan else None, "today": today.isoformat(), "now": None}
    if not readings:
        return out

    # Tagesstände: zwischen zwei Ablesungen so gestreckt, dass beide stimmen, danach nach Modell.
    level, months = [], {}

    def spend(d, litres, stock):
        m = months.setdefault(d.isoformat()[:7], {"past": 0.0, "coming": 0.0})
        m["past" if d < today else "coming"] += litres
        return stock - litres
    for s in steps:
        stock, total = s["from"]["litres"], sum(use(d) for d in span(day(s["from"]), day(s["to"])))
        for d in span(day(s["from"]), day(s["to"])):
            level.append((d, stock))
            stock = spend(d, use(d) * s["used"] / total, stock) + added(d, d + timedelta(days=1))
    d, stock, now = day(readings[-1]), readings[-1]["litres"], None
    reserve_on = empty_on = None
    last = today + timedelta(days=400)
    while d <= last:
        if d == today:
            now = stock
        if d >= today and stock <= RESERVE and reserve_on is None:
            reserve_on = d
        if stock <= 0:
            empty_on = max(d, today)
            level.append((d, 0))
            break
        level.append((d, stock))
        stock = spend(d, use(d), stock) + added(d, d + timedelta(days=1))
        d += timedelta(days=1)
    now = max(0, now or 0)

    def lasts(litres):
        """Bis wann die Reserve bleibt, wenn diese Menge dazukommt."""
        left, t = now + litres - RESERVE, today
        while left > 0 and (t - today).days < 1500:
            left -= use(t)
            t += timedelta(days=1)
        return t.isoformat()
    show = max(today, min(empty_on or last, today + timedelta(days=150)))
    end = (empty_on.replace(day=1) - timedelta(days=1) if empty_on else last).isoformat()[:7]   # der Monat, in dem er leer wird, wäre halb
    first = readings[0]["date"][:7]
    order_by = max(today, reserve_on - timedelta(days=LEAD_DAYS)) if reserve_on else None
    return out | {
        "now": round(now), "per_day": round(sum(use(today + timedelta(days=i)) for i in range(14)) / 14, 1),
        "reserve_on": reserve_on.isoformat() if reserve_on else None, "empty_on": empty_on.isoformat() if empty_on else None,
        "order_by": order_by.isoformat() if order_by else None, "days_left": (order_by - today).days if order_by else None,
        "level": [[d.isoformat(), round(v)] for d, v in level if d <= show],
        "months": [{"month": m, **{k: round(v) for k, v in x.items()}} for m, x in sorted(months.items()) if first <= m <= max(today.isoformat()[:7], min(end, show.isoformat()[:7]))],
        "steps": [{"from": s["from"]["date"], "to": s["to"]["date"], "used": s["used"], "per_day": round(s["used"] / s["days"], 1)} for s in steps],
        "options": [{"litres": n, "cost_rp": cost(n), "until": lasts(n)} for n in AMOUNTS if now + n <= own["tank"] * .95],
    }


def plan(con, litres: int, month: str) -> None:
    """Trägt den Kauf als einmalige Ausgabe in die Prognose ein. Ein früherer Plan wird ersetzt."""
    price = con.execute("SELECT amount_rp FROM oil WHERE kind='price' ORDER BY date DESC, id DESC LIMIT 1").fetchone()
    if not price:
        raise OilError("Zuerst den Ölpreis eintragen")
    unplan(con, month[:7])
    cat = con.execute("SELECT id FROM categories WHERE name='Energie & Heizung'").fetchone()
    con.execute("INSERT INTO recurring(kind,name,amount_rp,interval,due_month,start_month,category_id,match_text,note) VALUES ('expense',?,?,'once',?,?,?,?,?)",
                (f"Heizöl {litres} Liter", round(litres * price[0] / 100), int(month[5:]), month, cat["id"] if cat else None, household.get(con)["oil"]["supplier"],
                 "Geplant auf der Seite Heizöl. Bei einem anderen Lieferanten den Text auf dem Kontoauszug anpassen"))


def unplan(con, month: str) -> None:
    since = min(month, date.today().isoformat()[:7])
    con.execute("DELETE FROM recurring WHERE interval='once' AND name LIKE 'Heizöl % Liter' AND start_month>=?", (since,))
