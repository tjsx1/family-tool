"""Meldungen an die Android-App. Kein fremder Dienst: die App holt sie hier ab (Push.java), gleich nach einer Zahlung und sonst stündlich."""
import random
import re
import threading
import time
from datetime import datetime, timedelta

from . import budget, db, household, llm, notices, reminders

FIRST_HOURS = 3      # beim ersten Kontakt eines Handys nur das Neuste
KEEP_HOURS = 24      # Älteres wird nicht mehr angezeigt, z. B. nach einem Tag ohne Tailscale
WAIT_SECONDS = 150   # so lange darf das Modell am Spruch schreiben, dann geht die Meldung ohne raus
LATE_HOURS = 12      # so alt darf eine nachgeschickte Zahlung sein
WEEKLY = (6, 18)     # Sonntag, 18 Uhr


def _chf(rp: int, cents=False) -> str:
    return (f"{rp / 100:,.2f}" if cents else f"{round(rp / 100):,}").replace(",", "'")


def add(c, login: str, key: str, channel: str, title: str, text: str, page: str, now: datetime, facts=""):
    c.execute("INSERT OR IGNORE INTO pushes(login,key,channel,title,text,page,at,facts) VALUES (?,?,?,?,?,?,?,?)",
              (login, key, channel, title[:120], text[:300], page, now.isoformat(timespec="seconds"), facts))


def card_state(card: dict) -> str:
    """Gleiche Aussage wie zuoberst in der Übersicht."""
    if card["spent_rp"] is None:
        return "noch keine Einkäufe"
    left = card["allowed_rp"] - card["spent_rp"]
    if left >= 0:
        return f"CHF {_chf(left)} frei bis heute"
    if card["spent_rp"] > card["limit_rp"]:
        return f"Limite um CHF {_chf(card['spent_rp'] - card['limit_rp'])} überschritten"
    day = card["ok_from"]
    return f"CHF {_chf(-left)} zu viel" + (f", wieder im Plan ab {day[8:]}.{day[5:7]}." if day else "")


def payment(c, login: str, key: str, now: datetime):
    """Nach einer neuen Zahlungsmeldung. Zusammengelegte und verworfene geben keine Meldung, sonst käme alles doppelt."""
    n = c.execute("SELECT * FROM notices WHERE login=? AND key=?", (login, key)).fetchone()
    if not n or n["status"] not in ("booked", "check") or now - datetime.fromisoformat(n["at"]) > timedelta(hours=LATE_HOURS):
        return
    name, amount = n["description"].split(";")[0] or n["title"], f"CHF {_chf(n['amount_rp'], True)}" if n["amount_rp"] else ""
    how, page = ("Tippe hier und sag es mir im Chat.", "chatfrage") if llm.URL else ("Tippe hier zum Zuordnen.", "meldungen")
    if n["status"] == "check" and notices.AGAIN in n["reason"]:
        return add(c, login, f"zahlung-{n['id']}", "offen", f"Zweimal bezahlt? · {amount}", f"{name}: {n['reason']}. {how}", page, now)
    if n["status"] == "check":
        return add(c, login, f"zahlung-{n['id']}", "offen", " · ".join(filter(None, ("Was war das?", amount))), f"{name} um {n['at'][11:16]}. {how}", page, now)   # nur Buchstaben, sonst öffnet die App die Seite nicht
    card = next((x for x in budget.pace(c, now.date())["cards"] if x["name"].casefold() == n["account"].casefold()), None)
    text = f"{card['name']}: {card_state(card)}" if card else "Gebucht" if n["account"] else "Gebucht. Von welchem Konto? Bitte einmal zuordnen"
    add(c, login, f"zahlung-{n['id']}", "zahlung", f"{'+' if n['inflow'] else ''}{amount} · {name}", text, "karten" if card else "buchungen" if n["account"] else "meldungen", now,
        "" if n["inflow"] or SERIOUS.search(name) else _facts(c, n, name, card, now))


def _facts(c, n, name: str, card: dict | None, now: datetime) -> str:
    at = datetime.fromisoformat(n["at"])
    tx = c.execute("SELECT t.merchant_key, c.name AS cat FROM transactions t LEFT JOIN categories c ON c.id=t.category_id WHERE t.id=?", (n["tx_id"],)).fetchone()
    if not tx or tx["cat"] == "Gesundheit":
        return ""
    visits = c.execute("SELECT COUNT(*) FROM transactions WHERE merchant_key=? AND amount_rp>0 AND date BETWEEN ? AND ?",
                       (tx["merchant_key"], (at - timedelta(days=30)).date().isoformat(), at.date().isoformat())).fetchone()[0]
    left = card["allowed_rp"] - (card["spent_rp"] or 0) if card else None
    return "\n".join(filter(None, (
        f"Händler: {name}", next((f"Das ist: {what}" for word, what in {**KNOWN, **household.get(c)["known"]}.items() if word in name.casefold()), ""), tx["cat"] and f"Kategorie: {tx['cat']}", "Einkauf: " + ("Kleinigkeit" if n["amount_rp"] < 1500 else "normal" if n["amount_rp"] < 10000 else "gross"),
        f"Zeit: {DAYS[at.weekday()]} {'Morgen' if 5 <= at.hour < 11 else 'Mittag' if 11 <= at.hour < 14 else 'Nachmittag' if 14 <= at.hour < 17 else 'Abend' if 17 <= at.hour < 22 else 'spät in der Nacht'}",
        "Häufigkeit: " + ("zum ersten Mal seit langem" if visits <= 1 else "ab und zu" if visits <= 3 else "Stammkunde"),
        left is not None and ("Kreditkarte: im Plan" if left >= 0 else "Kreditkarte: zu viel ausgegeben"))))


JOKE = """Du bist der fiese beste Freund, der jede Kartenzahlung mitbekommt und sofort einen Spruch dazu drückt. Per Du, als kurze Handy-Nachricht.
Schreib zuerst fünf verschiedene Sprüche zu diesem Kauf, dann wähl den besten. Der beste ist der, bei dem man sofort lacht und sich ertappt fühlt, weil es jeder von sich kennt.
So funktioniert ein guter Spruch:
- Er trifft eine wahre, alltägliche Beobachtung zu genau diesem Laden: was man dort wirklich macht, sich einredet oder am Ende heimträgt.
- Man versteht ihn beim ersten Lesen. Normale gesprochene Sprache, kein Rätsel, keine Poesie, keine sprechenden Gegenstände.
- Ein Satz, höchstens zwei, zusammen höchstens 110 Zeichen. Das Überraschende steht am Schluss.
Ton: frech und gemein zum Kauf, aber nie zur Person. Keine Schimpfwörter, kein Emoji, nichts Nettes hinterher.
Beispiele für den Ton (nicht kopieren):
- Für eine Schraube rein, mit dem halben Laden raus. Die Schraube fehlt natürlich.
- Noch ein Spiel für den Friedhof der ungestarteten Downloads.
- Die Kantine benennt bald einen Stuhl nach dir. Bezahlt hast du ihn ja schon.
Regeln: Die Angaben sind Hintergrund, zähl sie nicht auf. Tageszeit, Kreditkarte und Häufigkeit nur, wenn der Spruch dadurch besser wird. «Schon wieder» nur bei «ab und zu» oder «Stammkunde». Keine Ziffern, Zahlen oder Beträge. Schweizer Hochdeutsch, ss statt ß.
Tabu: Körper, Gewicht, Essmenge, Gesundheit, Psyche, Alkohol, Kinder, Beziehung, Herkunft, echte Geldnot."""
KNOWN = {"sumup": "Kartenterminal eines kleinen Geschäfts, welches ist unbekannt"}
COUNTED = re.compile(r"\d|\b(zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn)\s?mal|\b(dritte|vierte|fünfte|sechste|siebte|achte|neunte|zehnte)\w*\s+mal", re.I)
DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
# Bei Arzt, Apotheke oder Bestattung ist niemandem nach Sprüchen.
SERIOUS = re.compile(r"apothek|pharma|arzt|ärzt|praxis|spital|klinik|hospital|zahn|dental|medi[zc]|therap|optik|bestatt|friedhof|spende|krebsliga|beratung", re.I)


def joke(facts: str) -> str:
    """Ein Spruch vom lokalen Gemma, sonst leer. Die Zahlen in der Meldung kommen immer vom Code, darum sind Ziffern hier verboten."""
    line = {"type": "string", "maxLength": 160}
    # Die Entwürfe vor dem Spruch ersetzen das Nachdenken: Gemma wählt aus fünf den besten.
    schema = {"type": "object", "required": ["entwuerfe", "spruch"], "properties": {
        "entwuerfe": {"type": "array", "minItems": 5, "maxItems": 5, "items": line}, "spruch": line}}
    for _ in range(2):
        try:
            text = llm.ask_json(JOKE, facts, schema, max_tokens=900, temperature=1.0, timeout=40, think=False, url=llm.JOKE_URL, model=llm.JOKE_MODEL)["spruch"]
        except (llm.LLMError, KeyError, TypeError):
            continue
        text = " ".join(str(text).replace("ß", "ss").replace("„", "«").replace("“", "»").replace("`", "").split()).strip('" ')
        if re.fullmatch(r"«[^«»]*»", text):   # ganz in Anführungszeichen; «Nur schnell Milch.» am Anfang bleibt
            text = text[1:-1]
        if text and len(text) <= 170 and not COUNTED.search(text):
            return text
    return ""   # zweimal nichts Brauchbares: die Meldung kommt ohne Spruch


def weekly(c, login: str, now: datetime):
    day, hour = WEEKLY
    due = (now - timedelta(days=(now.weekday() - day) % 7)).replace(hour=hour, minute=0, second=0, microsecond=0)
    if not timedelta(0) <= now - due < timedelta(hours=LATE_HOURS + 6):
        return
    if cards := budget.pace(c, now.date())["cards"]:
        add(c, login, f"woche-{due:%Y-%m-%d}", "woche", "Stand der Kreditkarten", "\n".join(f"{x['name']}: {card_state(x)}" for x in cards), "uebersicht", now)


_writing: set[int] = set()
_lock = threading.Lock()


def write(pid: int):
    """Schreibt den Spruch zu einer Meldung. Läuft im Hintergrund, das Handy fragt so lange nach."""
    with _lock:
        if pid in _writing:
            return
        _writing.add(pid)
    try:
        with db.session() as c:
            row = c.execute("SELECT facts FROM pushes WHERE id=?", (pid,)).fetchone()
        if not row or not row["facts"]:
            return
        line = joke(row["facts"])   # ohne offene Verbindung, das kann über eine Minute dauern
        with db.session() as c:     # facts ist leer, wenn die Meldung inzwischen ohne Spruch raus ist
            c.execute("UPDATE pushes SET text=?||text, facts='' WHERE id=? AND facts<>''", (f"{line}\n" if line else "", pid))
    finally:
        with _lock:
            _writing.discard(pid)


def write_open(login: str):
    """Nach einer Zahlung: alle Meldungen dieser Person, denen der Spruch noch fehlt."""
    with db.session() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM pushes WHERE login=? AND facts<>'' ORDER BY id DESC LIMIT 3", (login,))]
    for pid in ids:
        write(pid)


def fetch(login: str, after: int, now: datetime) -> dict:
    """after = letzte gezeigte Nummer. Negativ: das Handy fragt zum ersten Mal, dann kommt nur, was in den letzten Stunden war.

    pending: Gemma schreibt noch, bitte gleich nochmals fragen. Geliefert wird nur bis vor diese Meldung, sonst ginge sie verloren."""
    with db.session() as c:
        c.execute("DELETE FROM pushes WHERE at<?", ((now - timedelta(days=30)).isoformat(),))
        if after >= 0:
            weekly(c, login, now)
            for key, title, text in reminders.messages(c, now):
                add(c, login, key, "offen", title, text, "erinnerungen", now)
        c.execute("UPDATE pushes SET facts='' WHERE login=? AND facts<>'' AND at<?", (login, (now - timedelta(seconds=WAIT_SECONDS)).isoformat(timespec="seconds")))
        rows = [dict(r) for r in c.execute("SELECT * FROM pushes WHERE login=? AND id>? AND at>=? ORDER BY id DESC LIMIT 10",
                                           (login, after, (now - timedelta(hours=KEEP_HOURS if after >= 0 else FIRST_HOURS)).isoformat()))][::-1]
        last = c.execute("SELECT MAX(id) FROM pushes WHERE login=?", (login,)).fetchone()[0] or 0
    wait = next((r["id"] for r in rows if r["facts"]), None)
    if wait:
        threading.Thread(target=write, args=(wait,), daemon=True).start()   # nach einem Neustart schreibt sonst niemand mehr
        rows, last = [r for r in rows if r["id"] < wait], wait - 1
    return {"last": last, "pending": bool(wait), "items": [{k: r[k] for k in ("id", "channel", "title", "text", "page")} for r in rows]}


def fetch_patiently(login: str, after: int) -> dict:
    """Für App-Version 6, die nur einmal fragt und höchstens 30 Sekunden wartet."""
    end = time.monotonic() + 25
    while (got := fetch(login, after, datetime.now()))["pending"] and time.monotonic() < end:
        time.sleep(1)
    if got["pending"]:
        with db.session() as c:
            c.execute("UPDATE pushes SET facts='' WHERE login=?", (login,))
        got = fetch(login, after, datetime.now())
    return got
