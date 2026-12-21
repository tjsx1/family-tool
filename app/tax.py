"""Steuerdokumente pro Jahr aus Paperless. Es wird nur gelesen; massgebend sind die Tags «Steuern JJJJ»."""
import os
import re

import httpx

URL = os.environ.get("PAPERLESS_URL", "").rstrip("/")
TOKEN = os.environ.get("PAPERLESS_TOKEN", "")
INSECURE = os.environ.get("PAPERLESS_INSECURE", "") == "1"   # selbst signiertes Zertifikat im eigenen Netz

# (Schlüssel, Titel, erwartet man jedes Jahr wieder?)
SECTIONS = [("lohn", "Lohnausweise", True), ("vorsorge", "Säule 3a & Vorsorge", True), ("kasse", "Krankenkasse", True),
            ("bank", "Konten & Zinsen", True), ("krypto", "Krypto", True), ("schulden", "Hypothek & Darlehen", False),
            ("haus", "Haus & Unterhalt", False), ("amt", "Steuerverwaltung", False), ("rest", "Weitere", False)]
OFFICE = re.compile(r"steuerrechnung|veranlagung|steuererklärung|steuerbescheid|bundessteuer|gemeindesteuer|"
                    r"fristerstreckung|grundstückwert|handänderung", re.I)
HOUSE = {"haus", "bau", "liegenschaft", "liegenschaftsunterhalt", "baustoffe", "heizung", "umbau", "garten", "haushalt",
         "baumeisterarbeiten", "wärmedämmung"}
PEOPLE = re.compile(r"\b(gemeinsam|[A-ZÄÖÜ][a-zäöü]+)\b(?= (?:\d|$))|\b\d+\.\d+\.\d+\b")


class PaperlessError(RuntimeError):
    pass


def link(doc_id: int) -> str:
    """Dokument über das Tool öffnen, nicht über Paperless: sonst käme dort zuerst das Login."""
    return f"/api/contracts/{doc_id}/file"


def section(title: str, tags: list[str]) -> str:
    t, low = title.lower(), {x.lower() for x in tags}
    if "lohnausweis" in t:
        return "lohn"
    if OFFICE.search(title) or any(x.startswith("steueramt") for x in low):
        return "amt"
    if "säule 3a" in t or "säule 3a" in low:
        return "vorsorge"
    if "steuernachweis" in t or "krankenkasse" in low:
        return "kasse"
    if "krypto" in low:
        return "krypto"
    if re.search(r"darlehen|hypothek", t):
        return "schulden"
    if re.search(r"zins|saldo|kontoauszug|bescheinigung", t):
        return "bank"
    if low & HOUSE:
        return "haus"
    return "rest"


def connect() -> httpx.Client:
    if not URL or not TOKEN:
        raise PaperlessError("Paperless ist noch nicht verbunden (PAPERLESS_URL und PAPERLESS_TOKEN in .env).")
    # Selbst signiertes Zertifikat auf demselben Rechner, darum verify=False.
    return httpx.Client(headers={"Authorization": f"Token {TOKEN}"}, verify=not INSECURE, timeout=20)


def fetch() -> list[dict]:
    client = connect()
    try:
        with client as h:
            def pages(path, **params):
                page = 1
                while page:
                    r = h.get(f"{URL}/api/{path}/", params={**params, "page": page, "page_size": 100})
                    r.raise_for_status()
                    data = r.json()
                    yield from data["results"]
                    page = page + 1 if data.get("next") else 0
            tags = {t["id"]: t["name"] for t in pages("tags")}
            years = {i: int(n[-4:]) for i, n in tags.items() if re.fullmatch(r"Steuern 20\d\d", n)}
            if not years:
                return []
            docs = pages("documents", tags__id__in=",".join(map(str, years)), ordering="-created",
                         fields="id,title,created,tags")
            out = []
            for d in docs:
                names = [tags[i] for i in d["tags"] if i in tags]
                out.append({"id": d["id"], "title": d["title"], "date": d["created"][:10], "url": link(d['id']),
                            "section": section(d["title"], names), "years": [years[i] for i in d["tags"] if i in years],
                            "replaced": "ersetzt" in names, "duplicate": "duplikat-verdacht" in names})
            return out
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
        raise PaperlessError(f"Paperless ist nicht erreichbar ({type(e).__name__}).") from e


def has_successor(doc: dict, current: list[dict]) -> bool:
    """Gleicher Absender, gleiche Person oder Police im neuen Jahr? Titel sind nicht jedes Jahr wörtlich gleich."""
    marks = {m[0].lower() for m in PEOPLE.finditer(re.sub(r" 20\d\d$", " 0", doc["title"]))} - {"verzeichnis"}
    marks &= {w for d in current for w in re.findall(r"[\w.]+", d["title"].lower())} | {m for m in marks if "." in m}
    sender = doc["title"].split()[0].lower()[:6]
    return any(d["section"] == doc["section"] and d["title"].lower().startswith(sender)
               and all(m in d["title"].lower() for m in marks) for d in current)


def overview(docs: list[dict], year: int | None) -> dict:
    years = sorted({y for d in docs for y in d["years"]}, reverse=True)
    year = year or (years[0] if years else None)
    cur = [d for d in docs if year in d["years"]]
    prev = [d for d in docs if year and year - 1 in d["years"]]
    out = []
    for key, name, yearly in SECTIONS:
        missing = [d for d in prev if d["section"] == key and not has_successor(d, cur)] if yearly else []
        missing = list({re.sub(r"\s*20\d\d", "", d["title"]): d for d in missing}.values())
        items = [d for d in cur if d["section"] == key]
        if items or missing:
            out.append({"key": key, "name": name, "docs": items, "missing": missing})
    return {"year": year, "years": years, "count": len(cur), "sections": out,
            "missing_count": sum(len(s["missing"]) for s in out)}
