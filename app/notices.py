"""Push-Meldungen von Google Pay, TWINT und UBS als vorläufige Buchungen.

Die Android-App schickt nur Meldungen dieser Apps, die einen Betrag enthalten. Von selbst gebucht wird nur, was eindeutig eine
Zahlung mit Betrag in Franken und Händler ist; alles andere wartet auf eine Entscheidung. Beim Import ersetzt die echte Buchung
die vorläufige (gleiche Zeile in `transactions`, damit Kategorie und Hausunterhalt erhalten bleiben)."""
import re
from datetime import date, datetime, timedelta

from . import budget, parsing

NAMES = {"google": "Google Pay", "twint": "TWINT", "ubs": "UBS"}
MATCH_DAYS = 7      # so weit darf das Bankdatum neben der Meldung liegen
SAME_MINUTES = 30   # Google meldet eine Zahlung manchmal erst Minuten nach der Bank
REPEAT_SECONDS = 120
AGAIN_HOURS = 3     # Google Pay meldete denselben Kauf 26 Minuten später nochmals
AGAIN = "vielleicht doppelt gemeldet"

_NUM = r"(\d{1,3}(?:['’, \u00a0\u202f]\d{3})+|\d+)(?:[.,](\d{2}|[-–]{1,2}))?(?!\d)"
_CUR = r"(CHF|S?Fr\.|EUR|€|USD|\$|GBP|£)"
AMOUNT = re.compile(rf"{_CUR}\s*[-–+]?\s*{_NUM}", re.I)
AMOUNT_AFTER = re.compile(rf"(?<![\d.,:'’]){_NUM}\s*(CHF|Franken|EUR|€|USD|GBP|£)", re.I)
CARD = re.compile(r"(?:(?:[•·*●xX.]\s*){2,}|…\s*|\b(?:visa|mastercard|karte|card)\s+[\"«»“”„]?)(\d{4})(?![\d.,]*\d)", re.I)
BALANCE = re.compile(r"(saldo|kontostand|verfügbar\w*|balance|available)\b[^.\n]{0,40}?" + AMOUNT.pattern, re.I)
FAILED = re.compile(r"abgelehnt|fehlgeschlagen|nicht (ausgeführt|erfolgreich|möglich|belastet|bezahlt)|abgebrochen|declined|failed|unsuccessful", re.I)
NO_PAYMENT = re.compile(r"anforder|angefordert|fordert|möchte .{0,40}von dir|request|rabatt|cashback|gutschein|super ?deal|gewinn|sparen|\bspare\b|geschenkt|"
                        r"limite|unter(schritten)?\b.{0,20}(CHF|saldo)|neue (e-?bill|rechnung)|e-?bill.{0,30}(erhalten|eingetroffen)|fällig|freigeben|bestätigen|\bcode\b", re.I)
REFUND = re.compile(r"rückerstattung|erstattet|refund|storn", re.I)
INFLOW = re.compile(r"erhalten|empfangen|hat dir|gutgeschrieben|gutschrift|geldeingang|zahlungseingang|received|sent you|credited", re.I)
OUTFLOW = re.compile(r"bezahl|gezahlt|zahlung|gesendet|geschickt|überwiesen|belastet|belastung|einkauf|paid|payment|purchase|you sent|debited", re.I)
PRIVATE = re.compile(r"gesendet|geschickt|überwiesen|you sent", re.I)
GENERIC = re.compile(r"^(google (pay|wallet)|wallet|(ubs )?twint|ubs( .*)?|(neue )?(zahlung|transaktion|belastung|gutschrift|kartenzahlung|payment)\b.*)?$", re.I)
_END = r"(?=\s+(?:CHF|Fr\.|EUR|€|USD|bezahlt|gezahlt|gesendet|geschickt|überwiesen|erhalten|empfangen|belastet|gutgeschrieben|wurden?|ist|hat|für|auf|am|um|mit|über|in Höhe|was|with|on)\b|\s*[.,;:!\n](?:\s|$)|\s*\d+[.,]\d\d|\s*$)"
PARTY_OUT = re.compile(r"\b(?:bei|an|at|to)\s+(?!(?:dich|deine?|ihre?)\b)(.{2,60}?)" + _END, re.I)
PARTY_IN = re.compile(r"\b(?:von|from)\s+(?!(?:dir|deine[mr]?|ihre[mr]?|CHF|\d)\b)(.{2,60}?)" + _END, re.I)
# UBS-Karte: «CHF 40.00 wurden der Karte "1234" belastet. HÄNDLER ORT     LU CHE. Verfügbarer Betrag: …»
UBS_CARD = re.compile(r"\bder Karte\b[^.\n]{0,20}\bbelastet\.\s+(.{2,100}?)(?:\s+[A-Z]{2})?(?:\s+[A-Z]{3})?\.(?=\s|$)")
SENDER = re.compile(r"(?:^|\n)\s*([^\n]{2,60}?)\s+(?:hat dir|sent you)\b", re.I)


def amounts(text: str) -> list[tuple[str, int]]:
    out = []
    text = CARD.sub(" ", text)  # die Kartennummer ist kein Betrag
    # «12.50 CHF» nur, wenn nirgends «CHF 12.50» steht, sonst wird aus «Filiale 12 CHF 5.00» auch noch 12 Franken.
    for cur, whole, cents in [m.groups() for m in AMOUNT.finditer(text)] or [(m[3], m[1], m[2]) for m in AMOUNT_AFTER.finditer(text)]:
        cur = {"€": "EUR", "$": "USD", "£": "GBP"}.get(cur, cur.upper())
        if cur in ("FR.", "SFR.", "FRANKEN"):
            cur = "CHF"
        out.append((cur, int(re.sub(r"\D", "", whole)) * 100 + (int(cents) if cents and cents.isdigit() else 0)))
    return out


def _party(pattern, text: str) -> str:
    m = pattern.search(re.sub(r"\bSt\. ", "St.\x01", text))  # «Volg St. Gallen» endet nicht beim Punkt
    name = m[1].replace("\x01", " ").strip(" .,:;«»\"'") if m else ""
    return "" if GENERIC.match(name) or re.match(r"(konto|karte|kreditkarte|iban)\b", name, re.I) else name


def read(app: str, title: str, text: str) -> dict:
    """Liest eine Meldung. status: booked (eindeutig), check (nachfragen) oder dismissed (keine Zahlung)."""
    title, text = title.strip(), text.strip()
    full = BALANCE.sub(" ", f"{title}\n{text}")
    found = amounts(full)
    francs = list(dict.fromkeys(a for cur, a in found if cur == "CHF" and a))
    card = CARD.search(full)
    out = {"status": "check", "reason": "", "amount_rp": francs[0] if len(francs) == 1 else None, "kind": "purchase", "description": "",
           "card": card[1] if card else ""}
    refund, inflow = bool(REFUND.search(full)), bool(INFLOW.search(full))
    if app == "google":
        out["description"] = (_party(PARTY_OUT, full) if GENERIC.match(title) else title)[:150]
        inflow = refund   # Google Pay kennt nur Zahlungen und Rückerstattungen
        clear = bool(card or OUTFLOW.search(full) or re.match(r"\s*" + AMOUNT.pattern, text, re.I))
    else:
        # «Max hat dir CHF 20 gesendet» enthält beides, der Eingang gewinnt.
        name = (_party(SENDER, full) or _party(PARTY_IN, full)) if inflow else _party(PARTY_OUT, full)
        if app == "ubs" and not inflow and (m := UBS_CARD.search(text)):
            name = " ".join(m[1].split())
        if not name and not GENERIC.match(title) and not amounts(title) and not INFLOW.search(title) and not OUTFLOW.search(title):
            name = title
        out["description"] = name[:150]
        clear = inflow or refund or bool(OUTFLOW.search(full))
        if app == "twint" and name:
            # So schreiben es Bank und Karte, damit gelernte Regeln greifen.
            out["description"] = f"{name[:150]}; Gutschrift UBS TWINT" if inflow else f"TWINT *Geld an {name[:130]}" if PRIVATE.search(full) else name[:150]
    if inflow or refund:
        out["kind"] = "credit"
    if FAILED.search(full):
        return {**out, "status": "dismissed", "reason": "Zahlung hat nicht geklappt"}
    if app != "google" and NO_PAYMENT.search(full):
        return {**out, "status": "dismissed", "reason": "Keine Zahlung"}
    if app == "ubs" and parsing.TRANSFER.search(full):
        out["kind"] = "transfer"
    if not francs:
        out["reason"] = "Fremdwährung, Betrag in Franken fehlt"
    elif len(francs) > 1:
        out["reason"] = "Mehrere Beträge in der Meldung"
    elif not clear:
        out["reason"] = "Nicht sicher, ob das eine Zahlung ist"
    elif not out["description"]:
        out["reason"] = "Händler steht nicht in der Meldung"
    elif app == "ubs" and (inflow or out["kind"] == "transfer" or not (card or re.search(r"karte|card|einkauf|purchase", full, re.I))):
        # Lohn, Miete, Daueraufträge: falsch gebucht zählten sie neben den Fixkosten doppelt.
        out["reason"] = "Kontobewegung, bitte zuordnen"
    else:
        out["status"] = "booked"
    return out


def _accounts(c) -> dict:
    return {r["name"].casefold(): r for r in c.execute("SELECT * FROM balances")}


def _move(c, n, sign: int, late=False):
    """Führt den erfassten Kontostand nach, wie der Chat: nur, wenn er die Buchung noch nicht kennt."""
    if sign < 0:
        if n["balance_id"]:
            c.execute("UPDATE balances SET amount_rp=amount_rp-? WHERE id=?", (n["delta_rp"], n["balance_id"]))
            c.execute("UPDATE notices SET balance_id=NULL, delta_rp=0 WHERE id=?", (n["id"],))
        return
    acc = _accounts(c).get(n["account"].casefold())
    t = c.execute("SELECT * FROM transactions WHERE id=?", (n["tx_id"],)).fetchone()
    if not acc or not t or t["date"] < acc["as_of"] or (late and t["date"] == acc["as_of"]):
        return
    delta = t["amount_rp"] if acc["kind"] == "card" else -t["amount_rp"]
    c.execute("UPDATE balances SET amount_rp=amount_rp+? WHERE id=?", (delta, acc["id"]))
    c.execute("UPDATE notices SET balance_id=?, delta_rp=? WHERE id=?", (acc["id"], delta, n["id"]))


def stand_set(c, name: str):
    """Ein neu eingegebener Kontostand enthält die bisherigen Zahlungen schon: spätere Korrekturen ändern ihn nicht mehr."""
    c.execute("UPDATE notices SET balance_id=NULL, delta_rp=0 WHERE balance_id IN (SELECT id FROM balances WHERE name=?)", (name,))


def _get(c, nid: int):
    return c.execute("SELECT * FROM notices WHERE id=?", (nid,)).fetchone()


def book(c, nid: int, amount_rp: int, description: str, kind: str, category_id=None, locked=False):
    """amount_rp ist immer positiv, die Richtung kommt aus der Art (Einkommen und Gutschrift sind Eingänge)."""
    n = _get(c, nid)
    inflow = kind in ("credit", "income") or (kind == "transfer" and n["inflow"])
    key = parsing.merchant_key(description)
    if not locked:
        if rule := c.execute("SELECT * FROM kind_rules WHERE merchant_key=? AND inflow=?", (key, int(inflow))).fetchone():
            kind, category_id = rule["kind"], rule["category_id"]
        elif kind != "transfer" and (rule := c.execute("SELECT category_id FROM merchant_rules WHERE merchant_key=?", (key,)).fetchone()):
            category_id = rule["category_id"]
        if kind == "credit" and budget.expected_income(c, n["at"][:10], amount_rp, description):
            kind, category_id = "income", None
    tid = c.execute("INSERT INTO transactions(import_id,date,description,merchant_key,amount_rp,kind,category_id,category_locked) VALUES (NULL,?,?,?,?,?,?,?)",
                    (n["at"][:10], description, key, -amount_rp if inflow else amount_rp, kind, None if kind in ("income", "transfer") else category_id, int(locked))).lastrowid
    c.execute("UPDATE notices SET status='booked', reason='', tx_id=?, amount_rp=? WHERE id=?", (tid, amount_rp, nid))
    _move(c, _get(c, nid), 1)


def drop(c, nid: int):
    """Nimmt eine Meldung aus dem Budget. Die Meldung selbst bleibt als «nicht gebucht» stehen."""
    n = _get(c, nid)
    _move(c, n, -1)
    c.execute("UPDATE notices SET status='dismissed', reason='Von Hand entfernt', tx_id=NULL WHERE id=?", (nid,))
    if n["tx_id"] and n["status"] == "booked":
        c.execute("DELETE FROM transactions WHERE id=? AND import_id IS NULL", (n["tx_id"],))


def open_items(c, login: str) -> list:
    """Was diese Person noch erklären muss, das Älteste zuerst."""
    return c.execute("SELECT * FROM notices WHERE login=? AND status='check' ORDER BY at DESC, id DESC LIMIT 10", (login,)).fetchall()[::-1]


def question(c, login: str) -> dict:
    """Die erste Frage im Chat, wenn jemand auf «Was war das?» tippt. Vom Code, damit sie sofort da ist und die Beträge stimmen."""
    items = open_items(c, login)
    if not items:
        return {"count": 0, "ids": [], "text": "Es ist keine Zahlung mehr offen, alles ist zugeordnet. 👍"}
    lines = []
    for i, n in enumerate(items, 1):
        amount = f"CHF {n['amount_rp'] / 100:,.2f}".replace(",", "'") if n["amount_rp"] else "Betrag in Franken unklar"
        guess = n["description"].split(";")[0]
        lines.append(f"{i}. **{amount}** · {n['title'] or NAMES[n['app']]} am {n['at'][8:10]}.{n['at'][5:7]}. um {n['at'][11:16]}"
                     + (f" · {guess}?" if guess else "") + (f" ({n['reason']})" if n["reason"] and not n["reason"].startswith("Empfänger") else ""))
    ask = "Hast du das wirklich zweimal bezahlt, oder wurde es nur doppelt gemeldet?" if all(AGAIN in n["reason"] for n in items) else "Was war diese Zahlung?" if len(items) == 1 else f"Was waren diese {len(items)} Zahlungen?"
    where = "" if all(n["account"] for n in items) else "\nUnd von welchem Konto ging es weg? Das frage ich nur einmal."
    return {"count": len(items), "ids": [n["id"] for n in items], "text": f"{ask}\n" + "\n".join(lines) + where}


def reopen(c, nid: int, amount_rp, reason: str):
    """Zurück auf «Bitte prüfen», wenn die Zuordnung im Chat zurückgenommen wird."""
    n = _get(c, nid)
    _move(c, n, -1)
    c.execute("UPDATE notices SET status='check', reason=?, amount_rp=?, tx_id=NULL WHERE id=?", (reason, amount_rp, nid))
    if n["tx_id"]:
        c.execute("DELETE FROM transactions WHERE id=? AND import_id IS NULL", (n["tx_id"],))


def tx_deleted(c, tid: int):
    if n := c.execute("SELECT id FROM notices WHERE tx_id=? AND status='booked'", (tid,)).fetchone():
        drop(c, n["id"])


def _known(c, day: str, signed: int) -> str:
    """Steht die Zahlung schon da, von Hand eingetragen oder aus einem früheren Import (Handy war lange offline)?"""
    d = date.fromisoformat(day)
    for t in c.execute("SELECT t.date, t.import_id FROM transactions t WHERE t.amount_rp=? AND t.kind<>'payment' AND t.date BETWEEN ? AND ? "
                       "AND NOT EXISTS (SELECT 1 FROM notices n WHERE n.tx_id=t.id)",
                       (signed, (d - timedelta(days=3)).isoformat(), (d + timedelta(days=3)).isoformat())):
        if t["import_id"]:
            if c.execute("SELECT 1 FROM transactions WHERE import_id=? AND date>=? LIMIT 1", (t["import_id"], day)).fetchone():
                return "Vielleicht schon importiert"
        elif abs((date.fromisoformat(t["date"]) - d).days) <= 1:
            return "Vielleicht schon von Hand eingetragen"
    return ""


def _again(c, nid: int, stamp: str) -> str:
    """Wortgleiche Meldung vor Kurzem schon gebucht: nochmals gemeldet oder wirklich zweimal bezahlt? Das weiss nur der Mensch."""
    old = c.execute("SELECT o.at FROM notices o JOIN notices n ON n.id=? WHERE o.id<>n.id AND o.login=n.login AND o.app=n.app AND o.title=n.title AND o.text=n.text "
                    "AND o.status IN ('booked','done') AND ABS(julianday(o.at)-julianday(?))*24<=? ORDER BY o.at DESC LIMIT 1", (nid, stamp, AGAIN_HOURS)).fetchone()
    return f"Um {old['at'][11:16]} schon gebucht, {AGAIN}" if old else ""


def _fixed(c, day: str, amount_rp: int):
    """Die UBS nennt bei Kontobelastungen keinen Empfänger: welcher fällige, noch unbezahlte Posten hat genau diesen Betrag?"""
    month = day[:7]
    for ahead in (0, 1):   # Rechnungen des nächsten Monats werden oft schon jetzt bezahlt, siehe budget.prepaid
        for item in budget.recurring(c):
            needle = item["match_text"].strip()
            monthly = item["interval"] == "monthly"
            if item["kind"] != "expense" or item["amount_rp"] != amount_rp or not needle or (ahead and monthly) or not budget.is_due(item, budget.add_months(month, ahead)):
                continue
            since = month if monthly else budget.add_months(month, ahead - 1)
            if not c.execute("SELECT 1 FROM transactions WHERE amount_rp=? AND kind<>'payment' AND date>=? AND instr(lower(description), lower(?))>0 LIMIT 1",
                             (amount_rp, since, needle)).fetchone():
                return item
    return None


def receive(c, login: str, key: str, app: str, title: str, text: str, at: datetime) -> bool:
    """Nimmt eine Meldung auf. False, wenn sie schon da ist (das Handy schickt nach einem Abbruch nochmals)."""
    stamp = at.isoformat(timespec="seconds")
    span = lambda **kw: ((at - timedelta(**kw)).isoformat(timespec="seconds"), (at + timedelta(**kw)).isoformat(timespec="seconds"))
    if c.execute("SELECT 1 FROM notices WHERE login=? AND key=?", (login, key)).fetchone():
        return False
    r = read(app, title, text)
    # Kontobelastung ohne Empfänger. Zwei gleich hohe Zahlungen im selben Lauf können denselben Text haben, darum nie still verwerfen.
    debit = app == "ubs" and r["status"] == "check" and r["kind"] == "purchase" and r["amount_rp"] and not r["card"] and not r["description"] and bool(OUTFLOW.search(f"{title}\n{text}"))
    repeat = c.execute("SELECT 1 FROM notices WHERE login=? AND app=? AND title=? AND text=? AND at BETWEEN ? AND ?",
                       (login, app, title, text, *span(seconds=REPEAT_SECONDS))).fetchone()
    if repeat and not debit:
        return False
    item = _fixed(c, stamp[:10], r["amount_rp"]) if debit else None
    if item:
        # Name für den Menschen, Erkennungstext, damit der Posten nicht doppelt zählt.
        r["description"] = f"{item['name']}; {item['match_text'].strip()}"
        if r["amount_rp"] % 1000:
            r.update(status="booked", reason="")
        else:   # runde Beträge können auch ein Bargeldbezug sein
            r["reason"] = "Betrag passt zu diesem Posten, bitte bestätigen"
    elif debit:
        r["reason"] = "Zweimal dieselbe Meldung, vielleicht zwei Zahlungen" if repeat else "Empfänger steht nicht in der Meldung"
    # Erwarteter Eingang (Lohn, Sold): die Meldung nennt den Erkennungstext selten, der genaue Betrag reicht.
    income = budget.expected_income(c, stamp[:10], r["amount_rp"], r["description"], by_amount=True) \
        if app == "ubs" and r["status"] == "check" and r["kind"] == "credit" and r["amount_rp"] else None
    if income:
        r.update(kind="income", description=f"{income['name']}; {income['match_text'].strip()}", reason="Betrag passt zu dieser Einnahme, bitte bestätigen")
    inflow = int(r["kind"] in ("credit", "income") or (r["kind"] == "transfer" and bool(INFLOW.search(f"{title}\n{text}"))))
    acc = c.execute("SELECT account FROM notice_accounts WHERE login=? AND app=? AND card=?", (login, app, r["card"])).fetchone()
    if not acc and r["card"] and (acc := c.execute("SELECT account FROM notice_accounts WHERE login=? AND card=? AND account<>'' LIMIT 1", (login, r["card"])).fetchone()):
        c.execute("INSERT OR REPLACE INTO notice_accounts VALUES (?,?,?,?)", (login, app, r["card"], acc["account"]))   # dieselbe Karte, über eine andere App schon zugeordnet
    if income and acc and acc["account"]:   # ohne Konto fiele die Einnahme aus dem Saldo, ohne dass ein Stand steigt
        r.update(status="booked", reason="")
    nid = c.execute("INSERT INTO notices(login,key,app,title,text,at,card,account,status,reason,amount_rp,description,kind,inflow) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (login, key, app, title, text, stamp, r["card"], acc["account"] if acc else "", r["status"], r["reason"], r["amount_rp"], r["description"], r["kind"], inflow)).lastrowid
    if r["status"] == "dismissed" or not r["amount_rp"]:
        return True
    # Dieselbe Zahlung meldet oft auch die Bank. Pro App höchstens einmal zusammenlegen.
    twin = c.execute("SELECT * FROM notices n WHERE login=? AND app<>? AND amount_rp=? AND inflow=? AND status IN ('booked','check') AND at BETWEEN ? AND ? "
                     "AND NOT EXISTS (SELECT 1 FROM notices m WHERE m.merged_into=n.id AND m.app=?) ORDER BY ABS(julianday(at)-julianday(?)) LIMIT 1",
                     (login, app, r["amount_rp"], inflow, *span(minutes=SAME_MINUTES), app, stamp)).fetchone()
    if twin and (twin["status"] == "booked" or r["status"] == "check"):
        c.execute("UPDATE notices SET status='merged', merged_into=? WHERE id=?", (twin["id"], nid))
        if acc and not twin["account"]:
            _assign(c, twin["id"], acc["account"], late=False)
        return True
    if twin:
        c.execute("UPDATE notices SET status='merged', merged_into=? WHERE id=?", (nid, twin["id"]))
        if twin["account"] and not acc:
            c.execute("UPDATE notices SET account=? WHERE id=?", (twin["account"], nid))
    if r["status"] == "booked":
        if why := (not item and _again(c, nid, stamp)) or _known(c, stamp[:10], -r["amount_rp"] if inflow else r["amount_rp"]):
            c.execute("UPDATE notices SET status='check', reason=? WHERE id=?", (why, nid))
        else:
            book(c, nid, r["amount_rp"], r["description"], r["kind"], item["category_id"] if item else None)
    return True


def _assign(c, nid: int, account: str, late=True):
    _move(c, _get(c, nid), -1)
    c.execute("UPDATE notices SET account=? WHERE id=?", (account, nid))
    n = _get(c, nid)
    if n["status"] == "booked":
        _move(c, n, 1, late)


def set_account(c, login: str, app: str, card: str, account: str):
    """Ordnet App und Kartenende einem Konto zu, auch für die noch vorläufigen Zahlungen."""
    c.execute("INSERT OR REPLACE INTO notice_accounts VALUES (?,?,?,?)", (login, app, card, account))
    for n in c.execute("SELECT id FROM notices WHERE login=? AND app=? AND card=? AND status IN ('booked','check') AND account<>?",
                       (login, app, card, account)).fetchall():
        _assign(c, n["id"], account)


def _fits(c, n, source: str, account: str, accounts: dict) -> bool:
    """Bankkonten heissen beim Import nicht immer gleich wie beim Kontostand, darum zählt dort nur die Art."""
    acc = accounts.get(n["account"].casefold())
    if not n["account"] or not acc:
        return True
    return acc["kind"] == source and (source == "bank" or not account or account.casefold() == n["account"].casefold())


def matches(c, rows: list, source: str, account: str) -> dict:
    """Welche Importzeile ersetzt welche vorläufige Buchung? Jede höchstens einmal, ähnlicher Name und nächster Tag zuerst."""
    accounts, pairs = _accounts(c), []
    open_ = [n for n in c.execute("SELECT n.*, t.amount_rp AS signed, t.date, t.merchant_key FROM notices n JOIN transactions t ON t.id=n.tx_id "
                                  "WHERE n.status='booked' AND t.import_id IS NULL").fetchall() if _fits(c, n, source, account.strip(), accounts)]
    for i, r in enumerate(rows):
        for n in open_:
            days = abs((r.date - date.fromisoformat(n["date"])).days)
            if r.kind != "payment" and r.amount_rp == n["signed"] and days <= MATCH_DAYS:
                pairs.append((not set(parsing.merchant_key(r.description).split()) & set(n["merchant_key"].split()), days, i, n["id"], n["tx_id"]))
    out, used = {}, set()
    for _, _, i, nid, tx in sorted(pairs):
        if i not in out and nid not in used:
            out[i] = (nid, tx)
            used.add(nid)
    return out


def overview(c) -> dict:
    items = []
    covered = [dict(r) for r in c.execute("SELECT i.source, i.account, MAX(t.date) AS until FROM imports i JOIN transactions t ON t.import_id=i.id GROUP BY i.source, i.account")]
    accounts = _accounts(c)
    for n in c.execute("SELECT n.*, t.description AS tx_description, t.category_id, t.kind AS tx_kind, t.amount_rp AS tx_rp, "
                       "(SELECT group_concat(m.app) FROM notices m WHERE m.merged_into=n.id) AS also "
                       "FROM notices n LEFT JOIN transactions t ON t.id=n.tx_id WHERE n.status<>'merged' ORDER BY n.at DESC, n.id DESC LIMIT 300"):
        acc = accounts.get(n["account"].casefold())
        # Der Auszug reicht schon eine Woche weiter, die Zahlung kam aber nicht: anderer Betrag oder nie belastet.
        late = (date.fromisoformat(n["at"][:10]) + timedelta(days=MATCH_DAYS)).isoformat()
        missing = n["status"] == "booked" and acc is not None and any(
            x["until"] >= late and _fits(c, n, x["source"], x["account"].strip(), accounts) for x in covered)
        items.append({k: n[k] for k in ("id", "app", "title", "text", "at", "card", "account", "status", "reason", "amount_rp", "description", "kind", "inflow",
                                        "tx_id", "tx_description", "category_id", "tx_kind", "tx_rp", "login")} | {"also": (n["also"] or "").split(",") if n["also"] else [], "missing": missing})
    sources = [dict(r) for r in c.execute(
        "SELECT n.login, n.app, n.card, COUNT(*) AS count, COALESCE((SELECT account FROM notice_accounts a WHERE a.login=n.login AND a.app=n.app AND a.card=n.card),'') AS account "
        "FROM notices n WHERE n.status<>'dismissed' GROUP BY n.login, n.app, n.card ORDER BY n.login, n.app, n.card")]
    return {"items": items, "sources": sources, "accounts": [{"name": a["name"], "kind": a["kind"]} for a in accounts.values()]}
