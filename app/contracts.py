"""Verträge, Policen und Rechnungen aus Paperless als Fixkosten vorschlagen. Das Modell liest, der Code prüft."""
import re
import subprocess
import tempfile
from datetime import date
from pathlib import Path
from statistics import median

import httpx

from . import llm, tax

WANTED = re.compile(r"police|vertrag|prämien|leasing|abo|gönner|mitglied|nachtrag|jahresrechnung|serafe|gebühr", re.I)
UNWANTED = re.compile(r"pfandvertrag|kaufvertrag|arbeitsvertrag|dienstbarkeit|entwurf|steuer|bescheinigung|vorsorgeausweis|"
                      r"mahnung|offerte|karten|beratungs", re.I)
INTERVALS = ["monthly", "quarterly", "fourmonthly", "semiannual", "yearly", "once"]


def _doc(d: dict) -> dict:
    return {"id": d["id"], "title": d["title"], "date": d["created"][:10], "url": tax.link(d["id"])}


def _get(path: str, **params) -> dict:
    try:
        with tax.connect() as h:
            r = h.get(f"{tax.URL}/api/{path}/", params=params)
            r.raise_for_status()
            return r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise tax.PaperlessError(f"Paperless ist nicht erreichbar ({type(e).__name__}).") from e


def search(q: str = "") -> list[dict]:
    """Ohne Suchtext: was nach laufendem Vertrag aussieht. Mit Suchtext: Volltextsuche über alles."""
    if q.strip():
        return [_doc(d) for d in _get("documents", query=q.strip(), page_size=40, fields="id,title,created")["results"]]
    replaced = {t["id"] for t in _get("tags", page_size=1000)["results"] if t["name"] in ("ersetzt", "duplikat-verdacht")}
    out, page = [], 1
    while page:
        data = _get("documents", page=page, page_size=100, ordering="-created", fields="id,title,created,tags")
        out += [_doc(d) for d in data["results"] if WANTED.search(d["title"]) and not UNWANTED.search(d["title"])
                and not replaced & set(d["tags"])]
        page = page + 1 if data.get("next") else 0
    return out


def file(doc_id: int) -> tuple[bytes, str]:
    try:
        with tax.connect() as h:
            r = h.get(f"{tax.URL}/api/documents/{doc_id}/preview/")
            r.raise_for_status()
            return r.content, r.headers.get("content-type", "").split(";")[0]
    except httpx.HTTPError as e:
        raise tax.PaperlessError(f"Paperless ist nicht erreichbar ({type(e).__name__}).") from e


def ocr(doc_id: int) -> str:
    """Manche PDFs haben Schrift ohne Textzuordnung, Paperless sieht nur Leerzeichen."""
    data, kind = file(doc_id)
    if kind != "application/pdf":
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        try:
            subprocess.run(["pdftoppm", "-r", "200", "-l", "4", "-gray", "-png", "-", f"{tmp}/p"], input=data, check=True,
                           capture_output=True, timeout=60)
            return "\n".join(subprocess.run(["tesseract", str(p), "-", "-l", "deu", "--psm", "4"], check=True, capture_output=True,
                                            timeout=60).stdout.decode("utf-8", "replace") for p in sorted(Path(tmp).glob("*.png")))
        except (OSError, subprocess.SubprocessError) as e:
            raise tax.PaperlessError(f"Texterkennung fehlgeschlagen ({type(e).__name__}).") from e


SCHEMA = {"type": "object", "required": ["name", "amount", "interval", "due_month", "start", "end", "quote", "category"], "properties": {
    "name": {"type": "string"}, "amount": {"type": ["number", "null"]}, "interval": {"type": "string", "enum": INTERVALS},
    "due_month": {"type": ["integer", "null"]}, "start": {"type": ["string", "null"]}, "end": {"type": ["string", "null"]},
    "quote": {"type": "string"}, "category": {"type": ["string", "null"]}}}
PROMPT = """Du liest einen Schweizer Vertrag, eine Versicherungspolice oder eine Rechnung und bestimmst die wiederkehrende Zahlung.
- name: kurz, Anbieter und Sache, zum Beispiel "Muster Gebäudeversicherung". Bei Personen oder Tieren deren Vornamen ergänzen.
- amount: was pro Zahlung zu bezahlen ist, in CHF, inklusive Stempelsteuer und Gebühren. Nie die Versicherungssumme, Darlehenssumme oder den Kaufpreis.
- interval: Abstand zwischen zwei Zahlungen, passend zu amount. Steht nur eine Jahresprämie da: yearly.
- due_month: Monat der Fälligkeit (1-12). start und end: Beginn und Ablauf als JJJJ-MM, sonst null.
- quote: die Textstelle mit dem Betrag, wörtlich abgeschrieben.
- category: passendste Kategorie aus: {cats}.
Steht keine wiederkehrende Zahlung im Text, setze amount auf null. Erfinde nichts."""


def amount_in_text(amount_rp: int, text: str) -> bool:
    francs, cents = divmod(amount_rp, 100)
    flat = re.sub(r"(?<=\d)['’ \u00a0](?=\d{3}(?!\d))", "", text)
    tail = rf"[.,]{cents:02d}(?!\d)" if cents else r"(?:[.,](?:00|-+|–|—)|(?![\d.,]*\d))"
    return re.search(rf"(?<![\d.,]){francs}{tail}", flat) is not None


def _month(v) -> str | None:
    return v if isinstance(v, str) and re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", v) else None


def policy_numbers(title: str, text: str) -> list[str]:
    """Policennummern als reine Ziffern, häufigste zuerst: «17.267.445», «G-1787-0560»."""
    found = re.findall(r"\b\d{2}\.\d{3}\.\d{3}\b", title)
    found += re.findall(r"Police(?:n)?[ -]*(?:Nr\.?|Nummer)[: ]*(?:G-)?(\d[\d.\-]{6,14}\d)", text)
    digits = [re.sub(r"\D", "", n).lstrip("0") for n in found]
    return sorted({n for n in digits if 7 <= len(n) <= 12}, key=lambda n: -digits.count(n))


def ref_text(description: str, number: str) -> str | None:
    """Die Stelle in der QR-Referenz, an der die Policennummer steht, so geschrieben wie auf dem Auszug."""
    ref = re.search(r"Referenz-Nr\. QRR: ([\d ]+)", description)
    hit = ref and re.search(r" ?".join(number), ref[1])
    return hit[0] if hit else None


def paid_by_number(con, numbers: list[str]) -> dict:
    """Was für diese Police wirklich bezahlt wird. Der Kontoauszug ist aktueller als das Dokument."""
    for n in numbers:
        hits = [(t, r) for t in con.execute("SELECT * FROM transactions WHERE kind IN ('purchase','fee') AND amount_rp>0 "
                                            "ORDER BY date, amount_rp") if (r := ref_text(t["description"], n))]
        if not hits:
            continue
        days = sorted({date.fromisoformat(t["date"]) for t, _ in hits})
        out = {"match_text": hits[-1][1], "last_paid": hits[-1][0]["date"], "amount_rp": hits[-1][0]["amount_rp"],
               "due_month": days[-1].month}
        if len(days) > 1:
            gap = median((b - a).days for a, b in zip(days, days[1:]))
            out["interval"] = "monthly" if gap < 60 else "quarterly" if gap < 135 else "semiannual" if gap < 270 else "yearly"
        return out
    return {}


def link_hints(con, name: str, amount: int | None, doc_id: int, numbers: list[str] = ()) -> dict:
    """Schon erfasst? Und unter welchem Namen läuft die Zahlung auf Konto oder Karte?"""
    sender = re.split(r"[^\w]+", name.casefold())[0]
    if len(sender) < 3:
        return {"existing": [], "match_text": "", "last_paid": None}
    existing = [{"id": r["id"], "name": r["name"], "amount_rp": r["amount_rp"], "linked": r["doc_id"] == doc_id,
                 "start_month": r["start_month"]}
                for r in con.execute("SELECT * FROM recurring WHERE kind='expense' AND end_month IS NULL")
                if r["doc_id"] == doc_id or sender in re.split(r"[^\w]+", f"{r['name']} {r['match_text']}".casefold())]
    paid = paid_by_number(con, numbers)
    if paid:
        same = [x for x in existing if any(n in re.sub(r"\D", "", r["match_text"]) for n in numbers for r in
                con.execute("SELECT match_text FROM recurring WHERE id=?", (x["id"],)))]
        return {"existing": same or existing, **paid}
    for t in con.execute("SELECT * FROM transactions WHERE kind IN ('purchase','fee') ORDER BY date DESC") if amount else ():
        party = t["description"].split(";")[0].strip()
        if sender in re.split(r"[^\w]+", party.casefold()) and abs(t["amount_rp"] - amount) <= max(100, amount * 0.05):
            return {"existing": existing, "match_text": party[:100], "last_paid": t["date"]}
    return {"existing": existing, "match_text": "", "last_paid": None}


def read(doc_id: int, categories: dict[str, int]) -> dict:
    d = _get(f"documents/{doc_id}")
    text = d.get("content") or ""
    if len(re.findall(r"\w", text)) < 40:
        text = ocr(doc_id)
    if len(re.findall(r"\w", text)) < 40:
        raise tax.PaperlessError("Dieses Dokument enthält keinen lesbaren Text.")
    # Prämie und Zahlweise stehen vorne, Allgemeine Bedingungen hinten.
    res = llm.ask_json(PROMPT.replace("{cats}", "; ".join(categories)), f"Titel: {d['title']}\n\n{text[:24000]}", SCHEMA, 1200)
    warnings = []
    raw = res.get("amount")
    amount = round(raw * 100) if isinstance(raw, (int, float)) and 0 < raw < 1e6 else None
    if amount is None:
        warnings.append("Im Dokument steht keine klare wiederkehrende Zahlung. Bitte Betrag selber eintragen.")
    elif not amount_in_text(amount, text):
        warnings.append("Dieser Betrag steht so nicht im Dokument, vielleicht ist er zusammengerechnet. Bitte prüfen.")
    end = _month(res.get("end"))
    if end and end < date.today().isoformat()[:7]:
        warnings.append(f"Der Vertrag ist laut Dokument im Monat {end[5:]}.{end[:4]} abgelaufen.")
    due = res.get("due_month")
    start = _month(res.get("start"))
    return {"doc": _doc(d), "numbers": policy_numbers(d["title"], text), "warnings": warnings, "quote": str(res.get("quote") or "")[:200],
            "name": (str(res.get("name") or "").strip() or d["title"])[:100], "amount_rp": amount,
            "interval": res["interval"] if res.get("interval") in INTERVALS else "yearly",
            "due_month": due if isinstance(due, int) and 1 <= due <= 12 else int((start or d["created"])[5:7]),
            "start_month": start, "end_month": end, "category_id": categories.get(res.get("category"))}
