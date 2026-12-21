"""Hausbelege aus Paperless nach dem Luzerner Abgrenzungskatalog einordnen. Das Modell liest und ordnet zu, Anteile und Abzug rechnet der Code."""
import json
import logging
import re
import threading
from datetime import date
from fractions import Fraction
from pathlib import Path

from . import contracts, db, etax, llm, parsing, tax

log = logging.getLogger("family")
KINDS = {"": "abziehbar", "W": "Anlagekosten, nicht abziehbar", "L": "Lebenshaltung, nicht abziehbar"}
NONE = "keine"
TITLE = re.compile(r"rechnung|quittung|beleg|prämie", re.I)
TAGS = tax.HOUSE | {"fassade", "isolation", "heimwerker", "sanitär", "storen", "rolladen", "kaminfeger", "montage", "gebäudeversicherung", "bodenbelag",
                    "badsanierung", "elektroinstallation", "fenster", "zimmerei", "sanierung", "klimaanlage", "waschmaschine", "trockner", "steckdose", "metallbau"}
NOT_TAGS = {"ersetzt", "duplikat-verdacht", "fahrzeug", "gesundheit", "lebensversicherung", "tier", "it"}
VAT = Fraction(1081, 1000)


def _catalog() -> list[dict]:
    out, section, name = [], "", ""
    for line in (Path(__file__).parent / "unterhalt_lu.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("= "):
            section, name = (x.strip() for x in line[2:].split("|"))
        elif line and not line.startswith("#"):
            letter, share, energy, rest, text = line.split("|")
            out.append({"code": f"{section} {letter}", "section": section, "group": name, "text": text, "share": None if share == "teils" else share,
                        "energy": energy or None, "rest": rest})
    return out


CATALOG = _catalog()
BY_CODE = {c["code"]: c for c in CATALOG}


def share(code: str) -> Fraction:
    """Abziehbarer Anteil. «teils» zählt erst, wenn jemand die Position genauer zuordnet."""
    c = BY_CODE.get(code)
    return Fraction(c["share"]) if c and c["share"] else Fraction(0)


# ---------- Lesen ----------

SCHEMA = {"type": "object", "required": ["what", "total", "items"], "properties": {
    "what": {"type": "string"}, "total": {"type": ["number", "null"]},
    "items": {"type": "array", "maxItems": 12, "items": {"type": "object", "required": ["text", "amount", "why", "code", "question"], "properties": {
        "text": {"type": "string"}, "amount": {"type": "number"}, "why": {"type": "string"},
        "code": {"type": "string", "enum": [*BY_CODE, NONE]}, "question": {"type": ["string", "null"]}}}}}}


def prompt() -> str:
    lines, section = [], ""
    for c in CATALOG:
        if c["section"] != section:
            section = c["section"]
            lines.append(f"\n{c['group']}")
        lines.append(f"[{c['code']}] {c['text']} -> " + ("Anteil offen" if c["share"] is None else "nicht abziehbar" if c["share"] == "0" else f"{c['share']} abziehbar"))
    return f"""Du liest eine Rechnung oder Quittung zu einem bestehenden, selbst bewohnten Einfamilienhaus im Kanton Luzern und ordnest sie dem Abgrenzungskatalog für den Liegenschaftsunterhalt zu.
- what: was gekauft oder gemacht wurde, höchstens 8 Wörter.
- total: der bezahlte Endbetrag in CHF inklusive Mehrwertsteuer.
- items: Positionen, die zum gleichen Zweck gehören, zusammenfassen. Nur trennen, was im Katalog unter verschiedene Einträge fällt. Die Beträge zusammen ergeben das Total, mit oder ohne Mehrwertsteuer. Rabatte abziehen.
  - text: kurz auf Deutsch, worum es geht. amount: Betrag in CHF. why: ein kurzer Satz, warum dieser Eintrag passt.
  - code: der passende Eintrag, genau wie in der eckigen Klammer. Material zählt gleich wie die Arbeit, für die es gebraucht wird. Werkzeug, Maschinen, Arbeitskleidung und Putzmittel sind 6.10.4 h. Baumaterial (Mörtel, Holz, Platten, Dämmung, Rohre, Ventile, Kabel, Schrauben) ist nie 6.10.4 h: der wahrscheinlichsten Arbeit am Haus zuordnen und fragen. Sanitärmaterial ohne Zweckangabe: 6.5.2 c. Heizungsmaterial ohne Zweckangabe: 6.6.1 a. Entsorgung von Bauabfall und Altholz: 6.9.4 c.
  - Ist unklar, ob neu oder Ersatz, den Eintrag für Reparatur oder Ersatz nehmen und fragen. «Neu» als Bestell- oder Kommissionsnummer sagt darüber nichts. Was nichts mit dem Gebäude oder Garten zu tun hat (Lebensmittel, Möbel, Deko, Kleider, Elektronik): {NONE}.
  - question: Sagt der Beleg nicht, ob etwas neu dazukam oder Bestehendes ersetzt oder repariert, oder wofür das Material ist, hier eine kurze Frage an die Hausbesitzer. Sonst null. Nie etwas annehmen, ohne zu fragen.

Katalog:{chr(10).join(lines)}"""


def read(text: str, title: str, hint: str = "") -> dict:
    """→ {what, total_rp, items, issue}. `issue` heisst: der Vorschlag stimmt vielleicht nicht, bitte am Beleg prüfen."""
    res = llm.ask_json(prompt(), (f"Zum Haus: {hint}\n\n" if hint else "") + f"Dokument «{title}»:\n{text[:12000]}", SCHEMA, 3000)
    rp = lambda v: round(Fraction(str(v)) * 100)
    items = [{"text": i["text"][:120], "amount_rp": rp(i["amount"]), "why": i["why"][:200], "code": i["code"] if i["code"] in BY_CODE else NONE,
              "question": (i["question"] or "")[:200]} for i in res["items"] if i["amount"]]
    for i in items:   # Bei Strom, Möbeln und Ähnlichem ändert keine Antwort etwas
        if i["code"] == NONE or i["code"].startswith("6.10.4") and i["code"] != "6.10.4 h":
            i["question"] = ""
    total = rp(res["total"]) if res["total"] else None
    issue, summed = "", sum(i["amount_rp"] for i in items)
    if not items:
        issue = "Keine Positionen erkannt"
    elif not total or total not in parsing.amounts_in(text):
        issue = "Betrag im Beleg nicht wiedergefunden"
    elif min(abs(summed - total), abs(summed * VAT - total)) > max(10, total * 0.02):
        issue = "Die Positionen ergeben nicht das Total"
    return {"what": res["what"][:120], "total_rp": total, "items": items, "issue": issue}


def candidates(year: int) -> list[dict]:
    """Rechnungen und Quittungen zum Haus. Das Steuerjahr kommt vom Tag «Steuern JJJJ», sonst vom Datum des Belegs."""
    tags = {t["id"]: t["name"] for t in contracts._get("tags", page_size=1000)["results"]}
    tagged = next((i for i, n in tags.items() if n == f"Steuern {year}"), None)
    found = {}
    for query in ({"created__year": year}, {"tags__id__all": tagged} if tagged else None):
        page = 1 if query else 0
        while page:
            data = contracts._get("documents", page=page, page_size=100, fields="id,title,created,tags", **query)
            found |= {d["id"]: d for d in data["results"]}
            page = page + 1 if data.get("next") else 0
    out = []
    for d in found.values():
        names = {tags[i].casefold() for i in d["tags"] if i in tags}
        years = {n[-4:] for n in names if re.fullmatch(r"steuern 20\d\d", n)}
        if TITLE.search(d["title"]) and names & TAGS and not names & NOT_TAGS and not tax.OFFICE.search(d["title"]) and (not years or str(year) in years):
            out.append({"id": d["id"], "title": d["title"], "date": d["created"][:10]})
    return sorted(out, key=lambda d: d["date"])


# ---------- Im Hintergrund ----------

_lock = threading.Lock()
state = {"reading": False, "error": ""}


def start() -> bool:
    with _lock:
        if state["reading"]:
            return False
        state.update(reading=True, error="")
        return True


def scan(year: int) -> None:
    """Neue Belege lesen. Gelesene bleiben gespeichert, damit Korrekturen von Hand nicht verloren gehen."""
    try:
        docs = candidates(year)
        with db.session() as c:
            known = {r["doc_id"] for r in c.execute("SELECT doc_id FROM receipts WHERE year=?", (year,))}
            c.executemany("DELETE FROM receipts WHERE doc_id=?", [(i,) for i in known - {d["id"] for d in docs}])
        hint = etax.hints(year - 1).get("projekte", "")
        for d in docs:
            if d["id"] in known:
                continue
            text = contracts._get(f"documents/{d['id']}").get("content") or ""
            if len(text.strip()) < 100:
                text = contracts.ocr(d["id"])
            r = read(text, d["title"], hint)
            with db.session() as c:
                c.execute("INSERT OR REPLACE INTO receipts(doc_id,year,date,title,total_rp,amounts,items,issue) VALUES (?,?,?,?,?,?,?,?)",
                          (d["id"], year, d["date"], d["title"], r["total_rp"], json.dumps(sorted({a for a in parsing.amounts_in(text) if a})),
                           json.dumps(r["items"], ensure_ascii=False), r["issue"]))
    except (tax.PaperlessError, llm.LLMError) as e:
        state["error"] = str(e)
    except Exception as e:  # noqa: BLE001 – sonst bliebe die Anzeige auf «wird gelesen» stehen
        log.exception("Belege lesen fehlgeschlagen")
        state["error"] = f"Belege lesen fehlgeschlagen ({type(e).__name__})."
    finally:
        state["reading"] = False


# ---------- Auswerten ----------

def deductible(items: list[dict], amount_rp: int) -> int:
    """Abzug vom bezahlten Betrag. Die Positionen liefern nur das Verhältnis, so spielen MWST und Skonto keine Rolle."""
    total = sum(i["amount_rp"] for i in items)
    if total <= 0:
        return 0
    return max(0, min(amount_rp, round(amount_rp * sum(i["amount_rp"] * share(i["code"]) for i in items) / total)))


def _item(i: dict) -> dict:
    c = BY_CODE.get(i["code"])
    if not c:
        return {**i, "label": "Kein Hausunterhalt", "share": "0", "energy": None, "kind": "nicht abziehbar"}
    return {**i, "label": f"{c['group']}: {c['text']}", "share": c["share"], "energy": c["energy"], "kind": KINDS[c["rest"] if c["share"] == "0" else ""]}


def matched(con, year: int) -> tuple[dict[int, dict], list[dict]]:
    """→ ({Buchung: Beleg}, Belege ohne Zahlung). Gleicher Betrag geht vor Skonto, dann zählt der kürzeste Abstand."""
    rows = [{"doc_id": r["doc_id"], "title": r["title"], "date": r["date"], "url": tax.link(r["doc_id"]), "total_rp": r["total_rp"], "issue": r["issue"],
             "items": [_item(i) for i in json.loads(r["items"])], "_amounts": set(json.loads(r["amounts"]))}
            for r in con.execute("SELECT * FROM receipts WHERE year=? ORDER BY date, doc_id", (year,))]
    txs = con.execute("SELECT id, date, description, amount_rp FROM transactions WHERE kind='purchase' AND amount_rp>0 AND date BETWEEN ? AND ?",
                      (f"{year}-01-01", f"{year}-12-31")).fetchall()
    pairs = []
    for n, r in enumerate(rows):
        word, total = r["title"].split()[0].casefold(), r["total_rp"] or 0
        for t in txs:
            days = (date.fromisoformat(t["date"]) - date.fromisoformat(r["date"])).days
            same = word in t["description"].casefold()
            if t["amount_rp"] == total and (abs(days) <= 5 or same and (-7 <= days <= 90 or total >= 10_000)):   # das Belegdatum in Paperless kann falsch sein, kleine Beträge wiederholen sich aber
                pairs.append((0, not same, abs(days), n, t["id"]))
            elif same and -7 <= days <= 90 and t["amount_rp"] in r["_amounts"] and total and total * 0.95 <= t["amount_rp"] < total:
                pairs.append((1, False, abs(days), n, t["id"]))
            elif same and r["issue"] and abs(days) <= 3 and t["amount_rp"] in r["_amounts"]:   # Total falsch gelesen, Betrag steht aber auf dem Beleg
                pairs.append((2, False, abs(days), n, t["id"]))
    by_tx, used = {}, set()
    for *_, n, tx in sorted(pairs):
        if n not in used and tx not in by_tx:
            used.add(n)
            by_tx[tx] = rows[n]
    for r in rows:
        r.pop("_amounts")
    return by_tx, [{**r, "deduct_rp": deductible(r["items"], r["total_rp"] or 0)} for n, r in enumerate(rows) if n not in used]
