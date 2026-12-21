"""Abos aus Kartenbuchungen erkennen. Erkanntes wird nie gespeichert, nur die Entscheide der Familie."""
import calendar
from collections import defaultdict
from datetime import date, timedelta
from statistics import median

from .budget import STEP, matching_fixed

# Erlaubter Abstand zwischen zwei Belastungen in Tagen.
GAPS = {"monthly": (26, 35), "quarterly": (85, 97), "semiannual": (175, 191), "yearly": (355, 376)}
PREFIX = {"PAYPAL", "TWINT", "WWW", "FC", "FS", "SUMUP"}


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, min(d.day, calendar.monthrange(y, m + 1)[1]))


def nice_name(key: str) -> str:
    words = list(dict.fromkeys(key.split()))
    return " ".join(words[1:] if len(words) > 1 and words[0] in PREFIX else words).title()


def detect(charges: list[tuple[date, int]]) -> str | None:
    """Rhythmus eines Händlers oder None. Fremdwährungen schwanken, darum zählt vor allem der Abstand."""
    days = sorted({d for d, _ in charges})
    gaps = [(b - a).days for a, b in zip(days, days[1:])]
    if not gaps:
        return None
    mid = median(a for _, a in charges)
    steady = sum(abs(a - mid) <= mid * 0.2 for _, a in charges) / len(charges) >= 0.6
    for interval, (lo, hi) in GAPS.items():
        fits = [lo <= g <= hi for g in gaps]
        share, run, best = sum(fits) / len(fits), 0, 0
        for f in fits:
            run = run + 1 if f else 0
            best = max(best, run)
        if interval == "yearly":
            # Zwei Besuche im Abstand eines Jahres sind noch kein Abo: der Betrag muss praktisch gleich sein.
            ok = share == 1 and all(abs(a - mid) <= mid * 0.05 for _, a in charges)
        else:
            ok = len(fits) >= 2 and ((steady and (share >= 0.75 or best >= 4)) or (share >= 0.9 and len(fits) >= 4))
        if ok:
            return interval
    return None


def overview(con, today: date) -> dict:
    fixed = con.execute("SELECT * FROM recurring WHERE kind='expense'").fetchall()
    charges, label, on_card, covered = defaultdict(list), {}, set(), set()
    newest = None
    for t in con.execute("SELECT t.*, i.source FROM transactions t LEFT JOIN imports i ON i.id=t.import_id "
                         "ORDER BY t.date, t.id"):
        d = date.fromisoformat(t["date"])
        newest = d
        if matching_fixed(t, fixed):
            covered.add(t["merchant_key"])
        elif t["kind"] == "purchase" and t["amount_rp"] > 0:
            charges[t["merchant_key"]].append((d, t["amount_rp"]))
            label[t["merchant_key"]] = t["description"]
            if t["source"] != "bank":
                on_card.add(t["merchant_key"])
    stored = {r["merchant_key"]: dict(r) for r in con.execute("SELECT * FROM subscriptions")}
    items = []
    for key in charges.keys() | stored.keys():
        own, ch = stored.get(key), charges.get(key, [])
        interval = own["interval"] if own else detect(ch) if key in on_card else None  # Hypothek & Co. sind keine Abos
        if not interval or (not ch and key in covered):
            continue
        step = STEP[interval]
        item = {"merchant_key": key, "name": own["name"] if own else nice_name(key), "interval": interval,
                "person": own["person"] if own else "", "is_sub": bool(own["is_sub"]) if own else True, "status": own["status"] if own else "open",
                "ends_on": own["ends_on"] if own else None, "description": label.get(key, ""),
                "count": len(ch), "amount_rp": 0, "monthly_rp": 0, "previous_rp": None, "year_rp": 0,
                "first": None, "last": None, "next_due": None, "lapsed": False, "late_count": 0, "late_rp": 0}
        if ch:
            last, amount = ch[-1]
            due = add_months(last, step)
            # Massgebend ist die jüngste Buchung, nicht heute: sonst «endet» alles, wenn lange nichts importiert wurde.
            item.update(amount_rp=amount, monthly_rp=round(amount / step), first=ch[0][0].isoformat(),
                        last=last.isoformat(), next_due=due.isoformat(),
                        lapsed=newest > due + timedelta(days=10 + 2 * step),
                        year_rp=sum(a for d, a in ch if d > add_months(newest, -12)))
            if len(ch) > 1 and abs(amount - ch[-2][1]) > ch[-2][1] * 0.05:
                item["previous_rp"] = ch[-2][1]
            if item["status"] == "cancelled":
                late = [a for d, a in ch if d.isoformat() >= item["ends_on"]]
                item.update(late_count=len(late), late_rp=sum(late))
        item["running"] = (item["status"] == "active" or (item["status"] == "open" and not item["lapsed"])
                           or (item["status"] == "cancelled" and item["ends_on"] > today.isoformat()))
        items.append(item)
    items.sort(key=lambda i: (-i["monthly_rp"], i["name"]))
    return {"items": items, "monthly_rp": sum(i["monthly_rp"] for i in items if i["running"]),
            "until": newest.isoformat() if newest else None}


def merchants(con) -> list[dict]:
    """Auswahl, um ein nicht erkanntes Abo von Hand aufzunehmen."""
    return [dict(r) for r in con.execute(
        "SELECT merchant_key, COUNT(*) AS count, MAX(date) AS last FROM transactions "
        "WHERE kind='purchase' AND amount_rp>0 GROUP BY merchant_key ORDER BY merchant_key")]
