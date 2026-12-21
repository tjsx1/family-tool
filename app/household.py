"""Wer hier wohnt und was es braucht: alles, was von Haushalt zu Haushalt anders ist. Erfasst auf der Seite «Einrichtung»."""
import json
from typing import Literal

from . import db

Module = Literal["steuern", "heizoel", "notfall"]
MODULES = ("steuern", "heizoel", "notfall")
DEFAULT = {
    "adults": [], "children": [],          # Vornamen, höchstens zwei Erwachsene
    "logins": {},                          # Tailscale-Konto → Vorname
    "modules": ["notfall"],
    "commune": "", "commune_rates": {},    # Steuerfuss der Gemeinde in Einheiten, pro Jahr: {"2026": "1.90"}
    "oil": {"tank": 3000, "latitude": 47.05, "longitude": 8.31, "since": "2000-01-01", "year_before": 0, "supplier": ""},
    "known": {},                           # Händler → was das ist, für die Sprüche: {"muster ag": "die Kantine"}
    "ticked": [], "closed": False,         # Einrichtung: von Hand abgehakt, ausgeblendet
}


def get(con=None) -> dict:
    if con is None:
        with db.session() as con:
            return get(con)
    row = con.execute("SELECT value FROM settings WHERE key='household'").fetchone()
    data = json.loads(row["value"]) if row else {}
    return {**DEFAULT, **data, "oil": {**DEFAULT["oil"], **data.get("oil", {})}}


def put(con, **changes) -> dict:
    data = {**get(con), **changes}
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES ('household',?)", (json.dumps(data, ensure_ascii=False),))
    return data


def adults(con=None) -> tuple[str, ...]:
    return tuple(get(con)["adults"]) or ("Ich",)


def people(con=None) -> tuple[str, ...]:
    h = get(con)
    return (*h["adults"], *h["children"])


def short(name: str, others=()) -> str:
    """Womit Kontonamen eine Person nennen: «Lohnkonto Alex» gehört Alexander. Nur gekürzt, wenn es eindeutig bleibt."""
    low = name.casefold()
    return low if len(low) <= 4 or any(o.casefold()[:4] == low[:4] for o in others if o != name) else low[:4]


def of_login(login: str, con=None) -> str:
    """Welche Person gehört zu diesem Tailscale-Konto? Ohne Angabe entscheidet der Name im Konto, sonst die erste Person."""
    h, names = get(con), adults(con)
    if (hit := h["logins"].get(login)) in names:
        return hit
    return next((n for n in names if short(n, names) in login), names[0])


def commune_rate(year: int, con=None) -> str:
    rates = get(con)["commune_rates"]
    known = sorted(y for y in rates if int(y) <= year) or sorted(rates)
    return rates[known[-1] if int(known[0]) <= year else known[0]] if known else "2.00"


def progress(con) -> dict:
    """Die Schritte der Einrichtung. Erledigt ist, was in den Daten schon da ist oder von Hand abgehakt wurde."""
    h = get(con)
    count = lambda sql: con.execute(sql).fetchone()[0]
    accounts, imports, open_imports = count("SELECT COUNT(*) FROM balances"), count("SELECT COUNT(*) FROM imports WHERE status='done'"), count("SELECT COUNT(*) FROM imports WHERE status='review'")
    fixed, wages, phone = count("SELECT COUNT(*) FROM recurring WHERE kind='expense'"), count("SELECT COUNT(*) FROM recurring WHERE kind='income'"), count("SELECT COUNT(*) FROM notices")
    steps = [
        ("haushalt", bool(h["adults"]), ", ".join(people(con)) if h["adults"] else ""),
        ("konten", accounts > 0, f"{accounts} erfasst" if accounts else ""),
        ("auszug", imports > 0, f"{imports} importiert" if imports else f"{open_imports} zu prüfen" if open_imports else ""),
        ("fix", fixed > 0 and wages > 0, f"{wages} Löhne, {fixed} Fixkosten" if fixed or wages else ""),
        ("handy", phone > 0, "Zahlungen kommen an" if phone else ""),
        ("extras", False, ""),
    ]
    out = [{"key": k, "auto": auto, "done": auto or k in h["ticked"], "status": s} for k, auto, s in steps]
    return {"steps": out, "done": sum(s["done"] for s in out), "total": len(out), "closed": h["closed"]}
