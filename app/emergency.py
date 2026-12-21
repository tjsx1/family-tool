"""Notfall-Mappe: was die Familie braucht, wenn jemandem etwas passiert. Eigene Einträge plus Policen, Schulden und Konten aus dem Tool."""
from datetime import date
from typing import Literal

from fpdf import FPDF
from fpdf.enums import XPos, YPos
from fpdf.errors import FPDFException

from . import budget, household, tax

Section = Literal["kontakt", "gesundheit", "leistung", "ort", "wunsch"]
SECTIONS = {"kontakt": "Wichtige Kontakte", "gesundheit": "Gesundheit", "leistung": "Was im Ernstfall bezahlt wird", "ort": "Wo liegt was?", "wunsch": "Wünsche"}
NUMBERS = [("144", "Ambulanz"), ("117", "Polizei"), ("118", "Feuerwehr"), ("1414", "Rega"), ("145", "Vergiftung"), ("143", "Sorgentelefon")]
STEPS = [
    ("Unfall oder Spital", [
        "144 anrufen. Im Spital Krankenkassenkarte, Medikamente und Allergien angeben (siehe Gesundheit).",
        "Gibt es eine Patientenverfügung, dem Spital eine Kopie geben.",
        "Den Arbeitgeber informieren. Angestellte sind über ihn gegen Unfall versichert, er meldet den Unfall. Bei den Kindern läuft er über die Krankenkasse.",
        "Dauert es länger: Pensionskasse und Säule 3a fragen, ab wann Rente und Prämienbefreiung gelten. Die IV-Anmeldung soll spätestens nach 6 Monaten erfolgen.",
    ]),
    ("Todesfall: die ersten Tage", [
        "Zu Hause: Ärztin oder Arzt rufen, sie stellen die Todesbescheinigung aus. Bei Unfall oder unklarer Ursache die Polizei (117). Im Spital macht das Spital den ersten Schritt.",
        "Innert 2 Tagen dem Zivilstandsamt am Todesort melden. Mitnehmen: Todesbescheinigung, Ausweis, Familienbüchlein oder Familienausweis. Ein Bestattungsunternehmen hilft dabei.",
        "Angehörige und Arbeitgeber informieren.",
        "Mehrere Todesurkunden bestellen. Banken, Versicherungen und Pensionskasse wollen je eine.",
    ]),
    ("Todesfall: die ersten Wochen", [
        "Ein gefundenes Testament muss der zuständigen Behörde abgegeben werden, auch wenn es ungültig scheint. Die Gemeinde sagt, wohin.",
        "Banken melden. Konten und Vollmachten können gesperrt werden, darum früh klären, wovon die laufenden Rechnungen bezahlt werden.",
        "Lebensversicherungen, Säule 3a und Pensionskasse melden (siehe «Was im Ernstfall bezahlt wird»). Das Geld kommt nur auf Antrag.",
        "Witwen-, Witwer- und Waisenrente bei der AHV-Ausgleichskasse anmelden.",
        "Krankenkasse, Hypothekarbank, Leasing und übrige Versicherungen informieren.",
        "Wegen der Schulden rechnen: Ein Erbe lässt sich nur innert 3 Monaten ausschlagen. Im Zweifel vorher beraten lassen und nichts verkaufen.",
    ]),
]
# (Schlüssel, Bereich, Titel, warum, für wen); children = nur, wenn Kinder da sind
SLOTS = [
    ("testament", "ort", "Testament", "Wo liegt es? Gültig ist es nur ganz von Hand geschrieben, mit Datum und Unterschrift, oder beim Notar.", "adults"),
    ("vorsorgeauftrag", "ort", "Vorsorgeauftrag", "Regelt, wer entscheidet, wenn du es nicht mehr kannst. Ganz von Hand geschrieben oder beim Notar.", "adults"),
    ("patientenverfuegung", "ort", "Patientenverfügung", "Wo liegt sie? Schriftlich, mit Datum und Unterschrift.", "adults"),
    ("passwoerter", "ort", "Zugang zu den Passwörtern", "Nur aufschreiben, wo der Zugang liegt, zum Beispiel im Tresor. Nie das Passwort selbst.", "adults"),
    ("pensionskasse", "leistung", "Pensionskasse", "Welche Kasse, und was zahlt sie der Familie? Steht im Vorsorgeausweis.", "adults"),
    ("gesundheit", "gesundheit", "Allergien, Medikamente, Blutgruppe", "Gibt es nichts, schreib «keine». Das ist im Notfall auch eine Antwort.", "all"),
    ("kinder", "kontakt", "Wer schaut zu den Kindern?", "Wer springt sofort ein? Und wen wünscht ihr euch, falls den Eltern etwas passiert? Den Vormund bestimmt die KESB, euer Wunsch im Testament zählt.", "children"),
    ("hausarzt", "kontakt", "Hausarzt", "Name und Telefon.", "family"),
    ("kinderarzt", "kontakt", "Kinderarzt", "Name und Telefon.", "children"),
    ("arbeitgeber", "kontakt", "Arbeitgeber", "Wen anrufen, wenn du ausfällst?", "adults"),
    ("technik", "kontakt", "Wer hilft mit der Technik?", "Das Family Tool läuft auf einem Rechner zu Hause. Wer kann sie weiterführen oder die Daten herausholen?", "family"),
]
FIELDS = ("section", "slot", "person", "title", "text", "phone", "doc_id")


def slots() -> list[tuple]:
    """Die erwarteten Angaben mit den Personen dieses Haushalts."""
    h = household.get()
    whom = {"adults": household.adults(), "all": household.people() or household.adults(), "family": ("",), "children": ("",) if h["children"] else ()}
    return [(k, s, title, why, whom[kind]) for k, s, title, why, kind in SLOTS]


def slot_keys() -> set[str]:
    return {f"{k}:{p}" for k, _, _, _, people in slots() for p in people}


def folder(c, today: date) -> dict:
    items = [{**dict(r), "doc_url": tax.link(r["doc_id"]) if r["doc_id"] else None} for r in c.execute("SELECT * FROM emergency ORDER BY section, id")]
    filled = {i["slot"] for i in items}
    month = today.isoformat()[:7]
    names = {r["id"]: r["name"] for r in c.execute("SELECT id, name FROM categories")}
    running = [r for r in budget.recurring(c) if r["kind"] == "expense" and r["interval"] != "once" and not r["end_month"]]

    def row(r):
        return {"id": r["id"], "name": r["name"], "person": r["person"], "note": r["note"], "amount_rp": r["amount_rp"], "interval": r["interval"],
                "doc_url": tax.link(r["doc_id"]) if r["doc_id"] else None}
    loans = [{**row(r), "open_rp": budget.loan(c, r)["open_rp"]} for r in running if r["loan_rp"]]
    return {
        "numbers": [{"number": n, "name": t} for n, t in NUMBERS], "steps": [{"title": t, "steps": s} for t, s in STEPS], "items": items,
        "missing": [{"slot": f"{k}:{p}", "section": s, "person": p, "title": t, "why": why} for k, s, t, why, people in slots() for p in people if f"{k}:{p}" not in filled],
        "slots": len(slot_keys()),
        "insurances": [row(r) for r in running if names.get(r["category_id"]) == "Versicherungen"],
        "loans": loans, "leasing": [row(r) for r in running if "leasing" in r["name"].casefold()],
        "accounts": [dict(r) for r in c.execute("SELECT name, kind, amount_rp, as_of FROM balances ORDER BY kind, name")],
        "monthly_rp": round(sum(budget.monthly_share(r) for r in running if r["start_month"] <= month)),
    }


def money(rp: int) -> str:
    return f"{rp / 100:,.2f}".replace(",", "'")


def plain(s: str) -> str:
    """Die eingebaute PDF-Schrift kennt nur Latin-1."""
    for a, b in (("–", "-"), ("—", "-"), ("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'), ("„", '"'), ("…", "..."), ("€", "EUR"), ("•", "-")):
        s = s.replace(a, b)
    return s.encode("latin-1", "ignore").decode("latin-1")


EVERY = {"monthly": "pro Monat", "quarterly": "alle 3 Monate", "fourmonthly": "alle 4 Monate", "semiannual": "pro Halbjahr", "yearly": "pro Jahr"}


class Pdf(FPDF):
    stand = ""

    def footer(self):
        self.set_y(-14)
        self.set_font("Helvetica", size=8)
        self.set_text_color(90)
        self.cell(0, 8, plain(f"Notfall-Mappe, Stand {self.stand}, Seite {self.page_no()} von {{nb}}. Vertraulich."), align="C")

    def line_(self, text: str, size=10.0, bold=False, gap=1.0, grey=0):
        self.set_font("Helvetica", "B" if bold else "", size)
        self.set_text_color(grey)
        text = plain(text)
        try:
            self.multi_cell(0, size * 0.47, text, align="L", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        except FPDFException:  # ein einzelnes Wort breiter als die Seite
            self.multi_cell(0, size * 0.47, text, align="L", wrapmode="CHAR", new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        self.ln(gap)

    def head(self, text: str):
        if self.will_page_break(24):
            self.add_page()
        self.ln(3)
        self.line_(text, 14, True, 2)

    def entry(self, title: str, *lines: str):
        if self.will_page_break(14):
            self.add_page()
        self.line_(title, 10.5, True, 0.3)
        for x in lines:
            if x.strip():
                self.line_(x, gap=0.3, grey=50)
        self.ln(1.8)


def pdf(data: dict, today: date) -> bytes:
    p = Pdf(format="A4")
    p.stand = f"{today:%d.%m.%Y}"
    p.set_title("Notfall-Mappe")
    p.set_margins(18, 16, 18)
    p.set_auto_page_break(True, 18)
    p.add_page()
    p.line_("Notfall-Mappe der Familie", 20, True, 1)
    p.line_(f"Stand {p.stand}. Aus dem Family Tool, vertraulich aufbewahren.", grey=70, gap=3)
    p.line_("   ".join(f"{n['number']} {n['name']}" for n in data["numbers"]), 11, True, 2)
    for s in data["steps"]:
        p.head(s["title"])
        for i, x in enumerate(s["steps"], 1):
            p.line_(f"{i}. {x}", gap=1.2)
    for key, title in SECTIONS.items():
        rows = [i for i in data["items"] if i["section"] == key]
        if rows:
            p.head(title)
        for i in rows:
            p.entry(f"{i['title']} ({i['person']})" if i["person"] and i["person"] not in i["title"] else i["title"], f"Telefon {i['phone']}" if i["phone"] else "", i["text"])
    for key, title in (("insurances", "Versicherungen"), ("leasing", "Leasing")):
        if data[key]:
            p.head(title)
        for r in data[key]:
            p.entry(r["name"], f"CHF {money(r['amount_rp'])} {EVERY.get(r['interval'], '')}", r["note"])
    if data["loans"]:
        p.head("Schulden")
    for r in data["loans"]:
        p.entry(r["name"], f"Noch offen CHF {money(r['open_rp'])}, Zahlung CHF {money(r['amount_rp'])} {EVERY.get(r['interval'], '')}", r["note"])
    p.head("Konten und laufende Kosten")
    for a in data["accounts"]:
        p.line_(f"{a['name']}: CHF {money(a['amount_rp'])}{' offen' if a['kind'] == 'card' else ''} (Stand {date.fromisoformat(a['as_of']):%d.%m.%Y})", gap=0.8)
    p.line_(f"Fixkosten im Schnitt pro Monat: CHF {money(data['monthly_rp'])}", bold=True)
    if data["missing"]:
        p.head("Noch nicht geregelt oder nicht eingetragen")
        for m in data["missing"]:
            p.line_(f"- {m['title']}{' (' + m['person'] + ')' if m['person'] else ''}", gap=0.4)
    return bytes(p.output())
