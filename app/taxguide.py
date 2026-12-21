"""Ausfüllhilfe: was letztes Jahr in der Steuererklärung stand und was dieses Jahr voraussichtlich hineinkommt. Dazu der Hausunterhalt aus den Buchungen."""
import re
from datetime import date

from . import budget, etax, receipts, taxcalc

HOUSE_CATEGORIES = ("Wohnen & Haus", "Garten & Heimwerken")
HOUSE_INSURANCE = re.compile(r"gebäudeversicherung", re.I)
MIN_RP = 2_000   # kleinere Einkäufe im Baumarkt lohnen das Durchsehen nicht


# ---------- Hausunterhalt ----------

def already(tx, last: dict | None) -> bool:
    """Stand dieselbe Rechnung schon in der letzten Erklärung? Dort zählte das Rechnungsdatum, bezahlt wurde manchmal erst im neuen Jahr."""
    word = tx["description"].split()[0].casefold()
    return bool(last) and tx["date"][5:7] <= "03" and any(
        word in x["name"].casefold() and abs(x["amount"] * 100 - tx["amount_rp"]) <= 100 for x in last["upkeep"])


def upkeep(con, year: int, last: dict | None) -> dict:
    fixed = [i for i in budget.recurring(con) if i["kind"] == "expense"]
    by_tx, unpaid = receipts.matched(con, year)
    out = []
    for t in con.execute("""SELECT t.id, t.date, t.description, t.amount_rp, c.name AS category, u.counts, u.deduct_rp FROM transactions t
                            LEFT JOIN categories c ON c.id=t.category_id LEFT JOIN upkeep u ON u.tx_id=t.id
                            WHERE substr(t.date,1,4)=? AND t.kind IN ('purchase','credit') ORDER BY t.amount_rp DESC""", (str(year),)):
        r = by_tx.get(t["id"])
        if t["counts"] is None and not r:
            f = budget.matching_fixed(t, fixed)
            insurance = HOUSE_INSURANCE.search(f["name"] if f else t["description"])
            if not insurance and (f or t["category"] not in HOUSE_CATEGORIES or abs(t["amount_rp"]) < MIN_RP):
                continue
        out.append({"id": t["id"], "date": t["date"], "name": t["description"].split(";")[0], "amount_rp": t["amount_rp"],
                    "counts": None if t["counts"] is None else bool(t["counts"]), "already": already(t, last), "deduct_rp": t["amount_rp"] if t["deduct_rp"] is None else t["deduct_rp"],
                    "receipt": r and {**r, "deduct_rp": receipts.deductible(r["items"], t["amount_rp"])}})
    return {"year": year, "items": out, "unpaid": unpaid, **receipts.state, "counted_rp": sum(x["deduct_rp"] for x in out if x["counts"]),
            "open_rp": sum(x["receipt"]["deduct_rp"] if x["receipt"] else x["amount_rp"] for x in out if x["counts"] is None)}


# ---------- Ausfüllhilfe ----------

# Pro Schritt: was man in eTax macht, und welche Dokumente es braucht (Dokument, woher, wann).
INSURERS = ('visana services', 'css kranken', 'css versicherung', 'helsana', 'swica', 'concordia', 'sanitas', 'assura-basis', 'sympany', 'kpt kranken', 'atupri', 'ökk')   # Suchtext auf dem Konto
STEPS = {
    "start": ("Steuererklärung des Vorjahres in eTax Luzern übernehmen. Dann sind Adresse, Konten, Schulden und Haus schon da, und es müssen nur die Zahlen nachgeführt werden.",
              [("Brief zur Steuererklärung", "Dienststelle Steuern Luzern, per Post. Enthält die Zugangsdaten und die Frist", "Januar bis Februar"),
               ("eTax-Datei des Vorjahres", "Liegt im Family Tool, sonst in eTax exportieren", "schon da")]),
    "kinder": ("Kinder prüfen und neue erfassen. Davon hängen Kinderabzug, Eigenbetreuung und Versicherungsabzug ab.",
               [("Rechnungen von Kita oder Tagesfamilie", "Nur falls ihr Betreuung bezahlt habt: Jahresbestätigung verlangen", "Januar")]),
    "lohn": ("Pro Arbeitgeber eine Zeile: Firma, von, bis, Pensum und Nettolohn aus Ziffer 11. Stellenwechsel gibt zwei Zeilen.",
             [("Lohnausweis von jedem Arbeitgeber", "Kommt vom Personalbüro, oft im Mitarbeiterportal", "Januar"),
              ("Lohnausweis der Gemeinde", "Nur falls ihr einen Sold bekommt, z. B. Feuerwehr", "Januar"),
              ("Abrechnung Erwerbsersatz", "Nur falls Mutterschaft, Militär oder Taggeld direkt an euch bezahlt wurde und nicht über den Lohn lief", "Januar")]),
    "beruf": ("Arbeitstage, Kilometer und auswärtige Essen eintragen, für Weg und Essen gleich viele Tage. Die Pauschale für übrige Berufskosten rechnet eTax.",
              [("Arbeitstage vor Ort", "Aus dem Kalender zählen: ohne Ferien, Feiertage, Homeoffice, Krankheit und Mutterschaft", "Januar"),
               ("Rechnungen für Weiterbildung", "Nur falls selber bezahlt", "laufend ablegen")]),
    "schulden": ("Für jede Schuld den Stand am 31.12. und die bezahlten Zinsen eintragen. Rückzahlungen sind kein Abzug.",
                 [("Zins- und Saldoverzeichnis der Bank", "E-Banking oder per Post. Enthält die Hypotheken", "Anfang Januar"),
                  ("Stand der privaten Darlehen", "Rechnet das Family Tool, kurz mit den Gläubigern abgleichen", "Januar")]),
    "vorsorge": ("Einzahlungen pro Person eintragen.", [("Bescheinigung Säule 3a pro Police und Konto", "Von Versicherung oder Bank, per Post oder im Kundenportal", "Januar")]),
    "kasse": ("Prämien eintragen, eTax begrenzt den Abzug selber. Krankheitskosten nur erfassen, wenn die selbst bezahlten über 5% des Nettoeinkommens liegen.",
              [("Steuernachweis für jede versicherte Person", "Krankenkasse, per Post oder in der App. Steht alles drin: Prämien und eigener Kostenanteil", "Mitte Januar"),
               ("Rechnungen, die die Kasse nicht kennt", "Zahnarzt, Brille, Therapien ohne Kassenbeitrag", "laufend ablegen")]),
    "haus": ("Eigenmietwert kontrollieren. Beim Unterhalt die effektiven Kosten wählen und jede Rechnung mit Datum, Firma und Betrag eintragen, ausser die Pauschale ist höher. Massgebend ist das Rechnungsdatum, so wie letztes Jahr.",
             [("Rechnungen und Quittungen zum Unterhalt", "Paperless, Liste und Einordnung nach Katalog siehe «Hausunterhalt» oben. Auch Rechnungen vom Dezember, die erst im Januar bezahlt werden", "laufend ablegen"),
              ("Rechnungen der Gebäudeversicherungen", "Gebäudeversicherung Luzern und eure Versicherung", "unter dem Jahr"),
              ("Abrechnung Förderbeitrag", "Kanton Luzern, nur im Jahr der Auszahlung", "nach Abschluss der Arbeiten")]),
    "konten": ("Für jedes Konto den Saldo am 31.12. und den Bruttozins eintragen. Neue Konten erfassen, aufgelöste mit Datum abschliessen.",
               [("Bescheinigung für jedes Konto", "Im E-Banking unter Dokumente", "Anfang Januar"),
                ("Krypto-Auszug per 31.12.", "Nur falls vorhanden: bei der Börse herunterladen", "Anfang Januar")]),
    "spenden": ("Spenden zählen ab zusammen 100 Franken im Jahr, an gemeinnützige Organisationen in der Schweiz.", [("Spendenbestätigungen", "Per Post oder Mail von der Organisation", "Januar bis Februar")]),
    "ende": ("Berechnung in eTax mit dem Steuerrechner vergleichen. Bei grossen Abweichungen die Zeilen oben nochmals durchgehen. Belege anhängen, einreichen, Quittung in Paperless ablegen.",
             [("eTax-Export der fertigen Erklärung", "In eTax exportieren und hier hochladen. Danach gilt der Guide für das nächste Jahr", "nach dem Einreichen"),
              ("Veranlagung und Schlussrechnung", "Kommt vom Steueramt. Mit der Erklärung vergleichen, Einsprache geht nur 30 Tage", "Sommer bis Herbst")]),
}


def ended(title: str, last: dict) -> bool:
    """Lohnausweis einer Stelle, die schon im Vorjahr aufgehört hat: den gibt es nicht mehr."""
    return any(w["to"] and not w["to"].startswith("31.12.") and title.casefold().startswith(re.split(r"\W", w["name"])[0].casefold()) for w in last["wages"])


def debt_now(con, year: int, debt: dict, items: list[dict], today: date) -> int:
    """Schuld am 31.12.: Stand des Vorjahres minus Raten (gebucht, der Rest des Jahres nach Plan)."""
    words = [w.casefold() for w in re.findall(r"\w+", debt["name"])[:2]]
    mine = lambda text: len(words) == 2 and all(w in text.casefold() for w in words) and re.search(r"darlehen|haus", text, re.I)
    paid = [t for t in con.execute("SELECT date, description, amount_rp FROM transactions WHERE substr(date,1,4)=? AND amount_rp>0", (str(year),)) if mine(t["description"])]
    left = debt["amount"] - sum(t["amount_rp"] for t in paid) // 100
    months = {t["date"][:7] for t in paid}
    for i in items:
        if i["kind"] == "expense" and mine(i["name"]) and i["interval"] == "monthly":
            for m in range(1, 13):
                month = f"{year}-{m:02d}"
                if month >= f"{today:%Y-%m}" and month not in months and budget.is_due(i, month):
                    left -= i["amount_rp"] // 100
    return max(0, left)


def view(con, year: int, today: date, docs: dict | None) -> dict | None:
    """docs = tax.overview für das Jahr, None wenn Paperless nicht erreichbar ist."""
    last = etax.declared(year - 1)
    calc = taxcalc.estimate(con, year)
    if not last or not calc:
        return None
    hints, inp, items = etax.hints(year - 1), calc["inputs"], budget.recurring(con)
    line = {x["name"]: x for x in calc["lines"]}
    paper = {s["key"]: s for s in (docs or {}).get("sections", [])}
    ticked = {r["key"] for r in con.execute("SELECT key FROM tax_done WHERE year=?", (year,))}
    sections = []

    def add(key, name, doc_key, rows):
        s = paper.get(doc_key, {"docs": [], "missing": []})
        s = {"docs": s["docs"], "missing": [d for d in s["missing"] if doc_key != "lohn" or not ended(d["title"], last)]}
        todo, need = STEPS[key]
        sections.append({"key": key, "name": name, "rows": [{"key": k, "name": n, "last": a, "now": b, "note": hints.get(k, note)} for k, n, a, b, note in rows],
                         "todo": todo, "need": [{"name": a, "where": b, "when": c} for a, b, c in need], "done": key in ticked,
                         "have": [{"title": d["title"], "url": d["url"]} for d in s["docs"]], "missing": [{"title": d["title"], "url": d["url"]} for d in s["missing"]], "has_docs": doc_key is not None and docs is not None})

    add("start", "Vorbereiten", None, [])
    add("kinder", "Kinder", None, [("kinder", "Kinder am 31.12.", len(last["children"]), inp["kids"], "Neues Kind mit Geburtsdatum und AHV-Nummer erfassen" if inp["kids"] > len(last["children"]) else "")])
    wages = []
    for p in last["people"]:
        mine = [w for w in last["wages"] if w["person"] == p and not w["side"]]
        wages.append((f"lohn_{p.lower()}", f"Lohn {p}", sum(w["amount"] for w in mine), (line.get(f"Lohn {p}") or {}).get("lu"),
                      f"{year - 1}: " + ", ".join(f"{w['name']} {w['amount']}" for w in mine) + ". Massgebend ist Ziffer 11 im Lohnausweis."))
    side = [w for w in last["wages"] if w["side"]]
    if side:
        wages.append(("nebenerwerb", "Nebenerwerb", sum(w["amount"] for w in side), None, f"{year - 1}: " + ", ".join(w["name"] for w in side) + ". Betrag laut Lohnausweis."))
    add("lohn", "Löhne", "lohn", wages)

    job = []
    for p in last["people"]:
        j, short = last["jobs"].get(p), p.lower()
        if not j:
            continue
        travel = "; ".join(f"{t['days']} Tage, {t['km_way']:g} km pro Weg" for t in j["travel"])
        meals = "; ".join(f"{m['days']} Tage" for m in j["meals"])
        job.append((f"beruf_{short}", f"Berufskosten {p}", j["lu"], -((line.get(f"Berufskosten {p}") or {}).get("lu") or 0), f"{year - 1} Arbeitsweg: {travel or 'keiner'}. Auswärts essen: {meals or 'nie'}."))
    add("beruf", "Berufskosten", None, job)

    add("schulden", "Schulden und Zinsen", "schulden", [("zinsen", "Schuldzinsen", sum(d["interest"] for d in last["debts"]), inp["interest"], "Laut Zinsverzeichnis der Bank")]
        + [(f"schuld_{n}", d["name"].split(",")[0], d["amount"], debt_now(con, year, d, items, today), "Schuld am 31.12.") for n, d in enumerate(last["debts"])])
    add("vorsorge", "Säule 3a", "vorsorge", [(f"3a_{p.lower()}", f"Säule 3a {p}", last["pillar"].get(p, 0), inp.get(f"pillar_{n}"), "Nur was bis 31.12. einbezahlt ist") for n, p in enumerate(last["people"], 1)])

    premiums = con.execute("""SELECT COALESCE(SUM(amount_rp),0) FROM transactions WHERE substr(date,1,4)=? AND kind IN ('purchase','credit')
                              AND (""" + " OR ".join(f"description LIKE '%{k}%'" for k in INSURERS) + ")""", (str(year),)).fetchone()[0] // 100
    add("kasse", "Krankenkasse", "kasse", [("praemien", "Prämien", last["premiums"], premiums or None,
        f"Alle Zahlungen an die Krankenkasse laut Konto, auch Selbstbehalte. Abziehbar sind höchstens {-(line.get('Versicherungen & Sparzinsen') or {'lu': 0})['lu']} (Kanton)"),
        ("krankheit", "Selbst bezahlte Krankheitskosten", None, None, "Lohnt sich erst über 5% des Nettoeinkommens. Die Zahlen stehen im Steuernachweis der Krankenkasse.")])

    up = upkeep(con, year, last)
    add("haus", "Haus", "haus", [("eigenmietwert", "Eigenmietwert", sum(h["rental"] for h in last["houses"]), inp["rental"], "Laut Schätzung des Kantons"),
                                 ("unterhalt", "Unterhalt", sum(h["upkeep"] for h in last["houses"]), -((line.get("Unterhalt Haus") or {}).get("lu") or 0),
                                  f"Ohne die offenen Zahlungen von {up['open_rp'] // 100}, siehe Hausunterhalt")])
    add("konten", "Konten und Wertschriften am 31.12.", "bank", [(f"konto_{n}", " · ".join(x for x in (a["name"], a["owner"], a["number"][-6:]) if x), a["amount"], None, "") for n, a in enumerate(last["accounts"])])
    gifts = [i for i in items if i["kind"] == "expense" and "spende" in i["name"].casefold()]
    # Gleiche Organisation, aber andere Referenz (freie Spende neben dem Dauerauftrag) soll auch zählen.
    paid = con.execute("SELECT date, description, amount_rp FROM transactions WHERE kind='purchase'").fetchall()
    payees = {t["description"].split(";")[0] for t in paid if budget.matching_fixed(t, gifts)}
    given = sum(t["amount_rp"] for t in paid if t["date"][:4] == str(year) and t["description"].split(";")[0] in payees) // 100
    add("spenden", "Spenden", None, [("spenden", "Spenden", None, given or None, "Erkannt werden nur Organisationen, die als Spende bei den Fixkosten stehen")])
    add("ende", "Prüfen und einreichen", None, [])
    return {"year": year, "sections": sections, "paperless": docs is not None}
