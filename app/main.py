import hashlib
import json
import logging
import os
import re
from collections import Counter
from contextlib import asynccontextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, Depends, FastAPI, Form, HTTPException, Query, Request, UploadFile
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError, model_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import budget, chat, contracts, db, docs, eaters, emergency, etax, forecast, household, llm, notices, oil, pushes, parsing, power, receipts, reminders, scan, subs, suggest, tax, taxcalc, taxguide
from . import month as monthview

log = logging.getLogger("family")
MAX_UPLOAD = 20 * 1024 * 1024
MAX_PDF = 50 * 1024 * 1024
MAX_ETAX = 200 * 1024 * 1024   # samt allen Belegen
HOSTS = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",")
USERS = {u.strip().casefold() for u in os.environ.get("ALLOWED_USERS", "").split(",") if u.strip()}


@asynccontextmanager
async def lifespan(_):
    db.init()
    yield


app = FastAPI(title="Family Tool", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def same_origin(request: Request, call_next):
    """Kein Login, also darf wenigstens keine fremde Webseite im Browser hier etwas auslösen."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).netloc != request.headers.get("host"):
        return JSONResponse({"detail": "Fremde Herkunft abgelehnt"}, 403)
    return await call_next(request)


@app.middleware("http")
async def only_family(request: Request, call_next):
    """Über Tailscale nur die erlaubten Konten: `tailscale serve` setzt den Namen und überschreibt mitgeschickte Werte.

    Ohne Proxy-Header kommt die Anfrage vom Rechner selbst (Port nur auf 127.0.0.1). Leere Liste: über den Proxy niemand."""
    h = request.headers
    proxied = any(k.startswith(("tailscale-", "x-forwarded-")) for k in h.keys())
    if proxied and h.get("tailscale-user-login", "").casefold() not in USERS:
        return Response("Kein Zugriff: Dieses Tailscale-Konto ist für das Family Tool nicht freigegeben.", 403, media_type="text/plain; charset=utf-8")
    return await call_next(request)


app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)


def con():
    with db.session() as c:
        yield c


Con = Annotated[object, Depends(con, scope="function")]
Month = Annotated[str, Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")]
Kind = Literal["purchase", "credit", "fee", "payment", "income", "transfer"]
Source = Literal["card", "bank"]
SPENDING = ("purchase", "credit", "fee")  # nur diese Arten haben eine Kategorie
MAX_RP = 1_000_000_000


def changed(cur):
    if not cur.rowcount:
        raise HTTPException(404, "Eintrag nicht gefunden")


def check_category(c, cid):
    if cid is not None and not c.execute("SELECT 1 FROM categories WHERE id=?", (cid,)).fetchone():
        raise HTTPException(422, "Kategorie gibt es nicht mehr")


# ---------- Übersicht & Kategorien ----------

@app.get("/api/summary")
def get_summary(c: Con, month: Annotated[str, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")]):
    return budget.summary(c, month)


@app.get("/api/month")
def get_month(c: Con, month: Annotated[str, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")]):
    return monthview.view(c, month, date.today())


@app.get("/api/eaters")
def get_eaters(c: Con, months: Literal["0", "3", "12"] = "3", card: str = Query("", max_length=100)):
    return eaters.report(c, date.today(), int(months), card)


@app.get("/api/income")
def income(c: Con, month: Annotated[str, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")]):
    return budget.income_details(c, month)


class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    budget_rp: int | None = Field(None, ge=0, le=MAX_RP)


@app.get("/api/categories")
def categories(c: Con):
    return [dict(r) for r in c.execute("SELECT * FROM categories ORDER BY name")]


def name_free(c, name, own=0):
    if c.execute("SELECT 1 FROM categories WHERE name=? AND id<>?", (name, own)).fetchone():
        raise HTTPException(409, "Diese Kategorie gibt es schon")


@app.post("/api/categories")
def add_category(c: Con, b: CategoryIn):
    name_free(c, b.name)
    return {"id": c.execute("INSERT INTO categories(name,budget_rp) VALUES (?,?)", (b.name, b.budget_rp)).lastrowid}


@app.put("/api/categories/{cid}")
def put_category(c: Con, cid: int, b: CategoryIn):
    name_free(c, b.name, cid)
    changed(c.execute("UPDATE categories SET name=?, budget_rp=? WHERE id=?", (b.name, b.budget_rp, cid)))


@app.delete("/api/categories/{cid}")
def del_category(c: Con, cid: int):
    changed(c.execute("DELETE FROM categories WHERE id=?", (cid,)))


class BalanceIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    kind: Literal["bank", "card"]
    amount_rp: int = Field(ge=-MAX_RP, le=MAX_RP)


@app.get("/api/cash")
def get_cash(c: Con):
    return budget.cash(c, date.today())


@app.put("/api/balances")
def put_balance(c: Con, b: BalanceIn):
    c.execute("INSERT INTO balances(name,kind,amount_rp,as_of) VALUES (?,?,?,?) ON CONFLICT(name) DO UPDATE SET "
              "kind=excluded.kind, amount_rp=excluded.amount_rp, as_of=excluded.as_of",
              (b.name.strip(), b.kind, b.amount_rp, date.today().isoformat()))
    notices.stand_set(c, b.name.strip())


@app.delete("/api/balances/{bid}")
def del_balance(c: Con, bid: int):
    changed(c.execute("DELETE FROM balances WHERE id=?", (bid,)))


class CardIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    limit_rp: int = Field(ge=0, le=MAX_RP)
    from_month: str = Field(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")


@app.get("/api/cards")
def get_cards(c: Con):
    return [dict(r) for r in c.execute("SELECT * FROM cards ORDER BY name")]


@app.get("/api/pace")
def get_pace(c: Con):
    return budget.pace(c, date.today())


@app.put("/api/cards")
def put_card(c: Con, b: CardIn):
    """Anlegen oder Limite ändern; der Name ist derselbe wie beim Import der Karte."""
    c.execute("INSERT INTO cards(name,limit_rp,from_month) VALUES (?,?,?) ON CONFLICT(name) DO UPDATE SET "
              "limit_rp=excluded.limit_rp, from_month=excluded.from_month", (b.name.strip(), b.limit_rp, b.from_month))


@app.delete("/api/cards/{cid}")
def del_card(c: Con, cid: int):
    changed(c.execute("DELETE FROM cards WHERE id=?", (cid,)))


# ---------- Lohn & Fixkosten ----------

class RecurringIn(BaseModel):
    kind: Literal["income", "expense"]
    name: str = Field(min_length=1, max_length=100)
    person: str = Field("", max_length=60)
    amount_rp: int = Field(gt=0, le=MAX_RP)
    interval: Literal["monthly", "quarterly", "fourmonthly", "semiannual", "yearly", "once"]
    due_month: int = Field(1, ge=1, le=12)
    start_month: Month
    end_month: Month | None = None
    category_id: int | None = None
    match_text: str = Field("", max_length=100)
    note: str = Field("", max_length=500)
    is_sub: bool = False
    doc_id: int | None = None
    match_amount: bool = False
    pensum: int | None = Field(None, ge=1, le=100)
    allowance_rp: int = Field(0, ge=0, le=MAX_RP)
    extra_rp: int = Field(0, ge=0, le=MAX_RP)
    extra_month: int = Field(12, ge=1, le=12)
    car: str = Field("", max_length=60)
    loan_rp: int = Field(0, ge=0, le=MAX_RP)
    loan_interest: bool = False

    @model_validator(mode="after")
    def order(self):
        if self.end_month and self.end_month < self.start_month:
            raise ValueError("Ende liegt vor dem Beginn")
        if self.allowance_rp > self.amount_rp:
            raise ValueError("Die Zulagen sind im Monatsbetrag enthalten und können nicht höher sein")
        return self


FIELDS = list(RecurringIn.model_fields)


def insert_recurring(c, data: dict) -> int:
    return c.execute(f"INSERT INTO recurring({','.join(FIELDS)}) VALUES ({','.join(':' + f for f in FIELDS)})",
                     data).lastrowid


@app.get("/api/recurring")
def recurring(c: Con):
    return [{**dict(r), "monthly_rp": round(budget.monthly_share(r)), "loan": budget.loan(c, r),
             "doc_url": tax.link(r["doc_id"]) if r["doc_id"] else None}
            for r in budget.recurring(c)]


@app.post("/api/recurring")
def add_recurring(c: Con, b: RecurringIn):
    check_category(c, b.category_id)
    return {"id": insert_recurring(c, b.model_dump())}


@app.put("/api/recurring/{rid}")
def put_recurring(c: Con, rid: int, b: RecurringIn):
    check_category(c, b.category_id)
    changed(c.execute(f"UPDATE recurring SET {','.join(f'{f}=:{f}' for f in FIELDS)} WHERE id=:id",
                      {**b.model_dump(), "id": rid}))


class AmountChange(BaseModel):
    from_month: Month
    amount_rp: int = Field(gt=0, le=MAX_RP)
    doc_id: int | None = None


@app.post("/api/recurring/{rid}/change")
def change_recurring(c: Con, rid: int, b: AmountChange):
    """Neuer Betrag ab Monat X: alter Posten endet im Vormonat, damit vergangene Monate stimmen."""
    old = next((r for r in budget.recurring(c) if r["id"] == rid), None)
    if not old:
        raise HTTPException(404, "Eintrag nicht gefunden")
    if old["interval"] == "once" or b.from_month <= old["start_month"] or (
            old["end_month"] and b.from_month > old["end_month"]):
        raise HTTPException(422, "Der Monat muss nach dem Beginn und innerhalb der Laufzeit liegen")
    c.execute("UPDATE recurring SET end_month=? WHERE id=?", (budget.add_months(b.from_month, -1), rid))
    data = {**{f: old[f] for f in FIELDS}, "start_month": b.from_month, "amount_rp": b.amount_rp, "doc_id": b.doc_id or old["doc_id"]}
    # Der neue Lohn gilt für das Pensum, das dann läuft. Spätere Pensumsänderungen wandern mit.
    if old["steps"] and (now := budget.pensum_at(old, b.from_month)):
        data.update(pensum=now, extra_rp=round(old["extra_rp"] * now / old["pensum"]))
    new = insert_recurring(c, data)
    c.execute("DELETE FROM pensum_steps WHERE recurring_id=? AND from_month=? AND pensum>0", (rid, b.from_month))
    c.execute("UPDATE pensum_steps SET recurring_id=? WHERE recurring_id=? AND from_month>=?", (new, rid, b.from_month))
    return {"id": new}


class PensumStep(BaseModel):
    from_month: Month
    pensum: int = Field(ge=0, le=100)


@app.put("/api/recurring/{rid}/pensum")
def put_pensum(c: Con, rid: int, b: PensumStep):
    """Neues Pensum ab Monat X. Der erfasste Lohn bleibt stehen, darum lässt es sich jederzeit zurücknehmen."""
    r = c.execute("SELECT * FROM recurring WHERE id=?", (rid,)).fetchone()
    if not r:
        raise HTTPException(404, "Eintrag nicht gefunden")
    if r["kind"] != "income" or r["interval"] != "monthly" or not r["pensum"]:
        raise HTTPException(422, "Das geht nur bei einem Monatslohn mit erfasstem Pensum")
    if b.from_month <= r["start_month"] or (r["end_month"] and b.from_month > r["end_month"]):
        raise HTTPException(422, "Der Monat muss nach dem Beginn und innerhalb der Laufzeit liegen")
    c.execute("INSERT OR REPLACE INTO pensum_steps VALUES (?,?,?)", (rid, b.from_month, b.pensum))


@app.delete("/api/recurring/{rid}/pensum/{from_month}")
def del_pensum(c: Con, rid: int, from_month: str):
    changed(c.execute("DELETE FROM pensum_steps WHERE recurring_id=? AND from_month=?", (rid, from_month)))


@app.delete("/api/recurring/{rid}")
def del_recurring(c: Con, rid: int):
    changed(c.execute("DELETE FROM recurring WHERE id=?", (rid,)))


@app.get("/api/suggestions")
def suggestions(c: Con):
    return suggest.suggestions(c)


class Dismiss(BaseModel):
    kind: Literal["income", "expense"]
    key: str = Field(min_length=1, max_length=200)


@app.post("/api/suggestions/dismiss")
def dismiss(c: Con, b: Dismiss):
    c.execute("INSERT OR IGNORE INTO dismissed VALUES (?,?)", (b.kind, b.key))


# ---------- Verträge aus Paperless, Prognose ----------

@app.get("/api/contracts")
def list_contracts(c: Con, q: Annotated[str, Query(max_length=100)] = ""):
    used = {r["doc_id"] for r in c.execute("SELECT doc_id FROM recurring WHERE doc_id IS NOT NULL")}
    try:
        return [{**d, "used": d["id"] in used} for d in contracts.search(q)]
    except tax.PaperlessError as e:
        raise HTTPException(502, str(e)) from e


@app.post("/api/contracts/{doc_id}/read")
def read_contract(doc_id: int):
    with db.session() as c:
        cats = {r["name"]: r["id"] for r in c.execute("SELECT * FROM categories")}
    # Ohne offene DB-Verbindung: das Modell braucht einige Sekunden.
    try:
        found = contracts.read(doc_id, cats)
    except (tax.PaperlessError, llm.LLMError) as e:
        raise HTTPException(502, str(e)) from e
    with db.session() as c:
        hints = contracts.link_hints(c, found["name"], found["amount_rp"], doc_id, found["numbers"])
    if found["amount_rp"] and (found["start_month"] or "") > (hints.get("last_paid") or "9999")[:7]:
        # Rechnung für eine Periode nach der letzten Zahlung: sie ist aktueller als der Kontoauszug.
        for k in ("amount_rp", "due_month"):
            hints.pop(k, None)
    if hints.get("amount_rp") and found["amount_rp"] and hints["amount_rp"] != found["amount_rp"]:
        found["warnings"] = [f"Im Dokument stehen {found['amount_rp'] / 100:.2f}, zuletzt bezahlt hast du {hints['amount_rp'] / 100:.2f}. "
                             "Eingetragen ist der bezahlte Betrag."]
    return {**found, **hints}


@app.get("/api/contracts/{doc_id}/file")
def contract_file(doc_id: int):
    """PDF direkt aus Paperless, ohne dessen Login. Wer das Tool erreicht, kann also jedes Dokument lesen (so gewünscht)."""
    try:
        data, kind = contracts.file(doc_id)
    except tax.PaperlessError as e:
        raise HTTPException(502, str(e)) from e
    if kind not in ("application/pdf", "image/jpeg", "image/png"):
        raise HTTPException(415, "Dieses Dokument lässt sich hier nicht anzeigen.")
    return Response(data, media_type=kind, headers={"X-Content-Type-Options": "nosniff", "Content-Disposition": "inline"})


@app.get("/api/docs")
def get_docs():
    try:
        return docs.overview()
    except tax.PaperlessError as e:
        raise HTTPException(502, str(e)) from e


@app.get("/api/docs/search")
def search_docs(q: Annotated[str, Query(max_length=200)]):
    try:
        return docs.search(q)
    except tax.PaperlessError as e:
        raise HTTPException(502, str(e)) from e


@app.get("/api/docs/{doc_id}/thumb")
def doc_thumb(doc_id: int):
    try:
        data, kind = docs.thumb(doc_id)
    except tax.PaperlessError as e:
        raise HTTPException(502, str(e)) from e
    if kind not in ("image/webp", "image/png", "image/jpeg"):
        raise HTTPException(415, "Keine Vorschau vorhanden")
    return Response(data, media_type=kind, headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400"})


class DocLink(BaseModel):
    doc_id: int | None


@app.put("/api/recurring/{rid}/doc")
def link_doc(c: Con, rid: int, b: DocLink):
    changed(c.execute("UPDATE recurring SET doc_id=? WHERE id=?", (b.doc_id, rid)))


@app.get("/api/forecast")
def get_forecast(c: Con):
    return forecast.forecast(c, date.today())


@app.get("/api/power")
def get_power():
    if not power.URL:
        return None
    try:
        return power.overview(power.daily(), datetime.now())
    except power.PowerError as e:
        raise HTTPException(503, str(e)) from e


# ---------- Steuern ----------

@app.get("/api/tax")
def tax_overview(year: Annotated[int | None, Query(ge=2000, le=2099)] = None):
    try:
        res = tax.overview(tax.fetch(), year)
    except tax.PaperlessError as e:
        raise HTTPException(502, str(e)) from e
    try:
        last = etax.declared(res["year"] - 1) if res["year"] else None
    except etax.ETaxError:
        last = None
    for s in res["sections"] if last else []:   # Stellen, die schon im Vorjahr aufgehört haben, geben keinen Lohnausweis mehr
        if s["key"] == "lohn":
            s["missing"] = [d for d in s["missing"] if not taxguide.ended(d["title"], last)]
    return {**res, "missing_count": sum(len(s["missing"]) for s in res["sections"])}


class TaxInputs(BaseModel):
    kids: int = Field(ge=0, le=12)
    upkeep: int = Field(ge=0, le=1_000_000)
    rental: int = Field(ge=0, le=1_000_000)
    interest: int = Field(ge=0, le=1_000_000)
    pillar_1: int = Field(ge=0, le=100_000)
    pillar_2: int = Field(ge=0, le=100_000)
    km_1: int = Field(ge=0, le=200_000)
    meals_1: int = Field(ge=0, le=3_200)
    days_2: int = Field(ge=0, le=260)
    km_day_2: int = Field(ge=0, le=1_000)
    childcare: int = Field(ge=0, le=200_000)
    other_income: int = Field(ge=0, le=1_000_000)
    prepaid: int = Field(ge=0, le=1_000_000)
    wealth: int = Field(0, ge=0, le=100_000_000)


@app.get("/api/taxcalc")
def get_taxcalc(c: Con, sim: Annotated[str, Query(pattern=r"^(\d+:20\d\d-(0[1-9]|1[0-2]):(100|\d{1,2})(,\d+:20\d\d-(0[1-9]|1[0-2]):(100|\d{1,2}))*)?$", max_length=300)] = ""):
    """sim = ausprobierte Pensen «Lohn-ID:Monat:Prozent», durch Komma getrennt."""
    steps = [(int(r), m, int(p)) for r, m, p in (x.split(":") for x in sim.split(",") if x)]
    return taxcalc.overview(c, date.today(), steps)


@app.put("/api/taxcalc/{year}")
def put_taxcalc(c: Con, year: int, b: TaxInputs):
    if not 2025 <= year <= 2060:
        raise HTTPException(422, "Dieses Jahr geht nicht")
    c.execute("INSERT OR REPLACE INTO tax_inputs VALUES (?,?)", (year, json.dumps(b.model_dump())))


@app.get("/api/taxguide")
def get_taxguide(c: Con):
    """Für das Jahr nach der letzten vorhandenen Steuererklärung."""
    if (last := etax.latest()) is None:
        return None
    year = last + 1
    try:
        docs = tax.overview(tax.fetch(), year)
    except tax.PaperlessError:
        docs = None
    try:
        return taxguide.view(c, year, date.today(), docs)
    except etax.ETaxError as e:
        raise HTTPException(422, str(e)) from e


@app.post("/api/taxguide/file")
def put_etax(file: UploadFile):
    blob = file.file.read(MAX_ETAX + 1)
    if len(blob) > MAX_ETAX:
        raise HTTPException(413, "Datei ist grösser als 200 MB")
    try:
        return {"year": etax.store(blob)}
    except etax.ETaxError as e:
        raise HTTPException(422, str(e)) from e


class DoneIn(BaseModel):
    done: bool


@app.put("/api/taxguide/{year}/{key}")
def put_taxdone(c: Con, year: int, key: str, b: DoneIn):
    if key not in taxguide.STEPS or not 2025 <= year <= 2099:
        raise HTTPException(404, "Schritt nicht gefunden")
    c.execute("INSERT OR IGNORE INTO tax_done VALUES (?,?)" if b.done else "DELETE FROM tax_done WHERE year=? AND key=?", (year, key))


@app.get("/api/upkeep/{year}")
def get_upkeep(c: Con, year: int):
    try:
        last = etax.declared(year - 1)
    except etax.ETaxError:
        last = None
    return taxguide.upkeep(c, year, last)


class UpkeepIn(BaseModel):
    counts: bool | None


@app.put("/api/upkeep/{tx_id}")
def put_upkeep(c: Con, tx_id: int, b: UpkeepIn):
    if not c.execute("SELECT 1 FROM transactions WHERE id=?", (tx_id,)).fetchone():
        raise HTTPException(404, "Buchung nicht gefunden")
    if b.counts is None:
        c.execute("DELETE FROM upkeep WHERE tx_id=?", (tx_id,))
    else:
        save_upkeep(c, tx_id, b.counts)


def save_upkeep(c, tx_id: int, counts: bool) -> None:
    """Liegt ein eingeordneter Beleg vor, zählt nur der Teil, den der Katalog zulässt. Wer trotz Anteil 0 auf «Zählt» drückt, meint den ganzen Betrag."""
    t = c.execute("SELECT amount_rp, date FROM transactions WHERE id=?", (tx_id,)).fetchone()
    r = receipts.matched(c, int(t["date"][:4]))[0].get(tx_id) if counts else None
    part = receipts.deductible(r["items"], t["amount_rp"]) if r else 0
    c.execute("INSERT OR REPLACE INTO upkeep(tx_id,counts,deduct_rp) VALUES (?,?,?)", (tx_id, int(counts), part if 0 < part < t["amount_rp"] else None))


@app.post("/api/upkeep/{year}/read")
def read_receipts(tasks: BackgroundTasks, year: int):
    """Neue Hausbelege aus Paperless im Hintergrund einordnen."""
    if not 2025 <= year <= 2099:
        raise HTTPException(404, "Jahr nicht gefunden")
    if tax.TOKEN and receipts.start():
        tasks.add_task(receipts.scan, year)
    return {"reading": receipts.state["reading"]}


@app.get("/api/unterhalt")
def get_catalog():
    return receipts.CATALOG


class CodeIn(BaseModel):
    code: str = Field(max_length=40)


@app.put("/api/receipts/{doc_id}/{index}")
def put_receipt(c: Con, doc_id: int, index: int, b: CodeIn):
    """Position von Hand einem anderen Eintrag im Katalog zuordnen. Zählt die Zahlung schon, gilt sofort der neue Anteil."""
    r = c.execute("SELECT year, items FROM receipts WHERE doc_id=?", (doc_id,)).fetchone()
    items = json.loads(r["items"]) if r else []
    if not 0 <= index < len(items):
        raise HTTPException(404, "Position nicht gefunden")
    if b.code != receipts.NONE and b.code not in receipts.BY_CODE:
        raise HTTPException(422, "Diesen Eintrag gibt es im Katalog nicht")
    items[index] |= {"code": b.code, "question": "", "why": "Von Hand zugeordnet"}
    c.execute("UPDATE receipts SET items=? WHERE doc_id=?", (json.dumps(items, ensure_ascii=False), doc_id))
    tx = next((t for t, x in receipts.matched(c, r["year"])[0].items() if x["doc_id"] == doc_id), None)
    if tx and c.execute("SELECT 1 FROM upkeep WHERE tx_id=? AND counts=1", (tx,)).fetchone():
        amount = c.execute("SELECT amount_rp FROM transactions WHERE id=?", (tx,)).fetchone()[0]
        save_upkeep(c, tx, receipts.deductible(items, amount) > 0)


# ---------- Abos ----------

class SubscriptionIn(BaseModel):
    merchant_key: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=100)
    interval: Literal["monthly", "quarterly", "semiannual", "yearly"]
    status: Literal["active", "cancelled", "ignored"]
    ends_on: date | None = None
    person: str = Field("", max_length=60)
    is_sub: bool = True

    @model_validator(mode="after")
    def end(self):
        if self.status == "cancelled" and not self.ends_on:
            raise ValueError("Bitte angeben, ab wann das Abo nicht mehr läuft")
        if self.status != "cancelled":
            self.ends_on = None
        return self


@app.get("/api/subscriptions")
def subscriptions(c: Con):
    return subs.overview(c, date.today())


@app.get("/api/merchants")
def merchants(c: Con):
    return subs.merchants(c)


@app.put("/api/subscriptions")
def put_subscription(c: Con, b: SubscriptionIn):
    if not c.execute("SELECT 1 FROM transactions WHERE merchant_key=? UNION "
                     "SELECT 1 FROM subscriptions WHERE merchant_key=?", (b.merchant_key,) * 2).fetchone():
        raise HTTPException(404, "Zu diesem Händler gibt es keine Buchungen")
    c.execute("INSERT INTO subscriptions(merchant_key,name,interval,status,ends_on,person,is_sub) "
              "VALUES (:merchant_key,:name,:interval,:status,:ends_on,:person,:is_sub) ON CONFLICT(merchant_key) DO UPDATE SET "
              "name=excluded.name, interval=excluded.interval, status=excluded.status, ends_on=excluded.ends_on, "
              "person=excluded.person, is_sub=excluded.is_sub", b.model_dump(mode="json"))


# ---------- Buchungen ----------

class TxIn(BaseModel):
    date: date
    description: str = Field(min_length=1, max_length=200)
    amount_rp: int = Field(ge=-MAX_RP, le=MAX_RP)
    kind: Kind = "purchase"
    category_id: int | None = None


def insert_tx(c, t: TxIn, import_id=None, locked=0):
    c.execute("INSERT INTO transactions(import_id,date,description,merchant_key,amount_rp,kind,category_id,"
              "category_locked) VALUES (?,?,?,?,?,?,?,?)",
              (import_id, t.date.isoformat(), t.description, parsing.merchant_key(t.description), t.amount_rp,
               t.kind, t.category_id, locked))


def replace_tx(c, t: TxIn, import_id: int, nid: int, tid: int):
    """Die echte Buchung übernimmt die Zeile der vorläufigen. Was von Hand zugeordnet wurde, bleibt."""
    old = c.execute("SELECT * FROM transactions WHERE id=?", (tid,)).fetchone()
    keep = old["category_locked"] and not t.learn
    c.execute("UPDATE transactions SET import_id=?, date=?, description=?, merchant_key=?, kind=?, category_id=?, category_locked=? WHERE id=?",
              (import_id, t.date.isoformat(), t.description, parsing.merchant_key(t.description), old["kind"] if keep else t.kind,
               old["category_id"] if keep else t.category_id, int(keep or t.learn), tid))
    c.execute("UPDATE notices SET status='done', balance_id=NULL, delta_rp=0 WHERE id=?", (nid,))


@app.get("/api/transactions")
def transactions(c: Con, month: Annotated[str, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")]):
    items = c.execute("SELECT * FROM recurring").fetchall()
    by_kind = {k: [i for i in items if i["kind"] == k] for k in ("income", "expense")}
    own = budget.subscription_names(c)
    bill_ids, bill_cat = budget.open_bills(c)
    out = []
    for t in c.execute("SELECT t.*, COALESCE(i.account, n.account) AS account, i.source, n.id IS NOT NULL AS provisional FROM transactions t "
                       "LEFT JOIN imports i ON i.id=t.import_id LEFT JOIN notices n ON n.tx_id=t.id AND n.status='booked' "
                       "WHERE substr(t.date,1,7) IN (?,?) ORDER BY t.date DESC, t.id", (month, budget.add_months(month, 1))):
        # Kartenrechnungen stehen in dem Monat, für den sie gelten, nicht am Zahltag.
        if (budget.bill_month(t) if t["id"] in bill_ids else t["date"][:7]) != month:
            continue
        if t["id"] in bill_ids:
            out.append({**dict(t), "kind": "purchase" if t["amount_rp"] > 0 else "credit", "category_id": bill_cat, "fixed_name": None, "open_bill": True})
            continue
        f = budget.matching_fixed(t, by_kind["income" if t["kind"] == "income" else "expense"])
        out.append({**dict(t), "fixed_name": f["name"] if f else own.get(t["merchant_key"]) if t["kind"] == "purchase" else None})
    return out


@app.post("/api/transactions")
def add_tx(c: Con, t: TxIn):
    check_category(c, t.category_id)
    insert_tx(c, t, locked=1)


class CategoryChange(BaseModel):
    category_id: int | None = None
    kind: Literal["income", "transfer"] | None = None
    learn: bool = True


def learn(c, key: str, cid: int):
    c.execute("INSERT INTO merchant_rules VALUES (?,?) ON CONFLICT(merchant_key) DO UPDATE SET "
              "category_id=excluded.category_id", (key, cid))


def change_kind(c, t, b: CategoryChange):
    """Übertrag, Einkommen oder (mit Kategorie) normale Ausgabe bzw. Rückerstattung, je nach Richtung."""
    inflow = t["amount_rp"] < 0
    if b.kind == "income" and not inflow:
        raise HTTPException(422, "Nur Geldeingänge können Einkommen sein")
    kind = b.kind or ("credit" if inflow else "purchase")
    new = (kind, None if b.kind else b.category_id)
    c.execute("UPDATE transactions SET kind=?, category_id=?, category_locked=1 WHERE id=?", (*new, t["id"]))
    others = 0
    if b.learn:
        c.execute("INSERT OR REPLACE INTO kind_rules VALUES (?,?,?,?)", (t["merchant_key"], int(inflow), *new))
        others = c.execute("UPDATE transactions SET kind=?, category_id=? WHERE merchant_key=? AND (amount_rp<0)=? "
                           "AND category_locked=0 AND kind<>'payment' AND id<>?",
                           (*new, t["merchant_key"], int(inflow), t["id"])).rowcount
    return {"merchant": t["merchant_key"], "others": others}


def apply_kind_rules(c, rows: list[dict]):
    rules = {(r["merchant_key"], r["inflow"]): r for r in c.execute("SELECT * FROM kind_rules")}
    for r in rows:
        hit = rules.get((parsing.merchant_key(r["description"]), int(r["amount_rp"] < 0)))
        if hit and r["kind"] != "payment":
            r["kind"], r["category_id"] = hit["kind"], hit["category_id"]
        if r["amount_rp"] < 0 and r["kind"] == "credit" and budget.expected_income(c, r["date"], -r["amount_rp"], r["description"]):
            r["kind"], r["category_id"] = "income", None


@app.patch("/api/transactions/{tid}")
def patch_tx(c: Con, tid: int, b: CategoryChange):
    check_category(c, b.category_id)
    t = c.execute("SELECT * FROM transactions WHERE id=?", (tid,)).fetchone()
    if not t:
        raise HTTPException(404, "Buchung nicht gefunden")
    if b.kind or t["kind"] in ("income", "transfer"):
        return change_kind(c, t, b)
    c.execute("UPDATE transactions SET category_id=?, category_locked=1 WHERE id=?", (b.category_id, tid))
    others = 0
    if b.learn and b.category_id:
        learn(c, t["merchant_key"], b.category_id)
        others = c.execute("UPDATE transactions SET category_id=? WHERE merchant_key=? AND category_locked=0 "
                           "AND category_id IS NOT ?", (b.category_id, t["merchant_key"], b.category_id)).rowcount
    return {"merchant": t["merchant_key"], "others": others}


@app.delete("/api/transactions/{tid}")
def del_tx(c: Con, tid: int):
    if c.execute("SELECT 1 FROM notices WHERE tx_id=? AND status='booked'", (tid,)).fetchone():
        return notices.tx_deleted(c, tid)
    changed(c.execute("DELETE FROM transactions WHERE id=?", (tid,)))


# ---------- Import ----------

def upload_path(iid: int, filename: str) -> Path:
    return db.DATA / "uploads" / f"{iid}{Path(filename).suffix.lower()}"


def mark_card_bills(c, rows: list[dict]):
    """Bezahlte Kreditkartenrechnung am Betrag erkennen: ihre Einzelbuchungen sind schon erfasst."""
    paid = [(date.fromisoformat(t["date"]), -t["amount_rp"]) for t in c.execute(
        "SELECT t.date, t.amount_rp FROM transactions t JOIN imports i ON i.id=t.import_id "
        "WHERE i.source='card' AND t.kind='payment'")]
    for r in rows:
        if r["kind"] in ("purchase", "transfer"):
            hit = next((p for p in paid if p[1] == r["amount_rp"]
                        and abs((p[0] - date.fromisoformat(r["date"])).days) <= 7), None)
            if hit:
                paid.remove(hit)
                r["kind"] = "transfer"


MANUAL_DAYS = 7  # so weit darf ein Eintrag von Hand neben dem Bankdatum liegen


def name_words(text: str) -> set[str]:
    return set(re.findall(r"[^\W\d_]{4,}", text.split(";")[0].casefold()))


def mark_manual(c, rows: list[dict]):
    """Von Hand oder im Chat Eingetragenes kommt später auch im Auszug, oft mit anderem Text und ein paar Tage daneben.

    Jeder Eintrag erklärt höchstens eine Zeile, die ähnlichste und nächste zuerst."""
    pairs = []
    manual = c.execute("SELECT * FROM transactions WHERE import_id IS NULL AND kind NOT IN ('payment','transfer') "
                       "AND id NOT IN (SELECT tx_id FROM notices WHERE tx_id IS NOT NULL)").fetchall()  # die ersetzt der Import, siehe confirm
    for n, r in enumerate(rows):
        for t in manual:
            days = abs((date.fromisoformat(r["date"]) - date.fromisoformat(t["date"])).days)
            if r["duplicate"] or r["amount_rp"] != t["amount_rp"] or days > MANUAL_DAYS:
                continue
            same = (t["merchant_key"] == parsing.merchant_key(r["description"]) or r["kind"] == t["kind"] == "income"
                    or bool((name_words(r["description"]) & name_words(t["description"])) - {"twint", "geld"}))
            pairs.append((not same, days, n, t["id"], t))
    used = set()
    for other, _, n, tid, t in sorted(pairs, key=lambda p: p[:4]):
        if tid in used or rows[n]["duplicate"]:
            continue
        used.add(tid)
        rows[n]["duplicate"] = "maybe" if other else "sure"
        rows[n]["duplicate_of"] = f"{date.fromisoformat(t['date']):%d.%m.%Y} {t['description'].split(';')[0][:60]}"


def mark_duplicates(c, rows: list[dict], source: str = "card"):
    """Zwei gleiche Kaffees am selben Tag sind ok; doppelt ist nur, was schon gleich oft gespeichert ist."""
    stored = Counter()
    by_amount = Counter()
    for d in {r["date"] for r in rows}:
        for t in c.execute("SELECT t.* FROM transactions t JOIN imports i ON i.id=t.import_id "
                           "WHERE t.date=? AND i.source=?", (d, source)):
            stored[(d, t["amount_rp"], t["merchant_key"])] += 1
            by_amount[(d, t["amount_rp"])] += 1
    for r in rows:
        exact = (r["date"], r["amount_rp"], parsing.merchant_key(r["description"]))
        r["duplicate"] = None
        if stored[exact] > 0:
            stored[exact] -= 1
            by_amount[exact[:2]] -= 1
            r["duplicate"] = "sure"
    mark_manual(c, rows)
    for r in rows:
        loose = (r["date"], r["amount_rp"])
        if not r["duplicate"] and by_amount[loose] > 0:
            by_amount[loose] -= 1
            r["duplicate"] = "maybe"


def assign_categories(rows, rules: dict, cats: dict, warnings: list):
    """Gelernte Regeln zuerst, nur unbekannte Händler gehen ans Modell."""
    unknown = {}
    for r in rows:
        key = parsing.merchant_key(r["description"])
        r["category_id"] = rules.get(key)
        if r["category_id"] is None and r["kind"] in SPENDING:
            branch = f" [Branche: {r['branch']}]" if r.get("branch") else ""
            unknown.setdefault(key, r["description"] + branch)
    if not unknown or not cats:
        return
    try:
        guess = llm.categorize(list(unknown.values()), list(cats))
    except (llm.LLMError, KeyError, TypeError):
        warnings.append("Kategorien konnten nicht automatisch vergeben werden (lokales Modell nicht erreichbar).")
        return
    for r in rows:
        if r["category_id"] is None and r["kind"] in SPENDING:
            name = guess.get(unknown[parsing.merchant_key(r["description"])])
            r["category_id"] = cats.get(name)


def analyse(iid: int, path: Path, source: str = "card"):
    def progress(text):
        with db.session() as c:
            c.execute("UPDATE imports SET progress=? WHERE id=?", (text, iid))

    try:
        rows, warnings, check = parsing.parse_file(path, progress, source)
        if source == "bank":
            with db.session() as c:
                mark_card_bills(c, rows)
        progress("Kategorien werden vergeben")
        with db.session() as c:
            rules = dict(c.execute("SELECT merchant_key, category_id FROM merchant_rules").fetchall())
            cats = {r["name"]: r["id"] for r in c.execute("SELECT * FROM categories")}
        assign_categories(rows, rules, cats, warnings)
        with db.session() as c:
            apply_kind_rules(c, rows)
            mark_duplicates(c, rows, source)
            c.execute("UPDATE imports SET status='review', progress='', draft=? WHERE id=?",
                      (json.dumps({"rows": rows, "warnings": warnings, "check": check}), iid))
    except Exception as e:
        # Keine Buchungstexte ins Log; die Ausnahme selbst enthält höchstens Typ und Stelle.
        log.error("Import %s fehlgeschlagen: %s", iid, type(e).__name__,
                  exc_info=not isinstance(e, parsing.ParseError))
        msg = str(e) if isinstance(e, parsing.ParseError) else "Unerwarteter Fehler beim Lesen der Datei."
        with db.session() as c:
            c.execute("UPDATE imports SET status='error', error=? WHERE id=?", (msg, iid))


@app.post("/api/imports")
def upload(tasks: BackgroundTasks, file: UploadFile, account: Annotated[str, Form(max_length=60)] = "",
           source: Annotated[Source, Form()] = "card"):
    name = re.sub(r"[\x00-\x1f/\\]", "_", file.filename or "datei")[-150:]
    if Path(name).suffix.lower() not in (".pdf", ".csv", ".xlsx"):
        raise HTTPException(415, "Bitte PDF, CSV oder XLSX hochladen")
    if source == "bank" and Path(name).suffix.lower() == ".pdf":
        raise HTTPException(415, "Beim Bankkonto bitte CSV oder XLSX hochladen")
    blob = file.file.read(MAX_UPLOAD + 1)
    if len(blob) > MAX_UPLOAD:
        raise HTTPException(413, "Datei ist grösser als 20 MB")
    digest = hashlib.sha256(blob).hexdigest()
    # Eigene Verbindung: muss committet sein, bevor die Hintergrundanalyse startet.
    with db.session() as c:
        if c.execute("SELECT 1 FROM imports WHERE sha256=?", (digest,)).fetchone():
            raise HTTPException(409, "Diese Datei wurde schon hochgeladen")
        iid = c.execute("INSERT INTO imports(filename,sha256,account,source,status,progress) "
                        "VALUES (?,?,?,?,'processing','Wartet')", (name, digest, account.strip(), source)).lastrowid
        path = upload_path(iid, name)
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(blob)
    tasks.add_task(analyse, iid, path, source)
    return {"id": iid}


@app.get("/api/imports")
def imports(c: Con):
    return [dict(r) for r in c.execute(
        "SELECT i.id, i.filename, i.account, i.source, i.status, i.error, i.progress, i.created_at, COUNT(t.id) AS tx_count, "
        "MIN(t.date) AS first_date, MAX(t.date) AS last_date "
        "FROM imports i LEFT JOIN transactions t ON t.import_id=i.id GROUP BY i.id ORDER BY i.id DESC")]


@app.get("/api/imports/{iid}")
def get_import(c: Con, iid: int):
    r = c.execute("SELECT * FROM imports WHERE id=?", (iid,)).fetchone()
    if not r:
        raise HTTPException(404, "Import nicht gefunden")
    return {"id": iid, "filename": r["filename"], "account": r["account"], "source": r["source"], "status": r["status"],
            **(json.loads(r["draft"]) if r["draft"] else {"rows": [], "warnings": [], "check": None})}


class ConfirmRow(TxIn):
    learn: bool = False  # Kategorie wurde in der Vorschau von Hand gesetzt


class Confirm(BaseModel):
    rows: list[ConfirmRow] = Field(min_length=1, max_length=5000)


@app.post("/api/imports/{iid}/confirm")
def confirm(c: Con, iid: int, b: Confirm):
    # Statuswechsel zuerst und bedingt: ein Doppelklick darf nicht zweimal buchen.
    if not c.execute("UPDATE imports SET status='done', draft=NULL WHERE id=? AND status='review'", (iid,)).rowcount:
        raise HTTPException(409, "Dieser Import ist nicht (mehr) offen")
    info = c.execute("SELECT source, account FROM imports WHERE id=?", (iid,)).fetchone()
    provisional = notices.matches(c, b.rows, info["source"], info["account"])
    for i, r in enumerate(b.rows):
        check_category(c, r.category_id)
        if i in provisional:
            replace_tx(c, r, iid, *provisional[i])
        else:
            insert_tx(c, r, iid, int(r.learn))
        if r.learn and r.category_id:
            learn(c, parsing.merchant_key(r.description), r.category_id)
    return {"count": len(b.rows), "replaced": len(provisional)}


@app.delete("/api/imports/{iid}")
def del_import(c: Con, iid: int):
    r = c.execute("SELECT filename, status FROM imports WHERE id=?", (iid,)).fetchone()
    if not r:
        raise HTTPException(404, "Import nicht gefunden")
    if r["status"] == "processing":
        raise HTTPException(409, "Die Analyse läuft noch")
    c.execute("DELETE FROM imports WHERE id=?", (iid,))
    upload_path(iid, r["filename"]).unlink(missing_ok=True)


# ---------- Push-Meldungen vom Handy ----------

NoticeApp = Literal["google", "twint", "ubs"]


class NoticeIn(BaseModel):
    key: str = Field(pattern=r"^[0-9a-f]{16,64}$")
    app: NoticeApp
    title: str = Field(max_length=300)
    text: str = Field(max_length=2000)
    at: int = Field(gt=1_700_000_000_000, lt=4_000_000_000_000)  # Millisekunden


class NoticesIn(BaseModel):
    items: list[NoticeIn] = Field(min_length=1, max_length=50)


def categorize_notices():
    with db.session() as c:
        rows = [dict(r) for r in c.execute(
            "SELECT t.id, t.description, t.kind, t.category_id FROM transactions t JOIN notices n ON n.tx_id=t.id AND n.status='booked' "
            "WHERE t.category_id IS NULL AND t.category_locked=0 AND t.kind='purchase' ORDER BY t.id DESC LIMIT 40")]
        cats = {r["name"]: r["id"] for r in c.execute("SELECT * FROM categories")}
    if not rows:
        return
    assign_categories(rows, {}, cats, [])  # ohne offene Verbindung: das Modell braucht ein paar Sekunden
    with db.session() as c:
        for r in rows:
            if r["category_id"]:
                c.execute("UPDATE transactions SET category_id=? WHERE id=? AND category_id IS NULL AND category_locked=0", (r["category_id"], r["id"]))


class OilIn(BaseModel):
    kind: Literal["reading", "delivery", "price"]
    date: date
    litres: int = Field(0, ge=0, le=oil.MOST)
    amount_rp: int = Field(0, ge=0, le=MAX_RP)

    @model_validator(mode="after")
    def complete(self):
        if self.date > date.today():
            raise ValueError("Das Datum liegt in der Zukunft")
        if self.kind == "delivery" and not self.litres or self.kind == "price" and not self.amount_rp:
            raise ValueError("Die Menge oder der Preis fehlt")
        return self


class OilPlan(BaseModel):
    litres: int = Field(gt=0, le=oil.MOST)
    month: Month


@app.get("/api/oil")
def get_oil(c: Con):
    try:
        return oil.overview(c, date.today())
    except oil.OilError as e:
        raise HTTPException(503, str(e)) from e


@app.post("/api/oil/entries")
def add_oil(c: Con, b: OilIn):
    return {"id": c.execute("INSERT INTO oil(date,kind,litres,amount_rp) VALUES (?,?,?,?)", (b.date.isoformat(), b.kind, b.litres, b.amount_rp)).lastrowid}


@app.delete("/api/oil/entries/{eid}")
def delete_oil(c: Con, eid: int):
    changed(c.execute("DELETE FROM oil WHERE id=?", (eid,)))


@app.post("/api/oil/plan")
def plan_oil(c: Con, b: OilPlan):
    if b.month < date.today().isoformat()[:7]:
        raise HTTPException(422, "Der Monat ist schon vorbei")
    try:
        oil.plan(c, b.litres, b.month)
    except oil.OilError as e:
        raise HTTPException(422, str(e)) from e


@app.delete("/api/oil/plan")
def unplan_oil(c: Con):
    oil.unplan(c, date.today().isoformat()[:7])


class ReminderIn(BaseModel):
    title: str = Field(pattern=r"\S", max_length=100)
    note: str = Field("", max_length=200)
    due: date
    repeat: Literal["once", "weekly", "monthly", "quarterly", "semiannual", "yearly"] = "once"
    lead_days: int = Field(0, ge=0, le=60)


@app.get("/api/reminders")
def get_reminders(c: Con):
    return reminders.listing(c, date.today())


@app.post("/api/reminders")
def add_reminder(c: Con, b: ReminderIn):
    return {"id": reminders.add(c, b.title.strip(), b.due, b.repeat, b.lead_days, b.note.strip())}


@app.put("/api/reminders/{rid}")
def put_reminder(c: Con, rid: int, b: ReminderIn):
    changed(c.execute("UPDATE reminders SET title=?, note=?, due=?, day=?, repeat=?, lead_days=? WHERE id=? AND done_at IS NULL",
                      (b.title.strip(), b.note.strip(), b.due.isoformat(), b.due.day, b.repeat, b.lead_days, rid)))


@app.post("/api/reminders/{rid}/done")
def done_reminder(c: Con, rid: int):
    if (r := reminders.done(c, rid, date.today())) is None:
        raise HTTPException(404, "Diese Erinnerung gibt es nicht mehr")
    return r


@app.delete("/api/reminders/{rid}")
def delete_reminder(c: Con, rid: int):
    changed(c.execute("DELETE FROM reminders WHERE id=?", (rid,)))


class EmergencyIn(BaseModel):
    section: emergency.Section
    slot: str = ""
    person: str = Field("", max_length=30)
    title: str = Field(pattern=r"\S", max_length=120)
    text: str = Field("", max_length=1500)
    phone: str = Field("", max_length=40, pattern=r"^[0-9+ ()/]*$")
    doc_id: int | None = Field(None, gt=0)

    @model_validator(mode="after")
    def known(self):
        if self.slot and self.slot not in emergency.slot_keys():
            raise ValueError("Unbekannter Eintrag")
        if self.person and self.person not in household.people():
            raise ValueError("Diese Person gehört nicht zum Haushalt")
        if not self.text.strip() and not self.phone.strip() and self.doc_id is None:
            raise ValueError("Bitte eine Angabe, ein Telefon oder ein Dokument eintragen")
        return self


@app.get("/api/emergency")
def get_emergency(c: Con):
    return emergency.folder(c, date.today())


@app.get("/api/emergency/pdf")
def emergency_pdf(c: Con):
    today = date.today()
    return Response(emergency.pdf(emergency.folder(c, today), today), media_type="application/pdf",
                    headers={"Cache-Control": "no-store", "Content-Disposition": f'inline; filename="Notfall-Mappe-{today}.pdf"'})


@app.post("/api/emergency")
def add_emergency(c: Con, b: EmergencyIn):
    return {"id": c.execute(f"INSERT INTO emergency({','.join(emergency.FIELDS)}) VALUES ({','.join(':' + f for f in emergency.FIELDS)})", b.model_dump()).lastrowid}


@app.put("/api/emergency/{eid}")
def put_emergency(c: Con, eid: int, b: EmergencyIn):
    changed(c.execute(f"UPDATE emergency SET {','.join(f'{f}=:{f}' for f in emergency.FIELDS)} WHERE id=:id", {**b.model_dump(), "id": eid}))


@app.delete("/api/emergency/{eid}")
def delete_emergency(c: Con, eid: int):
    changed(c.execute("DELETE FROM emergency WHERE id=?", (eid,)))


def who(request: Request) -> str:
    return request.headers.get("tailscale-user-login", "").casefold()


@app.get("/api/me")
def me(request: Request, c: Con):
    """Wer schaut, wer wohnt hier und was ist eingeschaltet? Holt die Seite einmal beim Start."""
    h = household.get(c)
    return {"person": household.of_login(who(request), c), "login": who(request), "adults": household.adults(c), "named": bool(h["adults"]), "children": h["children"], "modules": h["modules"], "commune": h["commune"],
            "commune_rates": h["commune_rates"], "oil": h["oil"], "logins": h["logins"], "chat": bool(llm.URL), "docs": bool(tax.TOKEN), "power": bool(power.URL),
            "app": (db.DATA / "android" / "family-tool.apk").exists(), "setup": household.progress(c)}


Name = Annotated[str, Field(pattern=r"^[^\W\d_][\w' -]{0,28}$")]


class OilSettings(BaseModel):
    tank: int = Field(ge=200, le=oil.MOST)
    latitude: float = Field(ge=45, le=49)
    longitude: float = Field(ge=5, le=11)
    since: date = date(2000, 1, 1)
    year_before: int = Field(0, ge=0, le=20_000)
    supplier: str = Field("", max_length=60)


class HouseholdIn(BaseModel):
    """Nur die mitgeschickten Felder ändern sich."""
    adults: list[Name] | None = Field(None, min_length=1, max_length=2)
    children: list[Name] | None = Field(None, max_length=8)
    logins: dict[Annotated[str, Field(max_length=200)], Name] | None = None
    modules: list[household.Module] | None = None
    commune: str | None = Field(None, max_length=60)
    commune_rates: dict[Annotated[str, Field(pattern=r"^20\d\d$")], Annotated[str, Field(pattern=r"^\d(\.\d{1,3})?$")]] | None = None
    oil: OilSettings | None = None


@app.put("/api/household")
def put_household(c: Con, b: HouseholdIn):
    new = {k: v for k, v in b.model_dump(mode="json").items() if v is not None}
    old = household.get(c)
    adults, children = new.get("adults", old["adults"]), new.get("children", old["children"])
    if len({n.casefold() for n in (*adults, *children)}) < len(adults) + len(children):
        raise HTTPException(422, "Jeder Vorname darf nur einmal vorkommen")
    if "steuern" in new.get("modules", old["modules"]) and len(adults) != 2:
        raise HTTPException(422, "Der Steuerrechner gilt nur für Ehepaare, es braucht zwei Erwachsene")
    # Eine Umbenennung zieht Löhne und Notfall-Mappe nach, sonst gehörten sie niemandem mehr.
    renamed = {a: b for key, now in (("adults", adults), ("children", children)) if len(old[key]) == len(now) for a, b in zip(old[key], now) if a != b}
    if set(renamed) & set(renamed.values()):
        raise HTTPException(422, "Namen lassen sich nicht vertauschen")
    for a, b_ in renamed.items():
        c.execute("UPDATE recurring SET person=? WHERE person=?", (b_, a))
        c.execute("UPDATE emergency SET person=?, slot=replace(slot, ?, ?) WHERE person=?", (b_, f":{a}", f":{b_}", a))
    logins = {k.casefold(): renamed.get(v, v) for k, v in new.get("logins", old["logins"]).items()}
    household.put(c, **{**new, "logins": {k: v for k, v in logins.items() if v in adults}})


class SetupIn(BaseModel):
    step: Literal["haushalt", "konten", "auszug", "fix", "handy", "extras"] | None = None
    done: bool = True


@app.put("/api/setup")
def put_setup(c: Con, b: SetupIn):
    """Einen Schritt abhaken oder überspringen. Ohne Schritt: die ganze Einrichtung ausblenden oder wieder zeigen."""
    if b.step is None:
        household.put(c, closed=b.done)
    else:
        household.put(c, ticked=sorted({*household.get(c)["ticked"], b.step} if b.done else {*household.get(c)["ticked"]} - {b.step}))


@app.get("/api/push")
def get_push(request: Request, after: int = -1, wait: bool = False):
    return pushes.fetch(who(request), after, datetime.now()) if wait else pushes.fetch_patiently(who(request), after)


@app.post("/api/push/test")
def test_push(request: Request, tasks: BackgroundTasks):
    now = datetime.now()
    with db.session() as c:
        cards = budget.pace(c, now.date())["cards"]
        pushes.add(c, who(request), f"test-{now.isoformat()}", "zahlung", "Test vom Family Tool", "\n".join(f"{x['name']}: {pushes.card_state(x)}" for x in cards) or "Es funktioniert", "uebersicht", now,
               "Händler: Kantine\nDas ist: die Kantine am Arbeitsplatz\nEinkauf: Kleinigkeit\nHäufigkeit: Stammkunde")
    tasks.add_task(pushes.write_open, who(request))


@app.post("/api/notices")
def add_notices(request: Request, tasks: BackgroundTasks, b: NoticesIn):
    login, new = who(request), 0
    with db.session() as c:  # muss gespeichert sein, bevor die Kategorien im Hintergrund dazukommen
        c.execute("BEGIN IMMEDIATE")
        for n in sorted(b.items, key=lambda n: n.at):
            if notices.receive(c, login, n.key, n.app, n.title, n.text, datetime.fromtimestamp(n.at / 1000)):
                new += 1
                pushes.payment(c, login, n.key, datetime.now())
    if new:
        tasks.add_task(pushes.write_open, login)   # zuerst: auf den Spruch wartet jemand
        tasks.add_task(categorize_notices)
    return {"new": new}


@app.get("/api/notices")
def get_notices(c: Con):
    return notices.overview(c)


class NoticeAccount(BaseModel):
    login: str = Field(max_length=200)
    app: NoticeApp
    card: str = Field(pattern=r"^(\d{4})?$")
    account: str = Field(max_length=60)


@app.put("/api/notices/account")
def put_notice_account(c: Con, b: NoticeAccount):
    if b.account and not c.execute("SELECT 1 FROM balances WHERE name=?", (b.account,)).fetchone():
        raise HTTPException(422, "Dieses Konto gibt es nicht")
    notices.set_account(c, b.login, b.app, b.card, b.account)


class NoticeBook(BaseModel):
    amount_rp: int = Field(gt=0, le=MAX_RP)
    description: str = Field(min_length=1, max_length=200)
    kind: Literal["purchase", "credit", "income", "transfer"]
    category_id: int | None = None


@app.post("/api/notices/{nid}/book")
def book_notice(c: Con, nid: int, b: NoticeBook):
    check_category(c, b.category_id)
    # Bedingt, damit ein Doppelklick nicht zweimal bucht.
    changed(c.execute("UPDATE notices SET status='booked' WHERE id=? AND status IN ('check','dismissed')", (nid,)))
    notices.book(c, nid, b.amount_rp, b.description, b.kind, b.category_id, locked=b.category_id is not None or b.kind in ("income", "transfer"))


@app.post("/api/notices/{nid}/dismiss")
def dismiss_notice(c: Con, nid: int):
    if not c.execute("SELECT 1 FROM notices WHERE id=? AND status IN ('check','booked')", (nid,)).fetchone():
        raise HTTPException(404, "Diese Meldung ist nicht mehr offen")
    notices.drop(c, nid)


# ---------- Chat mit dem lokalen Modell ----------

class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatIn(BaseModel):
    person: str = Field("", max_length=30)
    messages: list[ChatMessage] = Field(min_length=1, max_length=20)


@app.post("/api/chat")
def post_chat(request: Request, b: ChatIn):
    """Eine Zeile JSON pro Ereignis, damit man sieht, was gerade passiert."""
    login, names = who(request), household.adults()
    person = b.person if b.person in names else household.of_login(login)

    def lines():
        try:
            for event in chat.run([m.model_dump() for m in b.messages], person, date.today(), get_power, login):
                yield json.dumps(event, ensure_ascii=False) + "\n"
        except llm.LLMError as e:
            yield json.dumps({"type": "error", "text": str(e)}, ensure_ascii=False) + "\n"
        except Exception:
            log.exception("Chat")
            yield json.dumps({"type": "error", "text": "Da ist etwas schiefgelaufen."}) + "\n"
    return StreamingResponse(lines(), media_type="application/x-ndjson")


@app.get("/api/chat/open")
def chat_open(request: Request, c: Con):
    """Womit der Chat beginnt, wenn man auf die Meldung «Was war das?» tippt."""
    return notices.question(c, who(request))


@app.post("/api/chat/undo/{aid}")
def undo_chat(c: Con, aid: int):
    try:
        return {"text": chat.undo(c, aid)}
    except chat.ToolError as e:
        raise HTTPException(409, str(e)) from e


# ---------- Scannen: die einzige Stelle, die in Paperless schreibt (nur neue Dokumente) ----------

def read_limited(file: UploadFile, limit: int) -> bytes:
    blob = file.file.read(limit + 1)
    if len(blob) > limit:
        raise HTTPException(413, f"Die Datei ist zu gross (höchstens {limit // 1024 // 1024} MB)")
    return blob


class Corners(BaseModel):
    points: Annotated[list[Annotated[list[Annotated[float, Field(ge=0, le=1)]], Field(min_length=2, max_length=2)]], Field(min_length=4, max_length=4)]


@app.post("/api/scan/detect")
def scan_detect(photo: UploadFile):
    try:
        corners, found = scan.detect(scan.decode(read_limited(photo, MAX_UPLOAD)))
    except scan.ScanError as e:
        raise HTTPException(422, str(e)) from e
    return {"corners": corners, "found": found}


@app.post("/api/scan/render")
def scan_render(photo: UploadFile, corners: Annotated[str, Form(max_length=400)], mode: Annotated[scan.Mode, Form()] = "farbe", turns: Annotated[int, Form(ge=0, le=3)] = 0):
    try:
        points = Corners.model_validate_json(f'{{"points": {corners}}}').points
        out = scan.render(read_limited(photo, MAX_UPLOAD), points, mode, turns)
    except ValidationError as e:
        raise HTTPException(422, "Die Ecken sind ungültig") from e
    except scan.ScanError as e:
        raise HTTPException(422, str(e)) from e
    return Response(out, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/scan/store")
def scan_store(files: list[UploadFile]):
    """Entweder ein fertiges PDF oder die Seiten eines Scans als JPEG."""
    if len(files) > 60:
        raise HTTPException(422, "Höchstens 60 Seiten pro Dokument")
    blobs = [read_limited(f, MAX_PDF) for f in files]
    try:
        if len(blobs) == 1 and b"%PDF-" in blobs[0][:1024]:
            return {"task": scan.store(blobs[0], scan.filename(datetime.now(), files[0].filename or ""))}
        return {"task": scan.store(scan.pdf(blobs), scan.filename(datetime.now()))}
    except scan.ScanError as e:
        raise HTTPException(422, str(e)) from e
    except tax.PaperlessError as e:
        raise HTTPException(502, str(e)) from e


@app.get("/api/scan/state/{task}")
def scan_state(task: Annotated[str, PathParam(pattern=r"^[0-9a-f-]{36}$")]):
    try:
        return scan.state(task)
    except tax.PaperlessError as e:
        raise HTTPException(502, str(e)) from e


@app.get("/api/app/family-tool.apk")
@app.get("/api/app/family-tool-{version}.apk")
def android_app(version: int | None = None):
    """Die Android-App zum Installieren, gebaut mit android/build.sh.

    Jede Version hat eine eigene Adresse und einen eigenen Dateinamen, und die Datei kommt immer ganz (kein Range, kein ETag):
    Chrome wollte sonst alte Downloads fortsetzen und brach ab."""
    folder = db.DATA / "android"
    if not (folder / "family-tool.apk").exists():
        raise HTTPException(404, "Die App ist noch nicht gebaut")
    now = (folder / "version").read_text().strip() if (folder / "version").exists() else "0"
    if str(version) != now:   # auch alte Links führen zur neusten Version
        return RedirectResponse(f"/api/app/family-tool-{now}.apk", 302, {"Cache-Control": "no-store"})
    return Response((folder / "family-tool.apk").read_bytes(), media_type="application/vnd.android.package-archive",
                    headers={"Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="family-tool-{now}.apk"'})


@app.get("/api/health")
def health():
    return {"ok": True}


class Web(StaticFiles):
    def file_response(self, *args, **kw):
        """Die Startseite immer nachfragen, sonst zeigt der Browser nach einem Update noch lange die alte Version. Alles andere trägt einen Hash im Namen."""
        r = super().file_response(*args, **kw)
        if r.headers.get("content-type", "").startswith("text/html"):
            r.headers["cache-control"] = "no-cache"
        return r


WEB = Path(__file__).parent.parent / "web" / "dist"
if WEB.exists():
    app.mount("/", Web(directory=WEB, html=True))
