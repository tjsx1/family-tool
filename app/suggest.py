"""Lohn und Fixkosten aus dem Kontoauszug vorschlagen. Übernommen wird nur, was die Familie bestätigt."""
import re
from collections import Counter, defaultdict
from datetime import date
from statistics import median

from .budget import matching_fixed
from .subs import GAPS


ABO = re.compile(r"\babos?\b|mobile|internet|serafe|swisscom|sunrise|netflix|spotify|fitness", re.I)


def party(description: str) -> str:
    return description.split(";")[0].strip()


def rhythm(days: list[date]) -> str | None:
    gaps = [(b - a).days for a, b in zip(days, days[1:])]
    if len(gaps) < 2:
        return None
    for interval, (lo, hi) in GAPS.items():
        # Banktage, Feiertage und der frühe Dezemberlohn verschieben mehr als bei Kartenabos.
        slack = 0 if interval == "monthly" else 14
        if lo - slack <= median(gaps) <= hi + slack and sum(lo - 8 <= g <= hi + 14 for g in gaps) / len(gaps) >= 0.7:
            return interval
    return None


def yearly_pair(txs) -> tuple | None:
    """Letzte Zahlung, die es vor rund einem Jahr fast gleich hoch schon gab. Viele Buchungen = Laden, keine Jahresrechnung."""
    if len(txs) > 12 or txs[-1]["amount_rp"] < 500:
        return None
    for t in reversed(txs):
        for old in txs:
            gap = (date.fromisoformat(t["date"]) - date.fromisoformat(old["date"])).days
            if 335 <= gap <= 395 and abs(t["amount_rp"] - old["amount_rp"]) <= old["amount_rp"] * 0.1:
                return old, t
    return None


def suggestions(con) -> list[dict]:
    groups = defaultdict(list)
    newest = None
    for t in con.execute("SELECT t.* FROM transactions t JOIN imports i ON i.id=t.import_id WHERE i.source='bank' "
                         "AND t.kind IN ('income','purchase','fee') ORDER BY t.date, t.id"):
        newest = date.fromisoformat(t["date"])
        groups[("income" if t["kind"] == "income" else "expense", party(t["description"]).casefold())].append(t)
    known = [r for r in con.execute("SELECT * FROM recurring")]
    hidden = {(r["kind"], r["name"]) for r in con.execute("SELECT kind, name FROM dismissed")}
    out = []
    for (kind, name), txs in groups.items():
        if (kind, name) in hidden or len(name) < 4:
            continue
        interval = rhythm(sorted({date.fromisoformat(t["date"]) for t in txs}))
        last = txs[-1]
        pair = yearly_pair(txs) if kind == "expense" and not interval else None
        if pair and (newest - date.fromisoformat(pair[1]["date"])).days <= 395 and not matching_fixed(
                pair[1], [r for r in known if r["kind"] == kind]):
            old, t = pair
            out.append({"key": name, "kind": kind, "name": party(t["description"])[:100], "person": "", "amount_rp": t["amount_rp"],
                        "interval": "yearly", "due_month": int(t["date"][5:7]), "start_month": t["date"][:7], "end_month": None,
                        "doc_id": None, "match_amount": len(txs) > 2, "category_id": t["category_id"], "match_text": party(t["description"])[:100],
                        "note": "", "is_sub": bool(ABO.search(t["description"])), "count": 2, "last": t["date"],
                        "reason": f"Vorjahr {old['amount_rp'] / 100:.2f}"})
            continue
        if not interval or (newest - date.fromisoformat(last["date"])).days > GAPS[interval][1] + 20:
            continue
        recent = [abs(t["amount_rp"]) for t in txs[-6:]]
        amount, hits = Counter(recent).most_common(1)[0]
        if hits < max(2, len(recent) / 2):
            continue
        if len(recent) > 1 and recent[-1] == recent[-2]:
            amount = recent[-1]  # neue Prämie oder neuer Preis
        if matching_fixed(last, [r for r in known if r["kind"] == kind]):
            continue
        reason = re.search(r"Zahlungsgrund: ([^;]{3,60})", last["description"])
        out.append({"key": name, "kind": kind, "name": party(last["description"])[:100], "person": "", "amount_rp": amount,
                    "interval": interval, "due_month": int(last["date"][5:7]), "start_month": txs[0]["date"][:7],
                    "end_month": None, "doc_id": None, "match_amount": False, "category_id": last["category_id"] if kind == "expense" else None,
                    "match_text": party(last["description"])[:100], "note": "", "is_sub": bool(ABO.search(last["description"])), "count": len(txs), "last": last["date"],
                    "reason": reason[1].strip() if reason and not reason[1].startswith(("QRR", "Bitte keine")) else ""})
    return sorted(out, key=lambda s: (s["kind"] != "income", -s["amount_rp"]))
