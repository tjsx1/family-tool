"""Geldfresser: wohin das Geld auf den Kreditkarten geht, im Schnitt pro Monat und verglichen mit der Zeit davor."""
import re
from datetime import date

from . import budget
from .subs import nice_name

CHAINS = ("COOP", "MIGROS", "ALDI", "LIDL", "VOLG", "DENNER", "SPAR", "JUMBO", "LANDI", "BAUHAUS", "HORNBACH", "OBI", "IKEA", "JYSK",
          "DIGITEC", "SWISSCOM", "SBB", "PARKINGPAY", "AMAVITA", "MANOR", "AGROLA")
PREFIX = re.compile(r"^(TWINT|PAYPAL|SUMUP|WWW|GOOGLE|AMZ) (?=\S)")
SMALL = 2000     # «Kleinvieh» bis 20 Franken
BIG = 30000      # einzelner Kauf ab 300 Franken: eher Ausreisser als Gewohnheit


def shop(key: str) -> str:
    """Filialen und Bezahlwege einer Kette zusammenfassen: COOP LUZERN, TWINT COOP, WWW COOPATHOME → Coop."""
    bare = PREFIX.sub("", key)
    if chain := next((c for c in CHAINS if bare.startswith(c)), None):
        return chain if len(chain) < 4 and chain != "OBI" else chain.title()
    return f"TWINT an {bare.removesuffix(' CHE')}" if key.startswith("TWINT") and "*" in key else nice_name(bare)


def report(con, today: date, months: int, card: str = "") -> dict:
    """months=0: laufender Monat. Sonst die letzten n vollen Monate, verglichen mit den n Monaten davor."""
    now = today.isoformat()[:7]
    first, last = (now, now) if not months else (budget.add_months(now, -months), budget.add_months(now, -1))
    before = budget.add_months(first, -months)
    n = months or 1
    rows = con.execute(
        "SELECT t.*, i.account, c.name AS cat FROM transactions t JOIN imports i ON i.id=t.import_id LEFT JOIN categories c ON c.id=t.category_id "
        "WHERE i.source='card' AND i.status='done' AND t.kind IN ('purchase','credit','fee') AND substr(t.date,1,7) BETWEEN ? AND ? "
        "ORDER BY t.date DESC, t.id", (before, last)).fetchall()
    accounts = sorted({r["account"] for r in con.execute("SELECT account FROM imports WHERE source='card' AND status='done'")})
    start = con.execute("SELECT MIN(t.date) FROM transactions t JOIN imports i ON i.id=t.import_id WHERE i.source='card'").fetchone()[0]
    rows = [r for r in rows if not card or r["account"] == card]
    cur = [r for r in rows if r["date"][:7] >= first]
    old = [r for r in rows if r["date"][:7] < first]
    compare = bool(months and old and start and start[:7] <= before)

    def groups(key):
        out: dict = {}
        for r in cur:
            g = out.setdefault(key(r), {"name": key(r), "cat": r["cat"], "sum_rp": 0, "count": 0, "before_rp": 0, "items": []})
            g["sum_rp"] += r["amount_rp"]
            g["count"] += r["kind"] == "purchase"
            g["items"].append({"date": r["date"], "text": r["description"], "account": r["account"], "amount_rp": r["amount_rp"]})
        for r in old:
            if key(r) in out:
                out[key(r)]["before_rp"] += r["amount_rp"]
        for g in out.values():
            g["avg_rp"] = round(g["sum_rp"] / n)
            g["big_rp"] = sum(i["amount_rp"] for i in g["items"] if i["amount_rp"] >= BIG)
            g["before_rp"] = round(g["before_rp"] / n) if compare else None
        return sorted(out.values(), key=lambda g: -g["sum_rp"])

    buys = [r for r in cur if r["kind"] == "purchase"]
    small = [r for r in buys if r["amount_rp"] <= SMALL]
    limits = [c for c in con.execute("SELECT * FROM cards") if not card or c["name"].casefold() == card.casefold()]
    total = sum(r["amount_rp"] for r in cur)
    return {"first": first, "last": last, "months": n, "cards": accounts, "until": max((r["date"] for r in cur), default=None),
            "total_rp": total, "avg_rp": round(total / n), "before_rp": round(sum(r["amount_rp"] for r in old) / n) if compare else None,
            "limit_rp": sum(c["limit_rp"] for c in limits) if limits else None,
            "categories": groups(lambda r: r["cat"] or "Ohne Kategorie"),
            "shops": [g for g in groups(lambda r: shop(r["merchant_key"]) if r["kind"] != "fee" else "Auslandzuschläge") if g["count"] > 1][:15],
            "small": {"count": round(len(small) / n), "avg_rp": round(sum(r["amount_rp"] for r in small) / n)},
            "big": [{"date": r["date"], "text": r["description"], "account": r["account"], "amount_rp": r["amount_rp"]}
                    for r in sorted(buys, key=lambda r: -r["amount_rp"]) if r["amount_rp"] >= BIG]}
