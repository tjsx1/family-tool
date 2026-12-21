"""Kreditkartenabrechnungen (PDF, CSV, XLSX) in Buchungen übersetzen.

PDF-Zeilen liest das lokale Modell. Weil Modelle Zahlen erfinden oder Zeilen auslassen können,
wird jede Buchung gegen den Originaltext geprüft; Abweichungen landen als Warnung in der Vorschau.
"""
import csv
import io
import re
import subprocess
import tempfile
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import llm

AMOUNT = re.compile(r"(?<![\d.,'’])(\d{1,3}(?:['’]\d{3})+|\d+)[.,](\d{2})(?![\d.,]*\d)")
DATE = re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})?(?!\d)")
TOTALS = re.compile(r"total|saldo|übertrag|uebertrag|rechnungsbetrag|zu bezahlen|mindestbetrag|"
                    r"limite|zwischensumme|solde|montant", re.I)
PAYMENT = re.compile(r"ihre (ein|qr-|lsv-|ebill-)?zahlung|(ü|ue)bertrag von konto|zahlung.{0,12}(dankend|erhalten)|einzahlung|lsv|"
                     r"ebill.{0,10}zahlung|überweisung|votre paiement|payment received", re.I)
CREDIT = re.compile(r"gutschrift|rückerstattung|rueckerstattung|refund|storno", re.I)
FEE = re.compile(r"dienstleistungspreis|kontoführung|gebühr|gebuehr|jahresbeitrag|bearbeitungszuschlag|zuschlag chf|kommission|\bzins", re.I)


# Nur fürs Bankkonto: Geld, das nicht ausgegeben, sondern verschoben wird. Debitkarten-Einkäufe («Visa Debit») sind keines.
TRANSFER = re.compile(r"konto(ü|ue)bertrag|\b(ü|ue)bertrag (von|auf|zu)\b|eigenes konto|viseca|swisscard|cembra|card center|"
                      r"topcard|corn(è|e)rcard|kreditkarten?[- ]?(rechnung|abrechnung|zahlung)", re.I)
REFUND = re.compile(r"r(ü|ue|u)ckerstattung|refund|storno", re.I)


class ParseError(ValueError):
    """Meldung ist für die Oberfläche bestimmt."""


def merchant_key(description: str) -> str:
    """Stabiler Schlüssel pro Händler: 'COOP-1931 LUZERN CHE' und 'COOP-2044 LUZERN' → 'COOP LUZERN'."""
    twint = re.search(r"TWINT\s*\*?\s*GELD AN\s+(.+)", description.upper())
    if twint:  # private Überweisungen: jede Person ist ein eigener «Händler»
        return "TWINT " + " ".join(twint[1].split())[:40]
    words = re.split(r"[^A-ZÀ-Ý&0-9]+", description.upper())
    words = [w for w in words if len(w) > 1 and not any(c.isdigit() for c in w)]
    return " ".join(words[:2]) or description.upper().strip()[:40]


def guess_kind(text: str) -> str:
    if PAYMENT.search(text):
        return "payment"
    if CREDIT.search(text):
        return "credit"
    if FEE.search(text):
        return "fee"
    return "purchase"


def signed(amount: int, kind: str) -> int:
    return -abs(amount) if kind in ("credit", "payment") else abs(amount)


def row(d: str, description: str, amount: int, kind: str, issue: str | None = None) -> dict:
    return {"date": d, "description": re.sub(r"\s+", " ", description).strip()[:200] or "(ohne Text)",
            "amount_rp": amount, "kind": kind, "issue": issue}


def amounts_in(text: str) -> list[int]:
    text = DATE.sub(" ", text)  # «15.11.» ist kein Betrag
    spaced = re.sub(r"(?<=\d) (?=\d{3}(?:\D|$))", "", text)  # «1 234.50»
    return [int(re.sub(r"\D", "", m[1])) * 100 + int(m[2])
            for t in dict.fromkeys((text, spaced)) for m in AMOUNT.finditer(t)]


# ---------- PDF ----------

def _run(*cmd: str) -> bytes:
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=180)
    except subprocess.TimeoutExpired as e:
        raise ParseError("Die Datei konnte nicht in vernünftiger Zeit gelesen werden.") from e
    if p.returncode:
        if b"password" in p.stderr.lower():
            raise ParseError("Das PDF ist passwortgeschützt. Bitte ohne Passwort speichern.")
        raise ParseError("Das PDF lässt sich nicht lesen (beschädigt?).")
    return p.stdout


def pdf_text(path: Path) -> tuple[str, bool]:
    text = _run("pdftotext", "-layout", str(path), "-").decode("utf-8", "replace")
    if len(re.sub(r"\s", "", text)) > 200:
        return text, False
    with tempfile.TemporaryDirectory() as tmp:  # gescannt → OCR
        _run("pdftoppm", "-r", "250", "-gray", "-png", "-l", "30", str(path), f"{tmp}/p")
        pages = [_run("tesseract", str(p), "-", "-l", "deu", "--psm", "6").decode("utf-8", "replace")
                 for p in sorted(Path(tmp).glob("p*.png"))]
    return "\f".join(pages), True


SYSTEM = """Du liest Schweizer Kreditkartenabrechnungen. Der Text hat nummerierte Zeilen.
Gib JEDE einzelne Buchung genau einmal zurück:
- line: Nummer der Zeile, auf der der Betrag der Buchung steht
- date: Transaktions- bzw. Einkaufsdatum als YYYY-MM-DD (nicht das Verbuchungsdatum). Fehlt das Jahr, leite es aus dem Rechnungsdatum ab.
- description: Händler und Ort wie gedruckt, ohne Datum und Betrag
- amount: Betrag in CHF, positiv. Bei Fremdwährung den umgerechneten CHF-Betrag, nie den Fremdbetrag.
- kind: purchase (Einkauf), credit (Gutschrift/Rückerstattung), fee (Gebühr/Zins), payment (Zahlung an die Kartenfirma, z. B. "Ihre Zahlung")
Keine Totale, Saldovorträge, Zwischensummen, Limiten oder Umrechnungskurse. Nichts erfinden. Ohne Buchungen: leere Liste."""

SCHEMA = {"type": "object", "required": ["transactions"], "properties": {"transactions": {
    "type": "array", "items": {
        "type": "object", "required": ["line", "date", "description", "amount", "kind"], "properties": {
            "line": {"type": "integer"}, "date": {"type": "string"}, "description": {"type": "string"},
            "amount": {"type": "number"},
            "kind": {"type": "string", "enum": ["purchase", "credit", "fee", "payment"]}}}}}}

CHUNK = 70


def parse_pdf_text(text: str, progress=lambda s: None) -> tuple[list[dict], list[str], dict]:
    lines = [ln.rstrip() for ln in text.replace("\f", "\n").splitlines() if ln.strip()]
    if not lines:
        raise ParseError("Im PDF wurde kein Text gefunden.")
    warnings: list[str] = []
    try:
        found = _read_with_llm(lines, progress)
    except llm.LLMError as e:
        warnings.append(f"{e}. Die Buchungen wurden nur mit einfachen Regeln gelesen, bitte genau prüfen.")
        found = _read_with_rules(lines)

    rows = []
    for idx in sorted(found):
        r = found[idx]
        window = "\n".join(lines[max(0, idx - 2):idx + 3])
        issue = None
        if abs(r["amount_rp"]) not in amounts_in(lines[idx]):
            issue = "Betrag steht so nicht in der Abrechnung"
        elif not any((int(m[1]), int(m[2])) == (int(r["date"][8:]), int(r["date"][5:7]))
                     for m in DATE.finditer(window)):
            issue = "Datum steht so nicht in der Abrechnung"
        rows.append({**r, "issue": issue})

    # Zeilen, die wie eine Buchung aussehen, aber nicht erfasst wurden
    for i, ln in enumerate(lines):
        if i not in found and DATE.match(ln.strip()) and amounts_in(ln) and not TOTALS.search(ln):
            warnings.append(f"Nicht erfasst: «{re.sub(r'\s+', ' ', ln).strip()[:140]}»")
    return rows, warnings, sum_check(rows, lines)


def _read_with_llm(lines: list[str], progress) -> dict[int, dict]:
    head = "\n".join(lines[:25])
    found: dict[int, dict] = {}
    starts = range(0, len(lines), CHUNK)
    for n, start in enumerate(starts, 1):
        progress(f"Qwen liest Teil {n} von {len(starts)}")
        # Drei Zeilen Überlappung, falls eine Buchung genau an der Grenze umbricht.
        part = range(max(0, start - 3), min(len(lines), start + CHUNK))
        body = "\n".join(f"{i}| {re.sub(r' {3,}', '   ', lines[i])}" for i in part)
        res = llm.ask_json(SYSTEM, f"Kopf der Abrechnung (nur Kontext):\n{head}\n\nZeilen:\n{body}", SCHEMA, think=False)  # reine Abschreibarbeit, der Code prüft jede Zeile; mit Thinking dauert jede Seite ein Vielfaches
        for t in res.get("transactions", []):
            if t["line"] not in part:
                continue
            try:
                d = date.fromisoformat(t["date"]).isoformat()
                amount = int((Decimal(str(abs(t["amount"]))) * 100).to_integral_value())
            except (ValueError, InvalidOperation):
                continue  # taucht unten als «Nicht erfasst» auf
            if amount:
                found.setdefault(t["line"], row(d, t["description"], signed(amount, t["kind"]), t["kind"]))
    return found


def _read_with_rules(lines: list[str]) -> dict[int, dict]:
    years = [int(m[3]) for ln in lines for m in DATE.finditer(ln) if m[3] and len(m[3]) == 4]
    year = max(years, default=date.today().year)
    out = {}
    for i, ln in enumerate(lines):
        s = ln.strip()
        m = DATE.match(s)
        amts = list(AMOUNT.finditer(s))
        if not m or not amts or TOTALS.search(s):
            continue
        y = int(m[3]) if m[3] else year
        try:
            d = date(y + 2000 if y < 100 else y, int(m[2]), int(m[1])).isoformat()
        except ValueError:
            continue
        desc = DATE.sub("", s[:amts[-1].start()])
        tail = s[amts[-1].end():].strip()
        kind = guess_kind(desc)
        if kind == "purchase" and (tail.startswith("-") or s[:amts[-1].start()].rstrip().endswith("-")):
            kind = "credit"
        out[i] = row(d, desc.strip(" -"), signed(amounts_in(s)[-1], kind), kind)
    return out


def sum_check(rows: list[dict], lines: list[str]) -> dict:
    """Findet sich die Summe der Buchungen als Total auf der Abrechnung?"""
    gross = sum(r["amount_rp"] for r in rows if r["kind"] in ("purchase", "fee"))
    net = gross + sum(r["amount_rp"] for r in rows if r["kind"] == "credit")
    for ln in lines:
        if TOTALS.search(ln) and {net, gross} & set(amounts_in(ln)) - {0}:
            return {"ok": True, "sum_rp": net, "line": re.sub(r"\s+", " ", ln).strip()[:140]}
    return {"ok": False, "sum_rp": net, "line": None}


# ---------- CSV / XLSX ----------

COLUMNS = {
    "date": ["transaktionsdatum", "einkaufsdatum", "kaufdatum", "started date", "transaction date", "abschlussdatum", "booked at",
             "datum", "date", "valuta", "buchungsdatum", "verbuchungsdatum", "buchung"],
    "text": ["beschreibung", "buchungstext", "description", "händler", "haendler", "merchant", "text",
             "details", "transaktion", "avisierungstext", "beschreibung1"],
    "debit": ["belastung", "belastung chf", "debit", "soll", "lastschrift", "belastung in chf", "lastschrift in chf"],
    "credit": ["gutschrift", "gutschrift chf", "credit", "haben", "gutschrift in chf"],
    "amount": ["betrag chf", "betrag in chf", "betrag", "amount", "amount chf", "credit/debit amount"],
    "direction": ["debit/kredit", "soll/haben", "debit/credit"],
    "currency": ["währung", "waehrung", "currency"],
    "status": ["status", "state"],
    "branch": ["branche", "merchant category"],
    "balance": ["saldo", "saldo chf", "saldo in chf", "balance"],
    "single": ["einzelbetrag", "einzelbetrag chf"],
}


def _money(v) -> int | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return round(v * 100)
    s = re.sub(r"[\s'’]|CHF", "", str(v)).replace("−", "-")
    if not s:
        return None
    if "," in s and "." in s:  # letztes Zeichen ist das Dezimaltrennzeichen
        s = s.replace("," if s.rfind(".") > s.rfind(",") else ".", "")
    s = s.replace(",", ".")
    if s.endswith("-"):
        s = "-" + s[:-1]
    try:
        return int((Decimal(s) * 100).to_integral_value())
    except InvalidOperation:
        return None


def _day(v) -> str | None:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    s = str(v or "").strip().split("T")[0].split(" ")[0]
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def read_table(path: Path) -> list[list]:
    if path.suffix == ".xlsx":
        from openpyxl import load_workbook
        try:
            wb = load_workbook(path, read_only=True, data_only=True)
            return [list(r) for r in wb.worksheets[0].iter_rows(values_only=True)]
        except Exception as e:  # openpyxl wirft je nach Defekt sehr verschiedene Fehler
            raise ParseError("Die Excel-Datei lässt sich nicht lesen.") from e
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", "replace")
    text = re.sub(r"\Asep=.\r?\n", "", text)
    head = "\n".join(text.splitlines()[:15])
    sep = max(";,\t", key=head.count)
    return list(csv.reader(io.StringIO(text), delimiter=sep))


def find_columns(table: list[list]) -> tuple[int, dict]:
    for hi, header in enumerate(table[:25]):
        names = [str(c or "").strip().lower() for c in header]
        col = {k: next((names.index(n) for n in opts if n in names), None) for k, opts in COLUMNS.items()}
        if col["date"] is not None and col["text"] is not None and (
                col["amount"] is not None or col["debit"] is not None):
            return hi, col
    raise ParseError("Spalten für Datum, Text und Betrag nicht gefunden.")


def parse_bank(table: list[list]) -> tuple[list[dict], list[str], dict]:
    """Kontoauszug: Vorzeichen aus Sicht des Kontos (minus = weg), Geldeingänge sind Einkommen."""
    hi, col = find_columns(table)
    texts = [i for i, n in enumerate(table[hi]) if re.fullmatch(r"beschreibung ?\d", str(n or "").strip().lower())]
    texts = texts or [col["text"]]

    def get(r, k):
        return r[col[k]] if col[k] is not None and col[k] < len(r) else None

    rows, warnings, balances, singles = [], [], [], 0
    for r in table[hi + 1:]:
        d = _day(get(r, "date"))
        text = "; ".join(dict.fromkeys(str(r[i]).strip() for i in texts if i < len(r) and r[i] not in (None, "")))
        debit, credit = _money(get(r, "debit")), _money(get(r, "credit"))
        if debit:
            value = abs(debit)
        elif credit:
            value = -abs(credit)
        elif col["debit"] is None and (amount := _money(get(r, "amount"))) is not None:
            value = -amount
        elif _money(get(r, "single")):
            singles += 1  # Aufschlüsselung eines Sammelauftrags, dessen Total schon gebucht ist
            continue
        else:
            value = None
        if not d or value is None:
            joined = " ".join(str(c) for c in r if c not in (None, "")).strip()
            if d or (amounts_in(joined) and not TOTALS.search(joined)):
                warnings.append(f"Nicht erfasst: «{joined[:140]}»")
            continue
        if not value:
            continue
        if TRANSFER.search(text):
            kind = "transfer"
        elif value < 0:
            # TWINT von Privaten ist fast immer ausgelegtes Geld, das zurückkommt, kein Einkommen.
            kind = "credit" if REFUND.search(text) or "Gutschrift UBS TWINT" in text else "income"
        else:
            kind = "fee" if FEE.search(text) else "purchase"
        cur = str(get(r, "currency") or "CHF").strip().upper()
        rows.append(row(d, text, value, kind, None if cur == "CHF" else f"Betrag ist in {cur}, bitte in CHF umrechnen"))
        balances.append(_money(get(r, "balance")))
    if singles:
        warnings.append(f"{singles} Einzelposten von Sammelaufträgen nicht einzeln übernommen, ihr Total ist gebucht.")
    return rows, warnings, balance_check(rows, balances)


def balance_check(rows: list[dict], balances: list[int | None]) -> dict:
    """Erklären die Buchungen genau die Veränderung des Saldos? Dann fehlt keine und keine ist falsch."""
    total = sum(r["amount_rp"] for r in rows)
    known = [i for i, b in enumerate(balances) if b is not None]
    if len(known) < 2:
        return {"ok": None, "sum_rp": total, "line": None}
    a, b = known[0], known[-1]
    amounts = [-r["amount_rp"] for r in rows]
    diff = balances[b] - balances[a]
    ok = diff == sum(amounts[a + 1:b + 1]) or -diff == sum(amounts[a:b])  # älteste oder neueste zuerst
    return {"ok": ok, "sum_rp": total, "line": None}


def parse_table(table: list[list]) -> tuple[list[dict], list[str], dict]:
    hi, col = find_columns(table)

    def get(r, k):
        return r[col[k]] if col[k] is not None and col[k] < len(r) else None

    parsed, warnings = [], []
    if col["balance"] is not None:
        warnings.append("Die Datei hat eine Saldo-Spalte und sieht nach einem Bankkonto aus. Falls ja: Import löschen "
                        "und als «Bankkonto» neu hochladen.")
    for r in table[hi + 1:]:
        d, text = _day(get(r, "date")), str(get(r, "text") or "").strip()
        debit, credit, amount = _money(get(r, "debit")), _money(get(r, "credit")), _money(get(r, "amount"))
        explicit = True
        if debit:
            value = abs(debit)
        elif credit:
            value = -abs(credit)
        elif amount is not None and col["debit"] is None:
            direction = str(get(r, "direction") or "").strip().lower()
            explicit = bool(direction)
            value = amount
            if direction:
                value = -abs(amount) if direction in ("kredit", "credit", "haben", "gutschrift", "c") else abs(amount)
        else:
            value = None
        if str(get(r, "status") or "").strip().lower() in ("reverted", "declined", "abgelehnt", "storniert"):
            continue
        if not d or value is None:
            joined = " ".join(str(c) for c in r if c not in (None, "")).strip()
            if d or (amounts_in(joined) and not TOTALS.search(joined)):
                warnings.append(f"Nicht erfasst: «{joined[:140]}»")
            continue
        if value:
            cur = str(get(r, "currency") or "CHF").strip().upper()
            parsed.append((d, text, value, explicit, cur, str(get(r, "branch") or "").strip()[:60]))

    # Ohne Soll/Haben-Angabe ist das Vorzeichen je Bank verschieden; Karten haben mehrheitlich Einkäufe.
    implicit = [p[2] for p in parsed if not p[3]]
    flip = sum(v < 0 for v in implicit) > len(implicit) / 2
    rows = []
    for d, text, value, explicit, cur, branch in parsed:
        if not explicit and flip:
            value = -value
        kind = guess_kind(text)
        if value < 0:
            kind = "payment" if kind == "payment" else "credit"
        elif kind in ("payment", "credit"):
            kind = "purchase"
        rows.append(row(d, text, value, kind,
                        None if cur in ("CHF", "") else f"Betrag ist in {cur}, bitte in CHF umrechnen")
                    | {"branch": branch})
    if flip and implicit:
        warnings.append("Negative Beträge wurden als Ausgaben gelesen. Falls falsch: «Vorzeichen umkehren».")
    return rows, warnings, sum_check(rows, [";".join(str(c or "") for c in r) for r in table])


def parse_file(path: Path, progress=lambda s: None, source: str = "card") -> tuple[list[dict], list[str], dict]:
    if source == "bank":
        rows, warnings, check = parse_bank(read_table(path))
    elif path.suffix == ".pdf":
        progress("PDF wird gelesen")
        text, ocr = pdf_text(path)
        rows, warnings, check = parse_pdf_text(text, progress)
        if ocr:
            warnings.insert(0, "Das PDF ist ein Scan und wurde per Texterkennung gelesen. Beträge bitte prüfen.")
    else:
        rows, warnings, check = parse_table(read_table(path))
    if not rows:
        raise ParseError("In der Datei wurden keine Buchungen gefunden.")
    return rows, warnings, check
