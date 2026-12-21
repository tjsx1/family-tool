"""Übersicht eines Monats in zwei Blöcken: abgerechnet (gebucht) und Prognose (noch offen), je nach Kategorie.

Anders als bei den Budgets wird nichts umgelegt. Abgerechnet plus Prognose ergibt genau `result_rp` («wirft ab»)."""
from datetime import date

from . import budget, forecast

MISC = "Gutschriften & TWINT"
CARDS = "Alltag mit den Kreditkarten"
RHYTHM = {"monthly": "", "quarterly": "vierteljährlich", "fourmonthly": "alle 4 Monate", "semiannual": "halbjährlich",
          "yearly": "jährlich", "once": "einmalig"}


class Groups:
    """Sammelt Positionen nach Kategorie. Beträge sind positiv, eine Rückzahlung in den Ausgaben ist negativ."""

    def __init__(self, con):
        self.cats = {c["id"]: c for c in con.execute("SELECT * FROM categories")}
        self.rows: dict = {"income": {}, "expense": {}}

    def add(self, side, cid, rp, text, name=None, **more):
        cat = self.cats.get(cid)
        g = self.rows[side].setdefault((cid, name), {
            "id": cid, "name": name or (cat["name"] if cat else "Ohne Kategorie"),
            "budget_rp": cat["budget_rp"] if cat else None, "amount_rp": 0, "items": []})
        g["amount_rp"] += rp
        g["items"].append({"text": text, "amount_rp": rp, "date": None, "note": "", "account": "", "source": None, "day": None, **more})

    def out(self) -> dict:
        res = {}
        for side, groups in self.rows.items():
            for g in groups.values():
                g["items"].sort(key=lambda i: (i["date"] or "", i["day"] or 0, -i["amount_rp"]))
            res[side] = sorted(groups.values(), key=lambda g: -g["amount_rp"])
        return res


def wage(i) -> str:
    return f"Lohn {i['person']}" if i["person"] else i["name"]


def view(con, month: str, today: date) -> dict:
    now = today.isoformat()[:7]
    if month > now:
        f = forecast.forecast(con, today)
        if m := next((x for x in f["months"] if x["month"] == month), None):
            return future(con, f, m)
    return booked(con, month)


def booked(con, month: str) -> dict:
    done, still = Groups(con), Groups(con)
    bills = bill_ids, bill_cat = budget.open_bills(con)
    items = [i for i in budget.recurring(con) if budget.active(i, month)]
    by_kind = {k: [i for i in items if i["kind"] == k] for k in ("income", "expense")}
    own = budget.subscription_names(con)
    source = {r["id"]: r for r in con.execute("SELECT * FROM imports")}
    seen = set()
    txs = budget.month_txs(con, month, bills)
    for t in txs:
        imp = source.get(t["import_id"])
        more = {"date": t["date"], "account": imp["account"] if imp else "", "source": imp["source"] if imp else None}
        if t["id"] in bill_ids:
            done.add("expense", bill_cat, t["amount_rp"], t["description"], **more)
            continue
        hit = budget.matching_fixed(t, by_kind["income" if t["kind"] == "income" else "expense"])
        if hit:
            seen.add(hit["id"])
        if t["kind"] == "income":
            done.add("income", None, -t["amount_rp"], t["description"], wage(hit) if hit else "Weitere Einnahmen", **more)
        elif hit:
            done.add("expense", hit["category_id"], t["amount_rp"], t["description"], note=hit["name"], **more)
        elif t["kind"] == "credit" and (t["category_id"] is None or "gutschrift ubs twint" in t["description"].casefold()):
            done.add("income", None, -t["amount_rp"], t["description"], MISC, **more)
        else:
            sub = own.get(t["merchant_key"]) if t["kind"] == "purchase" else None
            done.add("expense", t["category_id"], t["amount_rp"], t["description"], note="Abo" if sub else "", **more)
    if not any(t["id"] in bill_ids and t["amount_rp"] > 0 for t in txs):
        for b in budget.unbilled_list(con, month):
            done.add("expense", bill_cat, b["amount_rp"], b["name"], note="offener Betrag, Einkäufe nicht importiert", date=b["as_of"])
    for i in items:
        monthly = i["interval"] == "monthly"
        if i["id"] in seen or budget.skipped(con, i, month) or not (monthly or budget.is_due(i, month)):
            continue
        last = budget.last_payment(con, i)
        still.add(i["kind"], i["category_id"] if i["kind"] == "expense" else None, budget.planned(i, month) if monthly else i["amount_rp"],
                  i["name"], wage(i) if i["kind"] == "income" else None, note=RHYTHM[i["interval"]], **last)
    return {"month": month, "booked": done.out(), "open": still.out()}


def future(con, f: dict, m: dict) -> dict:
    plan = Groups(con)
    for i in m["incomes"]:
        note = [f"{i['pensum']}%" if i["pensum"] is not None else "", "mit 13. Monatslohn" if i["extra"] else ""]
        plan.add("income", None, i["amount_rp"], i["name"], wage(i), note=" · ".join(filter(None, note)))
    for x in m["special"] + m["monthly"]:
        note = [RHYTHM[x["interval"]], "Abo" if x["sub"] else ""]
        plan.add("expense", x["category_id"], x["amount_rp"], x["name"], note=" · ".join(filter(None, note)))
    if f["variable_month_rp"]:
        limited = f["card_limit_rp"] is not None
        plan.add("expense", None, f["variable_month_rp"], "Rest der Kartenlimite" if limited else "Variable Ausgaben",
                 CARDS if limited else "Variable Ausgaben",
                 note=f"Limite {f['card_limit_rp'] // 100} minus Abos auf der Karte" if limited else f"Schnitt der letzten {f['based_on']} Monate")
    return {"month": m["month"], "booked": {"income": [], "expense": []}, "open": plan.out()}
