"""Liest die letzte Steuererklärung aus der Exportdatei von eTax Luzern (*.etax.zip in data/steuern/JJJJ/). Nur lesend.

Das Zip enthält einen Datensatz (XML mit Pfaden wie revenue:0/dependent:1/amount) und die Belege. Beträge sind ganze Franken."""
import json
import re
import uuid
import zipfile
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree

from . import db

MAX_XML = 50_000_000


class ETaxError(ValueError):
    pass


def values(xml: bytes) -> dict[str, str]:
    """Alle ausgefüllten Felder als Pfad → Wert, «:0» weggelassen."""
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ETaxError("Unerwarteter Inhalt in der eTax-Datei")
    out: dict[str, str] = {}

    def walk(node, path):
        key = (node.get("id") or node.get("key") or "").strip("/")
        path = path + [key] if key else path
        text = (node.text or "").strip()
        if text and not text.startswith("/"):
            out.setdefault(re.sub(r":0(?=/|$)", "", "/".join(path[1:])), text)
        for child in node:
            if child.tag != "version":
                walk(child, path)
    walk(ElementTree.fromstring(xml), [])
    return out


def rows(v: dict[str, str], prefix: str) -> list[dict[str, str]]:
    """Listeneinträge prefix, prefix:1, prefix:2 … je als {Feld: Wert}."""
    out: dict[int, dict] = {}
    for k, x in v.items():
        if m := re.match(re.escape(prefix) + r"(?::(\d+))?/(.+)$", k):
            out.setdefault(int(m[1] or 0), {})[re.sub(r"/value$", "", m[2])] = x
    return [out[i] for i in sorted(out)]


def fr(x: str | None) -> int:
    return round(float(x)) if x else 0


def summary(v: dict[str, str]) -> dict:
    people = [r.get("firstName", f"Person {i + 1}") for i, r in enumerate(rows(v, "businessexpenses/personal"))] or ["Person 1", "Person 2"]
    owner = lambda p: people[1] if p == "p2" and len(people) > 1 else people[0]
    jobs = {}
    for i, r in enumerate(rows(v, "jobexpenses/personal")[:len(people)]):
        base = "jobexpenses/personal" + (f":{i}" if i else "")
        jobs[people[i]] = {
            "travel": [{"where": x.get("location", ""), "days": fr(x.get("days")), "km_way": float(x.get("distancePerWay", 0)), "amount": fr(x.get("amount"))}
                       for x in rows(v, f"{base}/expenses/privateTransport/detail") if x.get("amount")],
            "meals": [{"where": x.get("location", ""), "days": fr(x.get("days")), "amount": fr(x.get("amount"))}
                      for x in rows(v, f"{base}/expenses/catering/detail") if x.get("amount")],
            "lu": fr(r.get("cantonal/total")), "ch": fr(r.get("federal/total"))}
    houses = rows(v, "properties/property")
    upkeep = []
    for i in range(len(houses)):
        base = "properties/property" + (f":{i}" if i else "")
        upkeep += [{"date": x.get("date", ""), "name": x.get("description", ""), "amount": fr(x.get("taxValueCantonal") or x.get("amount"))}
                   for x in rows(v, f"{base}/effectiveCostsDetail") if x.get("amount")]
    pillars = rows(v, "deductions/cantonal/personal")
    return {
        "people": people, "children": [r["firstName"] for r in rows(v, "children/children") if r.get("firstName")],
        "wages": [{"person": owner(r.get("person")), "name": r.get("description", ""), "from": r.get("from", ""), "to": r.get("to", ""), "pensum": fr(r.get("workload")),
                   "amount": fr(r["amount"]), "side": r.get("type") == "sideline"} for r in rows(v, "revenue/dependent") if r.get("amount")],
        "jobs": jobs,
        "debts": [{"name": r.get("description", ""), "amount": fr(r.get("amount")), "interest": fr(r.get("interests"))} for r in rows(v, "debts/private/detail") if r.get("amount")],
        "pillar": {p: fr(pillars[i].get("contributionsPillar3A")) if i < len(pillars) else 0 for i, p in enumerate(people)},
        "premiums": fr(v.get("insuranceFeesAndSavingsInterest/expenses/insuranceFees/value") or v.get("insuranceFeesAndSavingsInterest/expenses/insuranceFees")),
        "houses": [{"name": f"Grundstück {r.get('propertyNumber', '')}".strip(), "rental": fr(r.get("grossRevenue")), "upkeep": fr(r.get("maintenance/amount"))} for r in houses if r.get("grossRevenue")],
        "upkeep": sorted(upkeep, key=lambda x: -x["amount"]),
        "accounts": [{"name": r.get("combinedDescription", ""), "number": r.get("accountNumber", ""), "owner": owner(r.get("owner")), "amount": fr(r.get("taxValueEndOfYear"))}
                     for r in rows(v, "securities/securities") if r.get("combinedDescription")],
    }


def year_of(path: Path) -> int:
    """Steuerjahr laut Datei, nur für Luzern."""
    try:
        with zipfile.ZipFile(path) as z:
            model = json.loads(z.read("header"))["attributes"]["domainModelId"]
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError, OSError) as e:
        raise ETaxError("Das ist keine Exportdatei aus eTax") from e
    if not (m := re.fullmatch(r"com\.riag\.ch\.np\.lu\.(20\d\d)\.\d+", str(model))):
        raise ETaxError("Das ist keine Steuererklärung aus eTax Luzern")
    return int(m[1])


def store(blob: bytes) -> int:
    """Hochgeladenen Export prüfen und beim richtigen Jahr ablegen. Eine ältere Datei desselben Jahres bleibt liegen, die neuste gilt."""
    root = db.DATA / "steuern"
    root.mkdir(mode=0o700, exist_ok=True)
    tmp = root / f"upload-{uuid.uuid4().hex}.tmp"
    try:
        tmp.write_bytes(blob)
        tmp.chmod(0o600)
        year = year_of(tmp)
        _load(tmp, 0)
        folder = root / str(year)
        folder.mkdir(mode=0o700, exist_ok=True)
        tmp.rename(folder / f"{datetime.now():%Y%m%d-%H%M%S}.etax.zip")
        return year
    finally:
        tmp.unlink(missing_ok=True)


@lru_cache(maxsize=8)
def _load(path: Path, _mtime: float) -> dict:
    try:
        with zipfile.ZipFile(path) as z:
            name = f"{json.loads(z.read('header'))['attributes']['dbId']}/content"
            if z.getinfo(name).file_size > MAX_XML:
                raise ETaxError("Die eTax-Datei ist zu gross")
            return summary(values(z.read(name)))
    except (zipfile.BadZipFile, KeyError, ValueError, ElementTree.ParseError, OSError) as e:
        raise ETaxError(f"Die eTax-Datei {path.name} ist nicht lesbar ({type(e).__name__})") from e


def declared(year: int) -> dict | None:
    """Die Steuererklärung dieses Jahres, None ohne Datei."""
    files = sorted((db.DATA / "steuern" / str(year)).glob("*.etax.zip"), key=lambda p: p.stat().st_mtime)
    return _load(files[-1], files[-1].stat().st_mtime) if files else None


def latest() -> int | None:
    """Jahr der neusten Steuererklärung, zu der eine Datei da ist."""
    return max((int(p.parent.name) for p in (db.DATA / "steuern").glob("20[0-9][0-9]/*.etax.zip")), default=None)


def hints(year: int) -> dict[str, str]:
    """Persönliche Hinweise zu einzelnen Zeilen (hinweise.json neben der eTax-Datei), zum Beispiel was das Steueramt geändert hat."""
    path = db.DATA / "steuern" / str(year) / "hinweise.json"
    try:
        return json.loads(path.read_text()) if path.exists() else {}
    except (ValueError, OSError):
        return {}
