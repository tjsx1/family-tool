"""Prognose: was in den nächsten 12 Monaten tatsächlich fällig wird (nicht umgelegt)."""
from datetime import date

from . import budget, subs, taxcalc


def card_bills(con, accounts: list[dict], today: date, months: list[str], limits: int | None) -> dict[str, int]:
    """Kartenrechnungen im Monat vor der Fälligkeit: die laufende Periode mindestens mit der Limite, spätere mit der Limite."""
    cards = {a["name"]: a for a in accounts if a["kind"] == "card"}
    due = lambda name, month: sum(x["amount_rp"] for x in cards[name]["due"] if x["month"] == month) if name in cards else 0
    if limits is None:
        return {m: sum(due(n, m) for n in cards) for m in months}
    out = dict.fromkeys(months, limits)
    running = budget.add_months(budget.card_period(today)[0].isoformat()[:7], 1)
    if cards and running in out:
        limit = {r["name"]: r["limit_rp"] for r in con.execute("SELECT * FROM cards WHERE from_month<=?", (months[0],))}
        out[running] = sum(max(limit.get(n, 0), due(n, running)) for n in {*limit, *cards})
    return out


def forecast(con, today: date) -> dict:
    now = today.isoformat()[:7]
    items = budget.recurring(con)
    calc = taxcalc.inputs(con, today.year + 1) is not None  # dann ersetzt der Steuerrechner den von Hand geschätzten Posten
    running = [s for s in subs.overview(con, today)["items"] if s["running"] and s["last"]]
    sub_cat = {r["merchant_key"]: r["category_id"] for r in con.execute(  # Kategorie der jüngsten Buchung
        "SELECT merchant_key, category_id, MAX(date) FROM transactions WHERE kind='purchase' GROUP BY merchant_key")}
    months = []
    for n in range(1, 13):
        month = budget.add_months(now, n)
        income = sum(budget.planned(i, month) if i["interval"] == "monthly" else i["amount_rp"]
                     for i in items if i["kind"] == "income" and budget.is_due(i, month))
        incomes = [{"name": i["name"], "person": i["person"], "pensum": budget.pensum_at(i, month), "amount_rp": budget.planned(i, month) if i["interval"] == "monthly" else i["amount_rp"],
                    "extra": bool(i["interval"] == "monthly" and i["extra_rp"] and int(month[5:]) == i["extra_month"])}
                   for i in items if i["kind"] == "income" and budget.is_due(i, month)]
        regular, special, monthly = 0, [], []
        for i in items:
            if i["kind"] == "expense" and budget.is_due(i, month) and not budget.prepaid(con, i, month) and not (calc and taxcalc.STATE_ITEM.search(i["name"])):
                if i["interval"] == "monthly":
                    regular += i["amount_rp"]
                    monthly.append({"name": i["name"], "amount_rp": i["amount_rp"], "sub": bool(i["is_sub"]), "interval": "monthly", "category_id": i["category_id"]})
                else:
                    special.append({"name": i["name"], "amount_rp": i["amount_rp"], "interval": i["interval"], "sub": bool(i["is_sub"]), "category_id": i["category_id"]})
        if calc:
            special += taxcalc.payments(con, month, items)
        for s in running:
            step = budget.STEP[s["interval"]]
            y, m = map(int, month.split("-"))
            ly, lm = map(int, s["last"][:7].split("-"))
            if ((y - ly) * 12 + m - lm) % step or (s["ends_on"] and f"{month}-01" >= s["ends_on"]):
                continue
            if step == 1:
                regular += s["amount_rp"]
                monthly.append({"name": s["name"], "amount_rp": s["amount_rp"], "sub": True, "interval": "monthly", "category_id": sub_cat.get(s["merchant_key"])})
            else:
                special.append({"name": s["name"], "amount_rp": s["amount_rp"], "interval": s["interval"], "sub": True, "category_id": sub_cat.get(s["merchant_key"])})
        special.sort(key=lambda x: -x["amount_rp"])
        monthly.sort(key=lambda x: -x["amount_rp"])
        months.append({"month": month, "income_rp": income, "regular_rp": regular, "special": special, "incomes": incomes, "monthly": monthly,
                       "fixed_rp": regular + sum(x["amount_rp"] for x in special)})
    bills = budget.open_bills(con)
    past = [budget.month_totals(con, budget.add_months(now, -n), bills) for n in range(1, 13)]
    past = [p for p in past if p["tx_count"]]
    # Sind die Löhne mit Pensum erfasst, gelten sie. Sonst die echten Eingänge, weil oft Löhne fehlen.
    planned = sum(m["income_rp"] for m in months)
    exact = any(i["pensum"] for i in items if i["kind"] == "income" and budget.active(i, months[0]["month"]))
    income = round(sum(p["income_rp"] for p in past) * 12 / len(past)) if past and not exact else planned
    avg = round(sum(p["variable_rp"] for p in past) / len(past)) if past else None
    # Mit Kartenlimiten zählt nur die Limite, ohne Abos auf der Karte (die stecken schon in den Fixkosten).
    # Variable Zahlungen direkt vom Konto (Arzt, Handwerker) bleiben draussen.
    limits = con.execute("SELECT SUM(limit_rp) FROM cards WHERE from_month<=?", (months[0]["month"],)).fetchone()[0]
    card_before = None
    variable = avg
    if limits is not None and past:
        card_before = round(sum(p["_card_rp"] for p in past) / len(past))
        on_card = {r["merchant_key"] for r in con.execute(
            "SELECT DISTINCT t.merchant_key FROM transactions t JOIN imports i ON i.id=t.import_id WHERE i.source='card'")}
        card_subs = round(sum(s["amount_rp"] / budget.STEP[s["interval"]] for s in running if s["merchant_key"] in on_card))
        variable = max(0, limits - card_subs)
    # Laufender Stand: eine Kartenrechnung zählt im Monat vor ihrer Fälligkeit am 10., nicht beim Einkauf.
    start = budget.cash(con, today)
    level = start["total_rp"] if start["accounts"] else None
    bills = card_bills(con, start["accounts"], today, [m["month"] for m in months], limits)
    for m in months:
        m["result_rp"] = m["income_rp"] - m["fixed_rp"] - (variable or 0)
        m["start_rp"] = level
        m["bill_rp"], m["later_rp"] = bills[m["month"]], limits or 0   # Rechnung, die am 10. danach fällig ist, Einkäufe für spätere Rechnungen
        level = None if level is None else level + m["result_rp"] + m["later_rp"] - m["bill_rp"]
        m["end_rp"] = level
    return {"variable_month_rp": variable, "card_limit_rp": limits, "card_before_rp": card_before,
            "months": months, "fixed_rp": sum(m["fixed_rp"] for m in months), "income_rp": income,
            "variable_avg_rp": avg, "based_on": len(past), "income_exact": exact}
