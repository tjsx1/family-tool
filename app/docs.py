"""Alle Dokumente aus Paperless im Überblick. Es wird nur gelesen; Thema, Person und Absender leitet der Code aus Titel und Tags ab."""
import re
import time
from collections import Counter
from datetime import date

import httpx

from . import contracts, household, tax

# Reihenfolge zählt: der erste Treffer gewinnt. (Schlüssel, Name, Muster im Titel, Tags klein geschrieben)
TOPICS = [
    ("lohn", "Lohn & Arbeit", r"lohn|arbeitsvertrag|lebenslauf|arbeitszeugnis|jahresgespräch", set()),
    ("schulden", "Hypothek & Darlehen", r"hypothek|darlehen|pfandvertrag|schuldbrief", set()),
    ("vorsorge", "Vorsorge & 3a", r"säule 3a|vorsorge|pensionskasse|freizügigkeit|sparversicherung|lebensversicherung|\bahv\b|\bik-auszug", {"säule 3a", "saule 3a", "pensionskasse", "vorsorgeausweis", "lebensversicherung", "sparversicherung"}),
    ("gesundheit", "Gesundheit", r"krankenkasse|visana|helsana|\bcss\b|arzt|spital|hebamme|steuernachweis", {"krankenkasse", "gesundheit", "hebamme", "labor"}),
    ("tiere", "Tiere", r"tierversicherung|tierarzt", {"tier", "katze", "tierversicherung"}),
    ("auto", "Auto", r"motorfahrzeug|verkehrssteuer|leasing|strassenverkehrsamt", {"fahrzeug", "elektrofahrzeug", "leasingvertrag"}),
    ("bank", "Bank & Krypto", r"^(?!steueramt|kanton luzern).*kontoauszug|zins- und saldo|zinsbescheinigung|privatkonto|sparkonto|mieterspardepot|\bokx\b|\bubs\b|\bblkb\b|raiffeisen|swissquote", {"krypto", "ubs", "blkb", "raiffeisenbank", "swissquote"}),
    ("steuern", "Steuern & Behörden", r"steuer|veranlagung|schlussrechnung|^kanton luzern (kontoauszug|zins)|akontorechnung|wehrpflichtersatz|kanton luzern rechnung|fristerstreckung|kirchenaustritt", {"steuererklärung", "steuerrechnung", "steuerbescheid", "staats- und gemeindesteuern", "direkte bundessteuer", "wehrpflichtersatz"}),
    ("versicherung", "Versicherungen", r"police|prämie|versicherung|rechtsschutz|helvetia|\brega\b|paraplegiker", {"versicherung", "versicherungspolice"}),
    ("haus", "Haus & Garten", r"bau|fenster|heizung|kaminfeger|storen|grundstück|kataster|strom|wasser|\bglb\b|sabag|hornbach|jumbo|landi|\bobi\b|sanitär|garten",
     {"haus", "bau", "liegenschaft", "liegenschaftsunterhalt", "baustoffe", "heizung", "heizöl", "umbau", "garten", "badsanierung", "fenster", "grundstück", "strom", "wasser", "bodenbelag", "elektroinstallation"}),
    ("einkauf", "Einkäufe & Garantie", r"garantie", {"garantieschein", "haushalt", "quittung", "it"}),
    ("familie", "Familie", r"schlaf|kita|geburt", {"familie", "kind"}),
]
BOUGHT = re.compile(r"quittung|rechnung|kaufvertrag", re.I)
REST = ("rest", "Übriges")
OLD = {"ersetzt", "duplikat-verdacht"}
# Technische Tags aus der automatischen Ablage sagen Menschen nichts.
HIDDEN = re.compile(r"^(dup-.*|paperless-gpt.*|duplikat-verdacht|ersetzt|gmail|zahlbar|please provide.*|20\d\d|unbekannt)$", re.I)
KEEP_S = 60

_cache: dict = {"at": 0.0, "data": None}


def topic(title: str, tags: set[str]) -> str:
    return (next((k for k, _, rx, _ in TOPICS if re.search(rx, title, re.I)), None) or next((k for k, _, _, names in TOPICS if tags & names), None)
            or ("einkauf" if BOUGHT.search(title) else REST[0]))


def overview() -> dict:
    if _cache["data"] and time.monotonic() - _cache["at"] < KEEP_S:
        return _cache["data"]
    names = {t["id"]: t["name"] for t in contracts._get("tags", page_size=1000)["results"]}
    senders = {c["id"]: c["name"] for c in contracts._get("correspondents", page_size=1000)["results"]}
    out, page, people = [], 1, household.people()
    while page:
        data = contracts._get("documents", page=page, page_size=250, ordering="-created", fields="id,title,created,added,tags,correspondent,page_count")
        for d in data["results"]:
            title = " ".join(d["title"].split())
            tags = [names[i] for i in d["tags"] if i in names]
            low = {t.casefold() for t in tags}
            person = [p for p in people if re.search(rf"\b{re.escape(p)}\b", title)] or [p for p in people if any(p.casefold() in t for t in low)]
            out.append({"id": d["id"], "title": title, "date": d["created"][:10], "added": d["added"][:10], "url": tax.link(d["id"]), "topic": topic(title, low), "people": person,
                        "sender": next((s for s in [senders.get(d.get("correspondent"))] if s and s != "Unknown"), title.split()[0]), "pages": d.get("page_count"), "old": bool(low & OLD), "tags": sorted(t for t in tags if not HIDDEN.match(t))})
        page = page + 1 if data.get("next") else 0
    # «Migros» und «MIGROS» sind derselbe Absender: die häufigere Schreibweise gilt.
    spelled = Counter(d["sender"] for d in out)
    best = {s.casefold(): s for s, _ in reversed(spelled.most_common())}
    for d in out:
        d["sender"] = best[d["sender"].casefold()]
    res = {"docs": out, "today": date.today().isoformat(), "topics": [{"key": k, "name": n} for k, n in [*((t[0], t[1]) for t in TOPICS), REST]]}
    _cache.update(at=time.monotonic(), data=res)
    return res


def search(q: str) -> list[int]:
    """Volltextsuche in Paperless, beste Treffer zuerst. Sonderzeichen wären dort Suchbefehle."""
    words = re.findall(r"\w+", q)
    return [d["id"] for d in contracts._get("documents", query=" ".join(words), page_size=100, fields="id")["results"]] if words else []


RECEIPT_TAGS = {"quittung", "rechnung", "garantieschein"}
MONTHS = ("januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember")
IN_TITLE = re.compile(rf"(?:({'|'.join(MONTHS)})\s+)?\b(20\d\d)\b", re.I)
FILLER = re.compile(r"(quittung|rechnung|beleg|kassenbon|kassenzettel|dokument|kaufbeleg)(en|e|s)?$", re.I)   # dafür gibt es den Filter
TOTAL = re.compile(r"total|summe|betrag|bezahlt|zu zahlen", re.I)


def is_receipt(d: dict) -> bool:
    return bool(BOUGHT.search(d["title"]) or {t.casefold() for t in d["tags"]} & RECEIPT_TAGS)


def _within(d: dict, first: str, last: str) -> bool:
    """Das Datum in Paperless ist manchmal falsch gelesen, darum zählen auch Monat und Jahr im Titel."""
    spans = [(d["date"][:7], d["date"][:7])]
    for m, y in IN_TITLE.findall(d["title"]):
        n = MONTHS.index(m.lower()) + 1 if m else 0
        spans.append((f"{y}-{n or 1:02}", f"{y}-{n or 12:02}"))
    return any(a <= (last or "9999") and b >= first for a, b in spans)


def find(terms: list[str], receipt=False, topic="", person="", first="", last="", limit=12) -> tuple[list[dict], list[str], int]:
    """Sucht nach mehreren Begriffen (der erste zählt am meisten): Titel vor Inhalt. Passt nichts, fallen Filter weg.
    Liefert die besten Treffer, die weggelassenen Filter und die Zahl aller Treffer."""
    terms = [t for t in terms if not FILLER.match(t.strip())]
    every = overview()["docs"]
    score: dict[int, int] = {}
    for i, term in enumerate(terms):
        words = [w.casefold() for w in re.findall(r"\w+", term)]
        if not words:
            continue
        in_title = [d["id"] for d in every if all(w in f"{d['title']} {d['sender']} {' '.join(d['tags'])}".casefold() for w in words)]
        # Paperless findet nur ganze Wörter, «bohrer» in «Akkubohrer» erst die zweite Abfrage.
        inside = [d["id"] for d in contracts._get("documents", content__icontains=term.strip(), page_size=100, fields="id")["results"]] if len(term.strip()) > 3 else []
        for points, ids in ((300, in_title), (200, search(term)), (100, inside)):
            for doc_id in ids:
                score[doc_id] = max(score.get(doc_id, 0), points - i)
    pool = [d for d in every if d["id"] in score] if terms else every
    tests = {"Zeitraum": (first or last) and (lambda d: _within(d, first, last)), "Person": person and (lambda d: person in d["people"]),
             "Thema": topic and (lambda d: d["topic"] == topic), "nur Quittungen": receipt and is_receipt, "ohne alte Versionen": lambda d: not d["old"]}
    tests = {k: t for k, t in tests.items() if t}
    dropped: list[str] = []
    while not (hits := [d for d in pool if all(t(d) for t in tests.values())]) and pool and tests:
        dropped.append(next(iter(tests)))
        del tests[dropped[-1]]
    # Steht der wichtigste Begriff in Titeln, zählen nur diese: Nebenwörter treffen vieles zufällig.
    total = sum(score.get(d["id"], 0) == 300 for d in hits) or len(hits)
    return sorted(sorted(hits, key=lambda d: d["date"], reverse=True), key=lambda d: -score.get(d["id"], 0))[:limit], dropped, total


def excerpts(ids: list[int], terms: list[str]) -> dict[int, str]:
    """Kurzer Auszug je Dokument: Anfang, die Stelle mit dem Suchbegriff und die Zeilen mit dem Betrag."""
    out = {}
    if not ids:
        return out
    for d in contracts._get("documents", id__in=",".join(map(str, ids)), page_size=len(ids), fields="id,content")["results"]:
        text = re.sub(r"[ \t]+", " ", d.get("content") or "")
        at = next((m.start() for t in terms if t.strip() and (m := re.search(re.escape(t.strip()), text, re.I))), None)
        parts = [text[:150], "" if at is None or at < 150 else text[max(0, at - 100):at + 150], *[x.strip()[:100] for x in text.splitlines() if TOTAL.search(x) and re.search(r"\d", x)][:4]]
        out[d["id"]] = " … ".join(" ".join(p.split()) for p in parts if p.strip())
    return out


def thumb(doc_id: int) -> tuple[bytes, str]:
    try:
        with tax.connect() as h:
            r = h.get(f"{tax.URL}/api/documents/{doc_id}/thumb/")
            r.raise_for_status()
            return r.content, r.headers.get("content-type", "").split(";")[0]
    except httpx.HTTPError as e:
        raise tax.PaperlessError(f"Paperless ist nicht erreichbar ({type(e).__name__}).") from e
