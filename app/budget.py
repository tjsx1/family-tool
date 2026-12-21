"""Budgetrechnung. Wiederkehrende Posten werden auf Monate umgelegt (Jahresrechnung / 12)."""
import json
import re
from datetime import date, timedelta
from fractions import Fraction

BILL = re.compile(r"card center|viseca|swisscard|cembra|topcard|corn(è|e)rcard|zahlung an karte|"
                  r"kreditkarten?[- ]?(rechnung|abrechnung|zahlung)", re.I)
BILL_CATEGORY = "Kreditkarte ohne Details"

STEP = {"monthly": 1, "quarterly": 3, "fourmonthly": 4, "semiannual": 6, "yearly": 12}


def add_months(month: str, n: int) -> str:
    y, m = map(int, month.split("-"))
    total = y * 12 + m - 1 + n
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def active(item, month: str) -> bool:
    if item["interval"] == "once":
        return item["start_month"] == month
    return item["start_month"] <= month and (not item["end_month"] or month <= item["end_month"])


def monthly_share(item) -> Fraction:
    return Fraction(item["amount_rp"], STEP.get(item["interval"], 1))


def is_due(item, month: str) -> bool:
    if not active(item, month):
        return False
    if item["interval"] == "once":
        return True
    return (int(month[5:]) - item["due_month"]) % STEP[item["interval"]] == 0


def recurring(con) -> list[dict]:
    """Alle wiederkehrenden Posten, Löhne samt ihren Pensumsänderungen (nach Monat sortiert)."""
    steps: dict = {}
    for s in con.execute("SELECT * FROM pensum_steps ORDER BY from_month"):
        steps.setdefault(s["recurring_id"], []).append({"from_month": s["from_month"], "pensum": s["pensum"]})
    return [{**dict(r), "steps": steps.get(r["id"], [])}
            for r in con.execute("SELECT * FROM recurring ORDER BY kind DESC, name, start_month DESC")]


def pensum_at(item, month: str) -> int | None:
    return next((s["pensum"] for s in reversed(item["steps"]) if s["from_month"] <= month), item["pensum"])


def planned(item, month: str) -> int:
    """Monatlicher Posten in diesem Monat, beim Lohn samt 13. Monatslohn und Pensumsänderungen.

    Zulagen hängen nicht am Pensum. Der 13. richtet sich nach dem Schnitt des Kalenderjahres."""
    amount, extra = item["amount_rp"], item["extra_rp"] if int(month[5:]) == item["extra_month"] else 0
    if item["pensum"] and item["steps"]:
        fixed = item["allowance_rp"]
        amount = round(Fraction((amount - fixed) * pensum_at(item, month), item["pensum"])) + fixed
        extra = round(Fraction(extra * sum(pensum_at(item, f"{month[:4]}-{m:02d}") for m in range(1, 13)), 12 * item["pensum"]))
    return amount + extra


def matching_fixed(tx, fixed):
    """Wiederkehrender Posten, in dem diese Buchung schon enthalten ist (sonst zählte sie doppelt)."""
    text = tx["description"].casefold()
    for f in fixed:
        needle = f["match_text"].strip().casefold()
        # Ein Absender (Mobiliar) kann mehrere Verträge haben, dann entscheidet zusätzlich der Betrag.
        if f["match_amount"] and abs(abs(tx["amount_rp"]) - f["amount_rp"]) > max(100, f["amount_rp"] * 0.05):
            continue
        if needle and needle in text and active(f, tx["date"][:7]):
            return f
    return None


def loan(con, item) -> dict | None:
    """Stand eines Darlehens: Schuld zu Beginn minus alle passenden Zahlungen auf den importierten Konten."""
    if not item["loan_rp"]:
        return None
    needle, paid, count, last = item["match_text"].strip(), 0, 0, None
    if needle and not item["loan_interest"]:
        paid, count, last = con.execute(
            "SELECT COALESCE(SUM(amount_rp),0), COUNT(*), MAX(date) FROM transactions WHERE amount_rp>0 AND kind<>'payment' "
            "AND instr(lower(description), lower(?))>0", (needle,)).fetchone()
    left = max(0, item["loan_rp"] - paid)
    ends = None
    if not item["loan_interest"] and left and last and item["interval"] == "monthly":
        ends = add_months(last[:7], -(-left // item["amount_rp"]))
    return {"paid_rp": paid, "open_rp": left, "count": count, "ends": ends}


def prepaid(con, item, month: str) -> bool:
    """Rechnung für diesen Monat schon im Vormonat bezahlt (fällig am 1. Januar, überwiesen im Dezember)."""
    needle = item["match_text"].strip()
    if not needle or item["interval"] in ("monthly", "once") or not is_due(item, month):
        return False
    # Der Betrag muss ungefähr stimmen: ein Absender kann mehrere Rechnungen schicken.
    return con.execute(
        "SELECT 1 FROM transactions WHERE substr(date,1,7)=? AND kind NOT IN ('payment','transfer') AND (amount_rp<0)=? "
        "AND ABS(ABS(amount_rp)-?)*10<=? AND instr(lower(description), lower(?))>0 LIMIT 1",
        (add_months(month, -1), item["kind"] == "income", item["amount_rp"], item["amount_rp"], needle)).fetchone() is not None


def expected_income(con, day: str, amount_rp: int, text: str, by_amount=False) -> dict | None:
    """Erwartete Einnahme, die dieser Eingang (Betrag positiv) ist. Sie geht einer gelernten Regel des Absenders vor.

    Massgebend ist der Erkennungstext, Betrag ±10%. Mit by_amount reicht auch genau der Betrag, wenn er nicht rund ist
    und die Einnahme noch fehlt; dann gehört der Erkennungstext in die Buchung, sonst zählt der Posten weiter als offen."""
    month, exact = day[:7], None
    for i in recurring(con):
        needle = i["match_text"].strip()
        if i["kind"] != "income" or not needle or not is_due(i, month):
            continue
        plan = planned(i, month)
        if needle.casefold() in text.casefold() and abs(amount_rp - plan) * 10 <= plan:
            return i
        if by_amount and amount_rp == plan and amount_rp % 1000 and not con.execute(
                "SELECT 1 FROM transactions WHERE substr(date,1,7)=? AND kind='income' AND instr(lower(description), lower(?))>0 LIMIT 1",
                (month, needle)).fetchone():
            exact = exact or i
    return exact


def skipped(con, item, month: str) -> bool:
    """Schon im Vormonat bezahlt, oder vergangener Monat mit vollständigen Kontodaten, aber ohne diese Zahlung."""
    needle = item["match_text"].strip()
    if not needle:
        return False
    if prepaid(con, item, month):
        return True
    # instr statt LIKE: im Text können % und _ vorkommen. Gesucht wird das Konto, über das der Posten läuft.
    return con.execute(
        "SELECT 1 FROM transactions t WHERE substr(t.date,1,7)>? AND t.import_id IN (SELECT import_id FROM transactions "
        "WHERE import_id IS NOT NULL AND instr(lower(description), lower(?))>0) LIMIT 1", (month, needle)).fetchone() is not None


def open_bills(con) -> tuple[set[int], int | None]:
    """Kartenrechnungen, deren Einzelkäufe nicht importiert sind: sie zählen als Ausgabe, bis die Karte da ist.

    Wer eine davon von Hand auf «Übertrag» setzt (category_locked), will sie nicht mitzählen."""
    paid = [(date.fromisoformat(t["date"]), -t["amount_rp"]) for t in con.execute(
        "SELECT t.date, t.amount_rp FROM transactions t JOIN imports i ON i.id=t.import_id "
        "WHERE i.source='card' AND t.kind='payment' ORDER BY t.date")]
    ids = set()
    for t in con.execute("SELECT t.* FROM transactions t JOIN imports i ON i.id=t.import_id WHERE i.source='bank' "
                         "AND t.kind='transfer' AND t.amount_rp>0 ORDER BY t.date, t.id"):
        hit = next((p for p in paid if p[1] == t["amount_rp"]
                    and abs((p[0] - date.fromisoformat(t["date"])).days) <= 7), None)
        if hit:
            paid.remove(hit)
        elif BILL.search(t["description"]) and not t["category_locked"]:
            ids.add(t["id"])
    # TWINT innerhalb der Familie ohne sichtbaren Abgang lief über eine nicht importierte Karte und steckt in deren
    # Rechnung. Das Geld ist noch da, darum wird es von den Rechnungen abgezogen.
    # Nur TWINT-Abgänge erklären einen TWINT-Eingang: ein gleich hoher Bankübertrag am selben Tag ist etwas anderes.
    sent = [(date.fromisoformat(t["date"]), t["amount_rp"]) for t in con.execute(
        "SELECT date, amount_rp FROM transactions WHERE amount_rp>0 AND description LIKE '%TWINT%' AND (kind='transfer' OR description LIKE '%Geld an%') "
        "ORDER BY date")]
    for t in con.execute("SELECT * FROM transactions WHERE kind='transfer' AND amount_rp<0 "
                         "AND description LIKE '%Gutschrift UBS TWINT%' ORDER BY date, id"):
        hit = next((p for p in sent if p[1] == -t["amount_rp"]
                    and abs((p[0] - date.fromisoformat(t["date"])).days) <= 4), None)
        if hit:
            sent.remove(hit)
        elif ids:
            ids.add(t["id"])
    cat = con.execute("SELECT id FROM categories WHERE name=?", (BILL_CATEGORY,)).fetchone()
    return ids, cat["id"] if cat else None


def bill_month(t) -> str:
    """Für welchen Monat eine Kartenrechnung gilt. Fällig ist sie um den 10. für den Vormonat; wer erst
    ab dem 20. zahlt, begleicht schon den laufenden Monat. TWINT (negativ) gehört in den eigenen Monat."""
    if t["amount_rp"] < 0:
        return t["date"][:7]
    return (date.fromisoformat(t["date"]) - timedelta(days=19)).isoformat()[:7]


def unbilled_list(con, month: str) -> list:
    """Offene Beträge der Karten ohne Import, solange ihre Rechnung für diesen Monat noch nicht bezahlt ist."""
    known = {r["account"].strip().casefold() for r in con.execute("SELECT account FROM imports WHERE source='card' AND status='done'")}
    return [b for b in con.execute("SELECT * FROM balances WHERE kind='card' AND substr(as_of,1,7)=?", (month,))
            if b["name"].casefold() not in known]


def unbilled_cards(con, month: str) -> int:
    return sum(b["amount_rp"] for b in unbilled_list(con, month))


def subscription_names(con) -> dict:
    """Bestätigte Abos: ihre Kartenbuchungen zählen als Fixkosten, mit dem echten Betrag."""
    return {r["merchant_key"]: r["name"] for r in con.execute("SELECT * FROM subscriptions WHERE status<>'ignored'")}


def month_txs(con, month: str, bills) -> list:
    """Buchungen, die in diesem Monat zählen: ohne Überträge, Kartenrechnungen im Monat, für den sie gelten."""
    txs = con.execute("SELECT * FROM transactions WHERE substr(date,1,7) IN (?,?) AND kind<>'payment'",
                      (month, add_months(month, 1))).fetchall()
    return [t for t in txs if (bill_month(t) == month if t["id"] in bills[0]
                               else t["date"][:7] == month and t["kind"] != "transfer")]


def last_payment(con, item) -> dict:
    """Tag und Konto der letzten Zahlung, damit man einen offenen Posten mit dem E-Banking vergleichen kann."""
    needle = item["match_text"].strip()
    last = needle and con.execute(
        "SELECT t.date, i.account FROM transactions t LEFT JOIN imports i ON i.id=t.import_id WHERE t.kind<>'payment' "
        "AND (t.amount_rp<0)=? AND instr(lower(t.description), lower(?))>0 ORDER BY t.date DESC LIMIT 1",
        (item["kind"] == "income", needle)).fetchone()
    return {"day": int(last["date"][8:]) if last else None, "account": (last["account"] or "") if last else ""}


def month_totals(con, month: str, bills=None) -> dict:
    bill_ids, bill_cat = bills or open_bills(con)
    items = recurring(con)
    income = [i for i in items if i["kind"] == "income" and active(i, month)]
    fixed = [i for i in items if i["kind"] == "expense" and active(i, month)]
    txs = month_txs(con, month, (bill_ids, bill_cat))
    cats: dict = {}

    def bucket(cid):
        return cats.setdefault(cid, {"fixed": Fraction(0), "variable": 0})

    covered = received = card = 0
    on_card = {r["id"] for r in con.execute("SELECT id FROM imports WHERE source='card'")}
    own = subscription_names(con)
    actual: dict = {}
    for t in txs:
        if t["id"] in bill_ids:
            bucket(bill_cat)["variable"] += t["amount_rp"]
            card += t["amount_rp"]
            continue
        item = matching_fixed(t, income if t["kind"] == "income" else fixed)
        if item:
            covered += 1
            actual.setdefault(item["id"], []).append(t["amount_rp"])
        elif t["kind"] == "income":
            received -= t["amount_rp"]
        elif t["kind"] == "purchase" and t["merchant_key"] in own:
            bucket(t["category_id"])["fixed"] += t["amount_rp"]
        else:
            bucket(t["category_id"])["variable"] += t["amount_rp"]
            if t["import_id"] in on_card:
                card += t["amount_rp"]

    if not any(t["id"] in bill_ids and t["amount_rp"] > 0 for t in txs) and (unbilled := unbilled_cards(con, month)):
        bucket(bill_cat)["variable"] += unbilled
        card += unbilled

    def value(i):
        """Monatliches zählt mit dem echten Betrag, sobald gebucht (13. Monatslohn!), sonst mit dem geplanten."""
        booked = actual.get(i["id"])
        if i["interval"] != "monthly":
            return monthly_share(i)
        if booked:
            return Fraction(sum(booked) if i["kind"] == "expense" else -sum(booked))
        return Fraction(0) if skipped(con, i, month) else Fraction(planned(i, month))

    def paid(i):
        """Nicht umgelegt: eine Jahresrechnung zählt ganz im Monat, in dem sie bezahlt wird."""
        if i["interval"] == "monthly":
            return value(i)
        if i["id"] in actual:
            return abs(sum(actual[i["id"]]))
        return i["amount_rp"] if is_due(i, month) and not skipped(con, i, month) else 0

    for f in fixed:
        bucket(f["category_id"])["fixed"] += value(f)
    inc = round(sum((value(i) for i in income), Fraction(0))) + received
    fix = round(sum((c["fixed"] for c in cats.values()), Fraction(0)))
    var = sum(c["variable"] for c in cats.values())
    inc_paid = round(sum((Fraction(paid(i)) for i in income), Fraction(0))) + received
    fix_paid = round(sum((c["fixed"] for c in cats.values()), Fraction(0)) + sum((paid(i) - value(i) for i in fixed), Fraction(0)))
    return {"income_paid_rp": inc_paid, "fixed_paid_rp": fix_paid, "result_rp": inc_paid - fix_paid - var,
            "month": month, "income_rp": inc, "fixed_rp": fix, "variable_rp": var,
            "left_rp": inc - fix - var, "tx_count": len(txs), "covered_count": covered, "_card_rp": card, "_cats": cats,
            "_planned": [{"name": i["name"], "person": i["person"], "amount_rp": round(value(i))} for i in income
                         if value(i) and not (actual.get(i["id"]) and i["interval"] == "monthly")]}


def income_details(con, month: str) -> dict:
    """Woraus das Einkommen eines Monats besteht, und welche Eingänge bewusst nicht mitzählen."""
    totals = month_totals(con, month)
    regular = [i for i in con.execute("SELECT * FROM recurring WHERE kind='income'") if active(i, month)]
    bill_ids, _ = open_bills(con)
    groups = {"income": [], "spread": [], "credit": [], "transfer": []}
    for t in con.execute("SELECT t.*, i.account, i.source FROM transactions t LEFT JOIN imports i ON i.id=t.import_id "
                         "WHERE substr(t.date,1,7)=? AND t.amount_rp<0 AND t.kind<>'payment' ORDER BY t.amount_rp", (month,)):
        item = matching_fixed(t, regular) if t["kind"] == "income" else None
        # Nicht monatliches Einkommen (z. B. Bonus) ist umgelegt und steckt schon im geplanten Betrag.
        key = "spread" if item and item["interval"] != "monthly" else t["kind"] if t["kind"] in groups else "credit"
        if t["id"] in bill_ids:
            key = "credit"
        groups[key].append({**dict(t), "fixed_name": item["name"] if item else None,
                            "person": item["person"] if item else ""})
    accounts = [dict(r) for r in con.execute(
        "SELECT i.account, i.filename, MAX(t.date) AS until FROM imports i JOIN transactions t ON t.import_id=i.id "
        "WHERE i.source='bank' GROUP BY CASE WHEN i.account='' THEN i.filename ELSE i.account END")]
    return {"month": month, "income_rp": totals["income_rp"], "planned": totals["_planned"], **groups, "accounts": accounts}


def provisional(con, account: str) -> list[int]:
    """Buchungen aus Push-Meldungen, die der Import noch nicht ersetzt hat."""
    return [r["tx_id"] for r in con.execute("SELECT tx_id FROM notices WHERE status='booked' AND tx_id IS NOT NULL AND account=? COLLATE NOCASE", (account,))]


def cards(con, month: str) -> list[dict]:
    """Kartenlimiten im Monat. Alles auf der Karte zählt, auch Abos und TWINT. Ohne Import ist spent_rp None."""
    out = []
    for c in con.execute("SELECT * FROM cards WHERE from_month<=? ORDER BY name", (month,)):
        ids = [r["id"] for r in con.execute("SELECT id, account FROM imports WHERE source='card' AND status='done'")
               if r["account"].strip().casefold() == c["name"].casefold()]
        own = provisional(con, c["name"])
        known = f"(import_id IN ({','.join('?' * len(ids))}) OR id IN ({','.join('?' * len(own))}))"
        spent = con.execute(f"SELECT COALESCE(SUM(amount_rp),0) FROM transactions WHERE {known} "
                            "AND kind<>'payment' AND substr(date,1,7)=?", (*ids, *own, month)).fetchone()[0] if ids or own else None
        until = con.execute(f"SELECT MAX(date) FROM transactions WHERE {known}", (*ids, *own)).fetchone()[0] if ids or own else None
        out.append({"id": c["id"], "name": c["name"], "limit_rp": c["limit_rp"], "spent_rp": spent, "until": until})
    return out


PERIOD_DAY = 16  # an diesem Tag beginnt die Kreditkartenperiode
BILL_DAY = 10  # an diesem Tag ist die Rechnung fällig


def card_period(today: date) -> tuple[date, date]:
    """Erster und letzter Tag der laufenden Periode, vom 16. bis zum 15. des Folgemonats."""
    month = today.isoformat()[:7]
    if today.day < PERIOD_DAY:
        month = add_months(month, -1)
    first, following = (date.fromisoformat(f"{m}-{PERIOD_DAY:02d}") for m in (month, add_months(month, 1)))
    return first, following - timedelta(days=1)


def card_spent(con, name: str, today: date) -> dict:
    """Käufe einer Karte in der laufenden Periode, der offene Betrag und ob die vorherige Rechnung schon bezahlt ist."""
    span = (card_period(today)[0].isoformat(), today.isoformat())
    actions = [(a["at"], json.loads(a["undo"])) for a in con.execute(
        "SELECT datetime(at,'localtime') AS at, undo FROM chat_actions WHERE undone=0")]
    ids = [r["id"] for r in con.execute("SELECT id, account FROM imports WHERE source='card' AND status='done'")
           if r["account"].strip().casefold() == name.casefold()]
    marks = ",".join("?" * len(ids))
    stand = con.execute("SELECT * FROM balances WHERE kind='card' AND name=?", (name,)).fetchone()
    # Im Chat eingetragene Käufe haben keinen Import, ihr Konto steht nur in der Aktion.
    own = [u["tx"] for _, u in actions if "tx" in u and stand and u.get("balance", {}).get("id") == stand["id"]]
    pushed = provisional(con, name)
    own += pushed
    own_marks = ",".join("?" * len(own))
    txs = con.execute(f"SELECT * FROM transactions WHERE (import_id IN ({marks}) OR id IN ({own_marks})) AND date BETWEEN ? AND ?",
                      (*ids, *own, *span)).fetchall()
    until = con.execute(f"SELECT MAX(date) FROM transactions WHERE import_id IN ({marks})", ids).fetchone()[0] if ids else None
    until = max([until or "", *(t["date"] for t in txs if t["id"] in pushed)]) or None
    paid = any(t["kind"] == "payment" for t in txs) or any(
        at[:10] >= span[0] and any(stand and b["id"] == stand["id"] and b["delta"] < 0 for b in u.get("balances", [])) for at, u in actions)
    return {"spent_rp": sum(t["amount_rp"] for t in txs if t["kind"] != "payment"), "until": until, "paid": paid, "stand": stand}


def card_due(con, card, today: date) -> list[dict]:
    """Wann der offene Betrag fällig ist: Käufe bis zum 15. am 10. des Folgemonats, Käufe ab dem 16. einen Monat später.

    `month` ist der Monat, in dessen Saldo die Rechnung zählt: der Monat vor der Fälligkeit."""
    s = card_spent(con, card["name"], today)
    new = card["amount_rp"] if s["paid"] else min(max(0, s["spent_rp"]), max(0, card["amount_rp"]))
    month = card_period(today)[0].isoformat()[:7]
    parts = ((add_months(month, 1), card["amount_rp"] - new), (add_months(month, 2), new))
    return [{"date": f"{m}-{BILL_DAY:02d}", "month": add_months(m, -1), "amount_rp": rp} for m, rp in parts if rp]


def pace(con, today: date) -> dict:
    """Wie hoch jede Karte heute sein darf: Limite durch die Tage der Periode, mal die Tage bis und mit heute."""
    first, last = card_period(today)
    days, day = (last - first).days + 1, (today - first).days + 1
    span = (first.isoformat(), today.isoformat())
    out = []
    for c in con.execute("SELECT * FROM cards WHERE from_month<=? ORDER BY name", (last.isoformat()[:7],)).fetchall():
        s = card_spent(con, c["name"], today)
        spent, until, stand = s["spent_rp"], s["until"], s["stand"]
        # Ist die alte Rechnung in dieser Periode bezahlt, gehört der ganze offene Betrag zur laufenden Periode.
        # Vorher steckt sie noch drin, dann zählen nur die bekannten Käufe.
        if s["paid"] and stand and stand["as_of"] >= span[0] and stand["amount_rp"] > spent:
            spent, until = stand["amount_rp"], max(stand["as_of"], until or "")
        allowed = round(Fraction(c["limit_rp"] * day, days))
        catch_up = next((n for n in range(day, days + 1) if c["limit_rp"] * n >= spent * days), None)
        out.append({"id": c["id"], "name": c["name"], "limit_rp": c["limit_rp"], "per_day_rp": round(Fraction(c["limit_rp"], days)),
                    "allowed_rp": allowed, "spent_rp": spent if until else None, "until": until,
                    "ok_from": (first + timedelta(days=catch_up - 1)).isoformat() if catch_up else None})
    return {"first": span[0], "last": last.isoformat(), "today": span[1], "day": day, "days": days, "cards": out}


def cash(con, today: date) -> dict:
    """Was Ende Monat bleibt: Stände plus fehlende Löhne, minus offene Fixkosten und Kartenrechnungen, die bis zum 10. danach fällig sind."""
    month = today.isoformat()[:7]
    accounts = [dict(r) for r in con.execute("SELECT * FROM balances ORDER BY kind, name")]
    for a in accounts:
        a["due"] = card_due(con, a, today) if a["kind"] == "card" else []
    items = {k: [i for i in recurring(con) if i["kind"] == k and (is_due(i, month) or
                 (i["interval"] == "monthly" and active(i, month)))] for k in ("income", "expense")}
    booked, done = set(), []
    for t in con.execute("SELECT t.*, i.account FROM transactions t LEFT JOIN imports i ON i.id=t.import_id "
                         "WHERE substr(t.date,1,7)=? AND t.kind NOT IN ('payment','transfer') ORDER BY t.date, t.id", (month,)):
        if f := matching_fixed(t, items["income" if t["kind"] == "income" else "expense"]):
            booked.add(f["id"])
            done.append({"name": f["name"], "person": f["person"], "kind": f["kind"], "amount_rp": -t["amount_rp"],
                         "date": t["date"], "account": t["account"] or ""})

    def still(kind):
        out = []
        for i in items[kind]:
            if i["id"] in booked or prepaid(con, i, month):
                continue
            out.append({"name": i["name"], "person": i["person"], "amount_rp": planned(i, month), **last_payment(con, i)})
        return sorted(out, key=lambda x: (x["day"] or 32, x["name"]))
    income, expense = still("income"), still("expense")
    # Vom 1. bis zum 15. läuft die Rechnung noch, die in diesem Monat zählt: bis zur Limite kommt noch etwas dazu.
    rest, running = 0, add_months(card_period(today)[0].isoformat()[:7], 1)
    if running == month:
        limit = {r["name"]: r["limit_rp"] for r in con.execute("SELECT * FROM cards WHERE from_month<=?", (month,))}
        rest = sum(max(0, limit.get(a["name"], 0) - sum(x["amount_rp"] for x in a["due"] if x["month"] == month))
                   for a in accounts if a["kind"] == "card")
    total = (sum(a["amount_rp"] for a in accounts if a["kind"] == "bank")
             - sum(x["amount_rp"] for a in accounts for x in a["due"] if x["month"] <= month) - rest
             + sum(i["amount_rp"] for i in income) - sum(i["amount_rp"] for i in expense))
    return {"month": month, "accounts": accounts, "income": income, "expense": expense, "done": done, "card_rest_rp": rest, "total_rp": total}


def summary(con, month: str) -> dict:
    bills = open_bills(con)
    cur = month_totals(con, month, bills)
    cats = cur.pop("_cats")
    cur.pop("_planned")
    cur.pop("_card_rp")
    rows = []
    for c in [*con.execute("SELECT * FROM categories ORDER BY name"), None]:
        cid = c["id"] if c else None
        b = cats.get(cid, {"fixed": Fraction(0), "variable": 0})
        budget = c["budget_rp"] if c else None
        fixed = round(b["fixed"])
        if b["fixed"] or b["variable"] or budget is not None:
            rows.append({"id": cid, "name": c["name"] if c else "Ohne Kategorie", "budget_rp": budget,
                         "fixed_rp": fixed, "variable_rp": b["variable"],
                         "spent_rp": fixed + b["variable"]})
    rows.sort(key=lambda r: -r["spent_rp"])
    trend = []
    for i in range(-11, 1):
        t = month_totals(con, add_months(month, i), bills)
        t.pop("_cats")
        t.pop("_planned")
        t.pop("_card_rp")
        trend.append(t)
    fixed = [i for i in con.execute("SELECT * FROM recurring WHERE kind='expense'") if active(i, month)]
    booked = {f["id"] for t in con.execute("SELECT * FROM transactions WHERE substr(date,1,7)=? AND amount_rp>0 "
                                           "AND kind NOT IN ('payment','transfer')", (month,)) if (f := matching_fixed(t, fixed))}
    due = [{"name": r["name"], "amount_rp": r["amount_rp"], "paid": r["id"] in booked or prepaid(con, r, month)}
           for r in con.execute("SELECT * FROM recurring WHERE kind='expense' AND interval<>'monthly' "
                                "ORDER BY amount_rp DESC") if is_due(r, month)]
    return {**cur, "categories": rows, "trend": trend, "due": due, "cards": cards(con, month),
            "unbilled_rp": 0 if any(t["amount_rp"] > 0 and bill_month(t) == month for t in con.execute("SELECT * FROM transactions WHERE amount_rp>0")
                                    if t["id"] in bills[0]) else unbilled_cards(con, month)}
