from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import budget, chat, contracts, db, household, llm, main, parsing, subs, tax

STATEMENT = """Muster Card AG                          Rechnungsdatum 20.11.2026
Kontoübersicht
Datum      Verbucht   Beschreibung                                  Betrag CHF
           Saldovortrag letzte Rechnung                               1'000.00
01.11.2026 02.11.2026 Ihre Zahlung - besten Dank                      1'000.00 -
03.11.2026 04.11.2026 COOP-1931 LUZERN, Luzern CHE                       84.35
05.11.2026 06.11.2026 NETFLIX.COM, Amsterdam NLD                         20.90
07.11.2026 08.11.2026 DIGITEC GALAXUS, Zürich CHE                     1'249.00
09.11.2026 10.11.2026 Gutschrift ZALANDO, Berlin DEU                     59.90 -
           Total neue Belastungen                                     1'294.35
"""


@pytest.fixture(autouse=True)
def own_data(tmp_path, monkeypatch):
    """Nie die echten Daten in data/ anfassen, auch nicht ohne «client»."""
    monkeypatch.setattr(db, "DATA", tmp_path)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DATA", tmp_path)

    def offline(*a, **k):
        raise llm.LLMError("Lokales Modell nicht nutzbar: Test")
    monkeypatch.setattr(llm, "ask_json", offline)
    monkeypatch.setattr(llm, "URL", "http://localhost:1/v1")
    with TestClient(main.app, base_url="http://localhost") as c:
        with db.session() as con:
            household.put(con, oil={"since": "2026-11-01", "tank": 7000}, adults=["Alexander", "Julia"], children=["Lena", "Noah"], modules=list(household.MODULES), commune="Musterwil", commune_rates={"2025": "2.25"})
        yield c


def item(**kw):
    return {"kind": "expense", "name": "x", "amount_rp": 120000, "interval": "monthly", "due_month": 1,
            "start_month": "2026-01", **kw}


def test_rules_fallback_reads_statement(client):
    rows, warnings, check = parsing.parse_pdf_text(STATEMENT)
    assert [(r["amount_rp"], r["kind"]) for r in rows] == [
        (-100000, "payment"), (8435, "purchase"), (2090, "purchase"), (124900, "purchase"), (-5990, "credit")]
    assert check["ok"] and check["sum_rp"] == 129435
    assert "einfachen Regeln" in warnings[0] and len(warnings) == 1


def test_llm_errors_are_caught(monkeypatch):
    """Erfundener Betrag, falsches Datum und ausgelassene Zeile müssen sichtbar werden."""
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: {"transactions": [
        {"line": 5, "date": "2026-11-03", "description": "COOP", "amount": 84.53, "kind": "purchase"},
        {"line": 6, "date": "2026-03-19", "description": "NETFLIX", "amount": 20.9, "kind": "purchase"},
        {"line": 7, "date": "2026-11-07", "description": "DIGITEC", "amount": 1249, "kind": "purchase"},
        {"line": 999, "date": "2026-11-07", "description": "ERFUNDEN", "amount": 5, "kind": "purchase"}]})
    rows, warnings, check = parsing.parse_pdf_text(STATEMENT)
    assert [bool(r["issue"]) for r in rows] == [True, True, False]
    assert not check["ok"]
    assert sum("ZALANDO" in w for w in warnings) == 1


@pytest.mark.parametrize("text,expected", [
    ("a 1'234.50", [123450]), ("15.11. MIGROS 12.30", [1230]), ("15.11.26 x 3.00", [300]),
    ("total 1 234.50", [23450, 123450]), ("Kurs 1.0845 EUR", [])])
def test_amounts(text, expected):
    assert parsing.amounts_in(text) == expected


@pytest.mark.parametrize("csv_text,expected", [
    ("sep=;\nEinkaufsdatum;Buchungstext;Betrag;Originalwährung;Währung;Belastung;Gutschrift\n"
     "03.11.2026;COOP;10.00;EUR;CHF;9.50;\n04.11.2026;ZALANDO;;;CHF;;59.90\n;;;;Total;9.50;59.90\n", [950, -5990]),
    ("Transaktionsdatum,Beschreibung,Währung,Betrag,Debit/Kredit\n03.11.2026,COOP,CHF,9.50,Debit\n"
     "04.11.2026,X,CHF,5.00,Kredit\n", [950, -500]),
    ("Started Date,Description,Amount,Currency,State\n2026-11-03 10:00:00,Coop,-9.50,CHF,COMPLETED\n"
     "2026-11-04 10:00:00,Sbb,-3.00,CHF,COMPLETED\n2026-11-05 10:00:00,Refund,2.00,CHF,COMPLETED\n"
     "2026-11-05 10:00:00,Nope,-99.00,CHF,REVERTED\n", [950, 300, -200])])
def test_csv(tmp_path, csv_text, expected):
    p = tmp_path / "a.csv"
    p.write_bytes(csv_text.encode("cp1252"))
    assert [r["amount_rp"] for r in parsing.parse_file(p)[0]] == expected


def test_foreign_currency_is_flagged():
    rows, _, _ = parsing.parse_table([["Datum", "Text", "Betrag", "Währung"], ["03.11.2026", "X", "5.00", "EUR"]])
    assert "EUR" in rows[0]["issue"]


def test_summary_spreads_yearly_and_avoids_double_count(client):
    client.post("/api/recurring", json=item(kind="income", name="Lohn", amount_rp=800000))
    client.post("/api/recurring", json=item(name="Versicherung", interval="yearly", due_month=3))
    client.post("/api/recurring", json=item(name="Netflix", amount_rp=2090, match_text="netflix"))
    client.post("/api/transactions", json={"date": "2026-11-05", "description": "NETFLIX.COM", "amount_rp": 2090})
    client.post("/api/transactions", json={"date": "2026-11-06", "description": "COOP", "amount_rp": 5000})
    client.post("/api/transactions", json={"date": "2026-11-07", "description": "Ihre Zahlung",
                                           "amount_rp": -90000, "kind": "payment"})
    s = client.get("/api/summary?month=2026-11").json()
    assert (s["income_rp"], s["fixed_rp"], s["variable_rp"]) == (800000, 12090, 5000)
    assert s["left_rp"] == 782910 and s["covered_count"] == 1 and s["due"] == []
    assert client.get("/api/summary?month=2026-03").json()["due"][0]["name"] == "Versicherung"
    assert len(s["trend"]) == 12 and s["trend"][0]["month"] == "2025-12" and s["trend"][0]["income_rp"] == 0


def test_amount_change_keeps_history(client):
    rid = client.post("/api/recurring", json=item(kind="income", amount_rp=100000)).json()["id"]
    assert client.post(f"/api/recurring/{rid}/change",
                       json={"from_month": "2026-06", "amount_rp": 110000}).status_code == 200
    got = [client.get(f"/api/summary?month=2026-{m}").json()["income_rp"] for m in ("05", "06")]
    assert got == [100000, 110000]
    assert client.post(f"/api/recurring/{rid}/change",
                       json={"from_month": "2026-09", "amount_rp": 1}).status_code == 422


def test_due_wraps_year():
    q = item(interval="quarterly", due_month=11, end_month=None)
    assert [m for m in range(1, 13) if budget.is_due(q, f"2027-{m:02d}")] == [2, 5, 8, 11]


CSV = "Datum;Text;Belastung;Gutschrift\n03.11.2026;KAFFEE AB;4.50;\n03.11.2026;KAFFEE AB;4.50;\n04.11.2026;COOP;9;\n"


def test_import_flow_learning_and_duplicates(client):
    def up(text, name="a.csv"):
        return client.post("/api/imports", files={"file": (name, text.encode())})
    iid = up(CSV).json()["id"]
    d = client.get(f"/api/imports/{iid}").json()
    assert d["status"] == "review" and [r["duplicate"] for r in d["rows"]] == [None] * 3
    cat = client.get("/api/categories").json()[0]["id"]
    rows = [{**r, "category_id": cat, "learn": True} for r in d["rows"]]
    assert client.post(f"/api/imports/{iid}/confirm", json={"rows": rows}).json()["count"] == 3
    assert client.post(f"/api/imports/{iid}/confirm", json={"rows": rows}).status_code == 409
    assert up(CSV).status_code == 409
    d2 = client.get(f"/api/imports/{up(CSV + '05.11.2026;COOP;3;' + chr(10)).json()['id']}").json()
    assert [r["duplicate"] for r in d2["rows"]] == ["sure", "sure", "sure", None]
    assert d2["rows"][3]["category_id"] == cat
    client.delete(f"/api/imports/{iid}")
    assert client.get("/api/transactions?month=2026-11").json() == []
    assert not (db.DATA / "uploads" / f"{iid}.csv").exists()


def test_category_change_applies_to_same_merchant(client):
    iid = client.post("/api/imports", files={"file": ("a.csv", CSV.encode())}).json()["id"]
    client.post(f"/api/imports/{iid}/confirm", json={"rows": client.get(f"/api/imports/{iid}").json()["rows"]})
    cat = client.get("/api/categories").json()[0]["id"]
    t = next(t for t in client.get("/api/transactions?month=2026-11").json() if "KAFFEE" in t["description"])
    assert client.patch(f"/api/transactions/{t['id']}", json={"category_id": cat}).json()["others"] == 1


def test_bad_uploads(client):
    assert client.post("/api/imports", files={"file": ("a.exe", b"x")}).status_code == 415
    iid = client.post("/api/imports", files={"file": ("a.pdf", b"kein pdf")}).json()["id"]
    assert client.get("/api/imports").json()[0]["status"] == "error"
    assert client.delete(f"/api/imports/{iid}").status_code == 200


def test_foreign_sites_are_rejected(client):
    assert client.post("/api/categories", json={"name": "x"}, headers={"origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/categories", headers={"host": "evil.example"}).status_code == 400


def test_ubs_csv(tmp_path):
    f = tmp_path / "ubs.csv"
    f.write_bytes((
        "sep=;\nKontonummer;Einkaufsdatum;Buchungstext;Branche;Betrag;Originalwährung;Kurs;Währung;Belastung;Gutschrift;Buchung\n"
        "1;16.12.2026;CAFE TOTAL;Restaurants;23.0;CHF;;CHF;;;\n"
        "1;15.12.2026;MIGROS M;Lebensmittel;20.00;EUR;0.95;CHF;19.00;;16.12.2026\n"
        "1;14.12.2026;1.75% ZUSCHLAG CHF IM AUSLAND;;;;;CHF;0.35;;15.12.2026\n"
        "1;10.12.2026;2021 IHRE QR-ZAHLUNG;;;;;CHF;;100.00;10.12.2026\n"
        "1;09.12.2026;2007 UEBERTRAG VON KONTO;;;;;CHF;;50.00;09.12.2026\n"
        "1;08.12.2026;JUMBO;Bau;;;;CHF;;14.95;09.12.2026\n"
        ";;Total Kartenbuchungen;;;;;CHF;19.35;164.95;145.60\n").encode("cp1252"))
    rows, warnings, _ = parsing.parse_file(f)
    assert [(r["kind"], r["amount_rp"], r["issue"]) for r in rows] == [
        ("purchase", 1900, None), ("fee", 35, None), ("payment", -10000, None),
        ("payment", -5000, None), ("credit", -1495, None)]
    assert len(warnings) == 1 and "16.12.2026" in warnings[0]  # noch nicht verbucht, aber nie still verschluckt


def test_twint_people_are_separate():
    a = parsing.merchant_key("TWINT  *Geld an P.B.     077***0945")
    assert a == parsing.merchant_key("TWINT *Geld an P.B. 077***0945")
    assert a != parsing.merchant_key("TWINT *Geld an R.B. 076***7557")


def charge(client, d, text, rp, kind="purchase"):
    assert client.post("/api/transactions", json={"date": d, "description": text, "amount_rp": rp, "kind": kind}).status_code == 200


def test_subscription_lifecycle(client):
    for m in range(1, 7):
        charge(client, f"2026-{m:02d}-28", "NETFLIX.COM Amsterdam", 2090)
        charge(client, f"2026-{m:02d}-05", "CLAUDE.AI", 1800 + m * 1000)   # Plan gewechselt, Rhythmus bleibt
    for d in ("2026-01-03", "2026-01-19", "2026-02-25", "2026-04-02", "2026-06-29"):
        charge(client, d, "COOP-1931 LUZERN", 2000)
    for d in ("2025-04-16", "2026-04-16"):
        charge(client, d, "TRACTIVE GPS", 14400)
    got = {i["merchant_key"]: i for i in client.get("/api/subscriptions").json()["items"]}
    assert set(got) == {"NETFLIX COM", "CLAUDE AI", "TRACTIVE GPS"}
    n = got["NETFLIX COM"]
    assert (n["status"], n["interval"], n["next_due"], n["running"]) == ("open", "monthly", "2026-07-28", True)
    assert got["TRACTIVE GPS"]["monthly_rp"] == 1200

    body = {"merchant_key": "NETFLIX COM", "name": "Netflix", "interval": "monthly", "status": "cancelled"}
    assert client.put("/api/subscriptions", json=body).status_code == 422  # Datum fehlt
    assert client.put("/api/subscriptions", json={**body, "ends_on": "2026-07-28"}).status_code == 200
    charge(client, "2026-07-28", "NETFLIX.COM Amsterdam", 2090)
    n = next(i for i in client.get("/api/subscriptions").json()["items"] if i["name"] == "Netflix")
    assert (n["late_count"], n["late_rp"], n["running"]) == (1, 2090, False)  # trotz Kündigung belastet

    assert client.put("/api/subscriptions", json={**body, "status": "active", "ends_on": "2026-07-28"}).status_code == 200
    n = next(i for i in client.get("/api/subscriptions").json()["items"] if i["name"] == "Netflix")
    assert n["ends_on"] is None and n["running"]
    assert client.put("/api/subscriptions", json={**body, "merchant_key": "NIX", "status": "active"}).status_code == 404


def test_lapsed_subscription(client):
    for d in ("2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"):
        charge(client, d, "SKY NEUCHATEL", 2090)
    sky = lambda: client.get("/api/subscriptions").json()["items"][0]
    assert not sky()["lapsed"]
    charge(client, "2026-07-01", "MIGROS", 500)
    assert sky()["lapsed"] and not sky()["running"]


def test_branch_reaches_model(monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "categorize", lambda ms, cats: seen.extend(ms) or {ms[0]: "Restaurant"})
    rows, _, _ = parsing.parse_table([["Datum", "Text", "Branche", "Betrag"], ["03.11.2026", "SV (Schweiz) AG", "Restaurants", "5.00"]])
    main.assign_categories(rows, {}, {"Restaurant": 2}, [])
    assert seen == ["SV (Schweiz) AG [Branche: Restaurants]"] and rows[0]["category_id"] == 2


BANK = ("Kontonummer:;0000 1\nVon:;2026-11-01\n\n"
        "Abschlussdatum;Buchungsdatum;Währung;Belastung;Gutschrift;Einzelbetrag;Saldo;Beschreibung1;Beschreibung2\n"
        "2026-11-28;2026-11-28;CHF;-100.00;;;6150.00;Migros Luzern;Visa Debit Zahlung\n"
        "2026-11-25;2026-11-25;CHF;;7000.00;;6250.00;Muster AG;Salaer\n"
        "2026-11-12;2026-11-12;CHF;-1500.00;;;-750.00;Sammelauftrag;e-banking\n"
        ";;;;;-900.00;;Vermieter;\n;;;;;-600.00;;Krankenkasse;\n"
        "2026-11-09;2026-11-09;CHF;-250.00;;;750.00;Irgendeine Bank;QR-Rechnung\n")


def test_bank_import(client):
    up = lambda name, text, **d: client.post("/api/imports", files={"file": (name, text.encode())}, data=d)
    card = up("k.csv", "Datum;Text;Belastung;Gutschrift\n05.11.2026;COOP;250.00;\n10.11.2026;IHRE QR-ZAHLUNG;;250.00\n").json()["id"]
    client.post(f"/api/imports/{card}/confirm", json={"rows": client.get(f"/api/imports/{card}").json()["rows"]})
    d = client.get(f"/api/imports/{up('b.csv', BANK, source='bank').json()['id']}").json()
    assert d["source"] == "bank" and d["check"]["ok"] is True
    assert [(r["kind"], r["amount_rp"]) for r in d["rows"]] == [
        ("purchase", 10000), ("income", -700000), ("purchase", 150000), ("transfer", 25000)]  # Kartenrechnung erkannt
    assert any("2 Einzelposten" in w for w in d["warnings"])
    client.post(f"/api/imports/{d['id']}/confirm", json={"rows": d["rows"]})
    s = client.get("/api/summary?month=2026-11").json()
    assert (s["income_rp"], s["variable_rp"], s["left_rp"]) == (700000, 185000, 515000)
    # Lohn zusätzlich von Hand erfasst: mit Text zählt er nur einmal
    client.post("/api/recurring", json=item(kind="income", amount_rp=700000, match_text="muster ag"))
    assert client.get("/api/summary?month=2026-11").json()["income_rp"] == 700000


def test_bank_check_and_pdf(client):
    rows, _, check = parsing.parse_bank([l.split(";") for l in BANK.replace("-100.00;;;", "-101.00;;;").splitlines()])
    assert check["ok"] is False
    assert client.post("/api/imports", files={"file": ("a.pdf", b"x")}, data={"source": "bank"}).status_code == 415
    assert client.post("/api/imports", files={"file": ("a.csv", b"x")}, data={"source": "foo"}).status_code == 422
    _, warnings, _ = parsing.parse_table([l.split(";") for l in BANK.splitlines()])
    assert "Bankkonto" in warnings[0]


def test_yearly_needs_same_amount():
    days = date(2025, 6, 2), date(2026, 6, 8)
    assert subs.detect([(days[0], 2460), (days[1], 3140)]) is None  # zweimal essen gehen
    assert subs.detect([(days[0], 3790), (days[1], 3850)]) == "yearly"


def test_suggestions(client):
    head = "Abschlussdatum;Belastung;Gutschrift;Beschreibung1;Beschreibung2\n"
    body = "".join(f"2026-{m:02d}-25;;{16000 if m == 12 else 8000}.00;Muster AG;Salaer\n2026-{m:02d}-26;-950.00;;Haus Konto;Dauerauftrag\n"
                   f"2026-{m:02d}-{m + 3:02d};-{m * 37}.00;;Coop;Debit\n" for m in range(6, 13))
    iid = client.post("/api/imports", files={"file": ("b.csv", (head + body).encode())}, data={"source": "bank"}).json()["id"]
    client.post(f"/api/imports/{iid}/confirm", json={"rows": client.get(f"/api/imports/{iid}").json()["rows"]})
    got = client.get("/api/suggestions").json()
    assert [(s["kind"], s["name"], s["amount_rp"], s["interval"]) for s in got] == [
        ("income", "Muster AG", 800000, "monthly"), ("expense", "Haus Konto", 95000, "monthly")]
    before = {m: client.get(f"/api/summary?month=2026-{m}").json()["left_rp"] for m in ("11", "12")}
    for s in got:
        assert client.post("/api/recurring", json=s).status_code == 200
    assert client.get("/api/suggestions").json() == []
    dec = client.get("/api/summary?month=2026-12").json()
    assert (dec["income_rp"], dec["fixed_rp"]) == (1600000, 95000)  # 13. Monatslohn bleibt erhalten
    assert {m: client.get(f"/api/summary?month=2026-{m}").json()["left_rp"] for m in before} == before
    assert client.get("/api/summary?month=2027-01").json()["income_rp"] == 800000  # Zukunft: geplanter Betrag


def test_dismiss_suggestion(client):
    assert client.post("/api/suggestions/dismiss", json={"kind": "income", "key": "x"}).status_code == 200


def test_kind_rules(client):
    head = "Abschlussdatum;Belastung;Gutschrift;Beschreibung1\n"
    def load(name, body):
        iid = client.post("/api/imports", files={"file": (name, (head + body).encode())}, data={"source": "bank"}).json()["id"]
        rows = client.get(f"/api/imports/{iid}").json()["rows"]
        client.post(f"/api/imports/{iid}/confirm", json={"rows": rows})
        return rows
    load("a.csv", "2026-11-02;;300.00;Kasse Muster AG\n2026-11-03;;100.00;Kasse Muster AG\n2026-11-04;-500.00;;Kasse Muster AG\n2026-11-05;;50.00;\"Meier, Max; Gutschrift UBS TWINT\"\n")
    get = lambda: client.get("/api/summary?month=2026-11").json()
    txs = client.get("/api/transactions?month=2026-11").json()
    cat = client.get("/api/categories").json()[0]["id"]
    inn = next(t for t in txs if t["kind"] == "income"); out = next(t for t in txs if t["amount_rp"] > 0)
    assert client.patch(f"/api/transactions/{inn['id']}", json={"category_id": cat}).json()["others"] == 1
    assert get()["income_rp"] == 0
    assert client.patch(f"/api/transactions/{out['id']}", json={"kind": "income"}).status_code == 422
    rows = load("b.csv", "2026-12-02;;70.00;Kasse Muster AG\n2026-12-03;-80.00;;Kasse Muster AG\n")
    assert [(r["kind"], r["category_id"]) for r in rows] == [("credit", cat), ("purchase", None)]
    client.patch(f"/api/transactions/{out['id']}", json={"kind": "transfer"})
    assert {t["kind"] for t in client.get("/api/transactions?month=2026-12").json()} == {"credit", "transfer"}


def test_expected_income(client):
    """Ein erwarteter Eingang zählt als Einnahme, auch wenn der Absender sonst Gutschriften schickt. Der Saldo bleibt gleich."""
    from datetime import date, datetime
    from app import chat, notices
    now = datetime.now().replace(hour=4, minute=0, second=0, microsecond=0)
    day, month = now.date().isoformat(), now.strftime("%Y-%m")
    client.put("/api/balances", json={"name": "Konto A", "kind": "bank", "amount_rp": 100000})
    with db.session() as c:
        c.execute("INSERT INTO recurring(kind,name,amount_rp,interval,due_month,start_month,match_text) VALUES ('income','Vereinssold',123450,'once',?,?,'Sold')", (now.month, month))
        c.execute("INSERT INTO kind_rules VALUES (?,1,'credit',NULL)", (parsing.merchant_key("Gemeinde Muster"),))
    total = lambda c: budget.cash(c, now.date())["total_rp"]
    body = f'Abschlussdatum;Belastung;Gutschrift;Beschreibung1\n{day};;1234.50;"Gemeinde Muster; Sold 2026"\n{day};;80.00;Gemeinde Muster\n'
    iid = client.post("/api/imports", files={"file": ("s.csv", body.encode())}, data={"source": "bank"}).json()["id"]
    assert [r["kind"] for r in client.get(f"/api/imports/{iid}").json()["rows"]] == ["income", "credit"]   # die Steuer-Rückzahlung bleibt Gutschrift

    push = lambda c, key, login="a@x.ch", text="CHF 1'234.50 wurden Ihrem Konto gutgeschrieben.": notices.receive(c, login, key * 32, "ubs", "Kontogutschrift", text, now)
    last = lambda c: c.execute("SELECT * FROM notices ORDER BY id DESC LIMIT 1").fetchone()
    with db.session() as c:
        before = total(c)
        assert before == 223450
        push(c, "a")   # Konto unbekannt: nur ein Vorschlag, sonst fehlte der Betrag im Saldo
        assert (last(c)["status"], last(c)["kind"], last(c)["description"]) == ("check", "income", "Vereinssold; Sold") and total(c) == before
        ctx = {"today": date.today(), "said": set(), "actions": [], "undone": [], "person": "Alexander", "text": "Verein", "login": "a@x.ch"}
        chat.t_zuordnen(c, ctx, last(c)["id"], "gutschrift", "vom Verein", konto="Konto A")
        assert total(c) == before and budget.cash(c, now.date())["income"] == []
        push(c, "b", text="CHF 1'234.50 wurden Ihrem Konto gutgeschrieben. ")   # schon eingetroffen: nicht nochmals
        assert last(c)["kind"] != "income"
        notices.drop(c, c.execute("SELECT id FROM notices WHERE status='booked'").fetchone()["id"])
        assert total(c) == before
        c.execute("DELETE FROM notices")
        push(c, "c")   # Konto jetzt bekannt: von selbst gebucht
        assert last(c)["status"] == "booked" and total(c) == before


def test_tax(client, monkeypatch):
    def doc(i, title, year, *tags):
        return {"id": i, "title": title, "date": f"{year}-12-31", "url": "", "years": [year], "replaced": False, "duplicate": False,
                "section": tax.section(title, list(tags))}
    docs = [doc(1, "kiosk Lohnausweis Alexander 2024", 2024), doc(2, "PRAXIS Lohnausweis Julia 2024", 2024),
            doc(3, "Muster Steuerbescheinigung Säule 3a Julia 11.222.333 2024", 2024), doc(4, "Raiffeisenbank Zinsverzeichnis 2024", 2024),
            doc(5, "Kanton Luzern Kontoauszug 2024", 2024, "Steueramt Musterwil"),
            doc(6, "PRAXIS Lohnausweis Julia 2025", 2025), doc(7, "Muster Steuerbescheinigung Säule 3a Julia 11.222.444 2025", 2025),
            doc(8, "Raiffeisen Zins- und Saldoverzeichnis 2025", 2025), doc(9, "GLB Rechnung Dezember 2025", 2025, "Haus")]
    monkeypatch.setattr(tax, "fetch", lambda: docs)
    r = client.get("/api/tax").json()
    assert r["year"] == 2025 and r["count"] == 4
    assert sorted(d["id"] for s in r["sections"] for d in s["missing"]) == [1, 3]
    assert {s["key"] for s in r["sections"]} == {"lohn", "vorsorge", "bank", "haus"}


def test_tax_without_paperless(client, monkeypatch):
    monkeypatch.setattr(tax, "TOKEN", "")
    assert client.get("/api/tax").status_code == 502


def test_fixed_and_subscriptions_together(client):
    for m in range(1, 6):
        charge(client, f"2026-{m:02d}-28", "NETFLIX.COM Amsterdam", 2090)
    sub = {"merchant_key": "NETFLIX COM", "name": "Netflix", "interval": "monthly", "status": "active"}
    before = client.get("/api/summary?month=2026-03").json()
    client.put("/api/subscriptions", json=sub)
    after = client.get("/api/summary?month=2026-03").json()
    assert (before["fixed_rp"], before["variable_rp"], after["fixed_rp"], after["variable_rp"]) == (0, 2090, 2090, 0)
    assert client.get("/api/transactions?month=2026-03").json()[0]["fixed_name"] == "Netflix"
    client.put("/api/subscriptions", json={**sub, "is_sub": False})
    assert client.get("/api/subscriptions").json()["items"][0]["is_sub"] is False
    client.post("/api/recurring", json=item(name="Netflix", amount_rp=2090, match_text="netflix", is_sub=True))
    s = client.get("/api/summary?month=2026-03").json()
    assert (s["fixed_rp"], s["variable_rp"]) == (2090, 0)  # beides erfasst zählt trotzdem nur einmal


def test_income_details_add_up(client):
    client.post("/api/recurring", json=item(kind="income", name="Lohn", amount_rp=800000, match_text="muster"))
    client.post("/api/recurring", json=item(kind="income", name="Nebenjob", amount_rp=50000))
    charge(client, "2026-12-16", "MUSTER AG", -1600000, "income")
    charge(client, "2026-12-17", "ANDERES", -10000, "income")
    charge(client, "2026-12-18", "VISANA", -5000, "credit")
    charge(client, "2026-12-19", "EIGENES KONTO", -7000, "transfer")
    d = client.get("/api/income?month=2026-12").json()
    assert d["income_rp"] == 1660000 == -sum(t["amount_rp"] for t in d["income"]) + sum(p["amount_rp"] for p in d["planned"])
    assert [p["name"] for p in d["planned"]] == ["Nebenjob"]
    assert (len(d["credit"]), len(d["transfer"])) == (1, 1)
    assert client.get("/api/summary?month=2026-12").json()["income_rp"] == d["income_rp"]


def test_card_bill_counts_until_card_is_imported(client):
    def load(name, text, source):
        iid = client.post("/api/imports", files={"file": (name, text.encode())}, data={"source": source}).json()["id"]
        client.post(f"/api/imports/{iid}/confirm", json={"rows": client.get(f"/api/imports/{iid}").json()["rows"]})
    var = lambda m: client.get(f"/api/summary?month=2026-{m}").json()["variable_rp"]
    load("b.csv", "Abschlussdatum;Belastung;Gutschrift;Beschreibung1\n2026-11-10;-250.00;;UBS Card Center AG\n"
                  "2026-12-10;-90.00;;UBS Card Center AG\n2026-11-11;-70.00;;UEBERTRAG auf Sparkonto\n", "bank")
    assert (var("10"), var("11"), var("12")) == (25000, 9000, 0)   # fällig um den 10., gilt für den Vormonat
    bill = next(t for t in client.get("/api/transactions?month=2026-11").json() if t["amount_rp"] == 9000)
    assert bill["open_bill"] and bill["category_id"]
    load("k.csv", "Datum;Text;Belastung;Gutschrift\n20.10.2026;COOP;250.00;\n10.11.2026;IHRE QR-ZAHLUNG;;250.00\n", "card")
    assert (var("10"), var("11"), var("12")) == (25000, 9000, 0)  # Karte da: Käufe statt Rechnung
    client.patch(f"/api/transactions/{bill['id']}", json={"kind": "transfer"})
    assert var("11") == 0


def test_family_twint_from_unimported_card_is_not_spent(client):
    def load(name, rows):
        text = "Abschlussdatum;Belastung;Gutschrift;Beschreibung1\n" + rows
        iid = client.post("/api/imports", files={"file": (name, text.encode())}, data={"source": "bank"}).json()["id"]
        client.post(f"/api/imports/{iid}/confirm", json={"rows": client.get(f"/api/imports/{iid}").json()["rows"]})
    load("s.csv", "2026-12-10;-1000.00;;UBS Card Center AG\n")
    load("t.csv", '2026-11-05;;300.00;"MUSTER, JULIA; Gutschrift UBS TWINT"\n2026-11-06;;80.00;"MUSTER, JULIA; Gutschrift UBS TWINT"\n')
    txs = client.get("/api/transactions?month=2026-11").json()
    client.patch(f"/api/transactions/{next(t['id'] for t in txs if t['amount_rp'] == -30000)}", json={"kind": "transfer"})
    s = lambda: client.get("/api/summary?month=2026-11").json()["variable_rp"]
    assert s() == 100000 - 30000 - 8000
    charge(client, "2026-11-06", "TWINT *Geld an T.J.", 8000, "transfer")  # dieser Abgang ist sichtbar: neutral
    assert s() == 100000 - 30000
    charge(client, "2026-11-05", "UEBERTRAG e-banking", 30000, "transfer")  # gleich hoher Bankübertrag erklärt kein TWINT
    assert s() == 100000 - 30000


def test_refund_and_skipped_month_of_fixed_cost(client):
    text = ("Abschlussdatum;Belastung;Gutschrift;Beschreibung1\n2026-01-26;-200.00;;BMW Leasing\n"
            "2026-03-26;-200.00;;BMW Leasing\n2026-03-28;;900.00;Storno BMW Leasing\n2026-04-02;-10.00;;Kiosk\n")
    iid = client.post("/api/imports", files={"file": ("a.csv", text.encode())}, data={"source": "bank"}).json()["id"]
    client.post(f"/api/imports/{iid}/confirm", json={"rows": client.get(f"/api/imports/{iid}").json()["rows"]})
    client.post("/api/recurring", json=item(name="Leasing", amount_rp=20000, match_text="bmw leasing"))
    fixed = [client.get(f"/api/summary?month=2026-{m}").json()["fixed_rp"] for m in ("01", "02", "03", "04")]
    assert fixed == [20000, 0, -70000, 20000]  # Februar nicht bezahlt, März mit Rückzahlung, April noch offen


def test_contract_amount_check():
    ok = contracts.amount_in_text
    assert ok(80090, "Leasingrate 800.90") and ok(707600, "total CHF 7'076.00") and ok(45000, "Prämie 450.-") and ok(269890, "CHF 2 698.90")
    assert not ok(80090, "Police 1800.90") and not ok(45000, "450.50") and not ok(36781, "355.56 und 12.25")


def test_contract_read_and_forecast(client, monkeypatch):
    monkeypatch.setattr(contracts, "_get", lambda p, **k: {"id": 7, "title": "Muster Police", "created": "2025-02-04", "content": "Jahresprämie CHF 600.05 zahlbar im Juli. " * 3})
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: {"name": "Muster Gebäude", "amount": 600.05, "interval": "yearly", "due_month": 7,
                                                        "start": "2025-07", "end": None, "quote": "600.05", "category": "Versicherungen"})
    charge(client, "2026-07-03", "Muster Versicherung; E-BILL", 60005)
    charge(client, "2026-07-04", "Muster Versicherung; E-BILL", 43000)
    r = client.post("/api/contracts/7/read").json()
    assert (r["amount_rp"], r["match_text"], r["last_paid"], r["warnings"]) == (60005, "Muster Versicherung", "2026-07-03", [])
    client.post("/api/recurring", json=item(name=r["name"], amount_rp=60005, interval="yearly", due_month=7, start_month="2026-07",
                                            match_text=r["match_text"], match_amount=True, doc_id=7))
    s = client.get("/api/summary?month=2026-07").json()
    assert (s["fixed_rp"], s["variable_rp"]) == (5000, 43000)  # nur die passende Zahlung ist abgedeckt
    assert client.post("/api/contracts/7/read").json()["existing"][0]["linked"]
    f = client.get("/api/forecast").json()
    assert [m["month"][5:] for m in f["months"] if m["special"]] == ["07"] and f["fixed_rp"] == 60005


def test_yearly_bill_is_suggested_from_two_years(client):
    text = ("Abschlussdatum;Belastung;Gutschrift;Beschreibung1\n2025-05-16;-50.00;;Spende Verein\n2025-06-01;-30.00;;Laden Muster\n"
            "2026-05-15;-52.00;;Spende Verein\n2026-06-02;-80.00;;Laden Muster\n2026-12-17;-175.00;;SBB Swiss Pass\n")
    iid = client.post("/api/imports", files={"file": ("a.csv", text.encode())}, data={"source": "bank"}).json()["id"]
    client.post(f"/api/imports/{iid}/confirm", json={"rows": client.get(f"/api/imports/{iid}").json()["rows"]})
    s = client.get("/api/suggestions").json()
    assert [(x["name"], x["interval"], x["due_month"], x["amount_rp"]) for x in s] == [("Spende Verein", "yearly", 5, 5200)]
    client.post("/api/recurring", json={k: s[0][k] for k in s[0] if k not in ("key", "count", "last", "reason")})
    assert client.get("/api/suggestions").json() == []


def test_policy_number_links_payment(client, monkeypatch):
    assert contracts.policy_numbers("Police 11.333.555", "Police Nr. G-1234-0560") and set(contracts.policy_numbers("Police 11.333.555", "Police Nr. G-1234-0560")) == {"11333555", "12340560"}
    ref = "Muster Versicherung; Referenz-Nr. QRR: 11 11111 22222 17012 34056 00007"
    assert contracts.ref_text(ref, "12340560") == "12 34056 0" and contracts.ref_text(ref, "9999999") is None
    monkeypatch.setattr(contracts, "_get", lambda p, **k: {"id": 7, "title": "Muster Police", "created": "2025-02-04", "content": "Police Nr. G-1234-0560 Jahresprämie 600.05 " * 2})
    monkeypatch.setattr(contracts, "file", lambda i: (b"%PDF", "application/pdf"))
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: {"name": "Muster Gebäude", "amount": 600.05, "interval": "monthly", "due_month": 1,
                                                        "start": None, "end": None, "quote": "", "category": None})
    charge(client, "2025-08-06", ref.replace("11 90002", "13 00001"), 60005)
    charge(client, "2026-07-27", ref, 70085)
    charge(client, "2026-07-28", "Muster Versicherung; Referenz-Nr. QRR: 04 11111 22222 33333 01133 35554", 43000)
    r = client.post("/api/contracts/7/read").json()
    assert (r["amount_rp"], r["interval"], r["due_month"], r["match_text"]) == (70085, "yearly", 7, "12 34056 0")
    assert "600.05" in r["warnings"][0]
    client.post("/api/recurring", json=item(name="Gebäude", amount_rp=70085, interval="yearly", due_month=7, start_month="2026-07", match_text=r["match_text"], doc_id=7))
    assert client.get("/api/contracts/7/file").content == b"%PDF"
    assert client.get("/api/summary?month=2026-07").json()["variable_rp"] == 43000


def test_salary_with_pensum_allowance_and_13th(client):
    pay = item(kind="income", name="BADWELT", amount_rp=310000, pensum=50, allowance_rp=50000, extra_rp=260000, match_text="badwelt")
    client.post("/api/recurring", json=pay)
    assert client.post("/api/recurring", json={**pay, "allowance_rp": 999999}).status_code == 422
    charge(client, "2026-11-25", "BADWELT Musterstadt", -310000, "income")
    inc = lambda m: client.get(f"/api/summary?month={m}").json()["income_rp"]
    assert (inc("2026-11"), inc("2026-12")) == (310000, 310000 + 260000)  # Dezember noch nicht gebucht: samt 13.
    f = client.get("/api/forecast").json()
    assert f["income_exact"] and f["income_rp"] == 310000 * 12 + 260000


def test_contract_without_text_uses_ocr(client, monkeypatch):
    monkeypatch.setattr(contracts, "_get", lambda p, **k: {"id": 7, "title": "x", "created": "2026-11-09", "content": " \n \x00 " * 300})
    monkeypatch.setattr(contracts, "ocr", lambda i: "Prämienrechnung Police Nr. G-1234-5678 Betrag zu unseren Gunsten CHF 400.10")
    monkeypatch.setattr(llm, "ask_json", lambda sys, text, *a, **k: {"name": "Rechtshilfe", "amount": 400.10 if "400.10" in text else None, "interval": "yearly",
                                                                   "due_month": 1, "start": None, "end": None, "quote": "", "category": None})
    r = client.post("/api/contracts/7/read").json()
    assert r["amount_rp"] == 40010 and r["numbers"] == ["12345678"] and not r["warnings"]


def test_new_invoice_beats_last_payment(client, monkeypatch):
    monkeypatch.setattr(contracts, "_get", lambda p, **k: {"id": 8, "title": "Rechnung", "created": "2026-11-09", "content": "Police Nr. G-1234-5678 vom 01.01.2027 bis 31.12.2027 CHF 400.10 " * 2})
    monkeypatch.setattr(llm, "ask_json", lambda *a, **k: {"name": "Rechtshilfe Rechtsschutz", "amount": 400.10, "interval": "yearly", "due_month": 1,
                                                        "start": "2027-01", "end": "2027-12", "quote": "", "category": None})
    charge(client, "2026-01-26", "Rechtshilfe; Referenz-Nr. QRR: 00 11111 22222 33333 01234 56787", 35510)
    rid = client.post("/api/recurring", json=item(name="Rechtshilfe", amount_rp=35510, interval="yearly", due_month=1, match_text="01234 5678")).json()["id"]
    r = client.post("/api/contracts/8/read").json()
    assert r["amount_rp"] == 40010 and r["existing"][0]["id"] == rid and not r["warnings"]
    client.post(f"/api/recurring/{rid}/change", json={"from_month": "2027-01", "amount_rp": 40010, "doc_id": 8})
    new = next(x for x in client.get("/api/recurring").json() if x["start_month"] == "2027-01")
    assert (new["amount_rp"], new["doc_id"]) == (40010, 8)


def test_loan_balance_and_end(client):
    for m in ("10", "11"):
        charge(client, f"2026-{m}-26", "Hans Beispiel; Haus", 45000)
    client.post("/api/recurring", json=item(name="Darlehen", amount_rp=45000, match_text="hans beispiel", loan_rp=5000000))
    client.post("/api/recurring", json=item(name="Hypothek", amount_rp=95000, match_text="bank", loan_rp=70000000, loan_interest=True))
    r = {x["name"]: x["loan"] for x in client.get("/api/recurring").json()}
    assert r["Darlehen"] == {"paid_rp": 90000, "open_rp": 4910000, "count": 2, "ends": "2036-01"}  # noch 110 Raten
    assert r["Hypothek"]["open_rp"] == 70000000 and r["Hypothek"]["ends"] is None


def test_every_four_months(client):
    client.post("/api/recurring", json=item(name="Strom", amount_rp=112000, interval="fourmonthly", due_month=3))
    due = [m for m in range(1, 13) if client.get(f"/api/summary?month=2026-{m:02}").json()["due"]]
    assert due == [3, 7, 11]
    assert client.get("/api/summary?month=2026-05").json()["fixed_rp"] == 28000


def test_power_estimate(client, monkeypatch):
    from datetime import datetime, timedelta
    from app import power
    assert [power.period(m) for m in ("2026-12", "2027-01", "2027-02", "2026-09")] == [
        ("2026-10", "2027-01"), ("2026-10", "2027-01"), ("2027-02", "2027-05"), ("2026-06", "2026-09")]
    rows = [(datetime(2026, 8, 1) + timedelta(days=n), 40) for n in range(138)]  # bis und mit 16.12.
    r = power.overview(rows, datetime(2026, 12, 17))
    assert r["used_kwh"] == 77 * 40 and r["total_kwh"] == 123 * 40 and r["complete"] and r["paid_month"] == "2027-03"
    assert r["estimate_rp"] == round(4920 * power.RP_PER_KWH + 4 * power.BASE_RP)
    assert power.overview([], datetime(2026, 12, 17)) is None
    monkeypatch.setattr(power, "URL", "")
    assert client.get("/api/power").json() is None
    monkeypatch.setattr(power, "URL", "http://127.0.0.1:1")
    power._cache.clear()
    assert client.get("/api/power").status_code == 503


def test_card_limits(client):
    client.put("/api/cards", json={"name": "Karte A", "limit_rp": 150000, "from_month": "2026-12"})
    client.put("/api/cards", json={"name": "karte a", "limit_rp": 140000, "from_month": "2026-12"})   # ändert, legt nicht doppelt an
    client.put("/api/cards", json={"name": "Karte B", "limit_rp": 150000, "from_month": "2026-12"})
    assert len(client.get("/api/cards").json()) == 2
    charge(client, "2026-12-03", "Migros", 20000)
    charge(client, "2026-12-04", "Bankzahlung", 5000)
    with db.session() as c:
        iid = c.execute("INSERT INTO imports(filename,sha256,account,source,status) VALUES ('a','a','Karte A','card','done')").lastrowid
        c.execute("UPDATE transactions SET import_id=? WHERE description='Migros'", (iid,))
        t = __import__("app.budget", fromlist=["x"]).month_totals(c, "2026-12")
    assert t["_card_rp"] == 20000 and t["variable_rp"] == 25000
    a, b = client.get("/api/summary?month=2026-12").json()["cards"]
    assert a["spent_rp"] == 20000 and a["limit_rp"] == 140000 and b["spent_rp"] is None
    assert client.get("/api/summary?month=2026-11").json()["cards"] == []


def test_forecast_uses_card_limits(client, monkeypatch):
    from app import forecast
    from datetime import date
    charge(client, "2026-11-03", "Migros", 400000)
    charge(client, "2026-11-04", "Bankzahlung", 50000)
    with db.session() as c:
        iid = c.execute("INSERT INTO imports(filename,sha256,account,source,status) VALUES ('a','a','Karte A','card','done')").lastrowid
        c.execute("UPDATE transactions SET import_id=? WHERE description='Migros'", (iid,))
        assert forecast.forecast(c, date(2026, 12, 17))["variable_month_rp"] == 450000
        c.execute("INSERT INTO cards(name,limit_rp,from_month) VALUES ('Karte A',150000,'2026-12')")
        f = forecast.forecast(c, date(2026, 12, 17))
        assert f["variable_month_rp"] == 150000 and f["card_before_rp"] == 400000
        c.execute("INSERT INTO balances(name,kind,amount_rp,as_of) VALUES ('Konto','bank',1000000,'2026-12-17'),('Karte A','card',90000,'2026-12-17')")
        c.execute("INSERT INTO transactions(import_id,date,description,merchant_key,amount_rp,kind) VALUES (?,'2026-12-16','x','X',20000,'purchase')", (iid,))
        m = forecast.forecast(c, date(2026, 12, 17))["months"]
        assert m[0]["start_rp"] == 930000 and [x["bill_rp"] for x in m[:3]] == [150000, 150000, 150000]
        assert [x["end_rp"] for x in m[:3]] == [780000, 630000, 480000]
        m = forecast.forecast(c, date(2027, 1, 5))["months"]   # laufende Rechnung bis zur Limite im Saldo des laufenden Monats
        assert m[0]["start_rp"] == 780000 and m[0]["bill_rp"] == 150000


def test_paid_a_month_early_counts_once(client):
    from datetime import date
    from app import budget, forecast
    client.post("/api/recurring", json=item(name="Katze", amount_rp=6660, interval="yearly", due_month=1, start_month="2026-12", match_text="44431"))
    client.post("/api/recurring", json=item(name="Auto A", amount_rp=30400, interval="yearly", due_month=1, start_month="2026-01", match_text="Amt"))
    client.post("/api/recurring", json=item(name="Auto B", amount_rp=11100, interval="yearly", due_month=1, start_month="2026-01", match_text="Amt"))
    special = lambda c: {x["name"] for m in forecast.forecast(c, date(2026, 12, 20))["months"] if m["month"] == "2027-01" for x in m["special"]}
    with db.session() as c:
        assert special(c) == {"Katze", "Auto A", "Auto B"}
    charge(client, "2026-12-21", "Muster 44431", 6660)
    charge(client, "2026-12-21", "Amt", 11100)
    with db.session() as c:
        assert special(c) == {"Auto A"}   # gleicher Absender, anderer Betrag bleibt offen
        assert [x["name"] for x in budget.cash(c, date(2027, 1, 3))["expense"]] == ["Auto A"]
    assert {d["name"]: d["paid"] for d in client.get("/api/summary?month=2027-01").json()["due"]} == {"Katze": True, "Auto A": False, "Auto B": True}


def test_due_shows_paid(client):
    client.post("/api/recurring", json=item(name="Steuern", amount_rp=400035, interval="yearly", due_month=12, match_text="gemeinde"))
    client.post("/api/recurring", json=item(name="3a", amount_rp=50000, interval="yearly", due_month=12))
    charge(client, "2026-12-17", "Einwohnergemeinde", 400035)
    assert {d["name"]: d["paid"] for d in client.get("/api/summary?month=2026-12").json()["due"]} == {"Steuern": True, "3a": False}


def test_cash_at_month_end(client):
    from datetime import date
    from app import budget
    client.put("/api/balances", json={"name": "Konto", "kind": "bank", "amount_rp": 100000})
    client.put("/api/balances", json={"name": "Karte", "kind": "card", "amount_rp": 30000})
    client.post("/api/recurring", json=item(kind="income", name="Lohn", amount_rp=500000, match_text="firma", extra_rp=100000, extra_month=12))
    client.post("/api/recurring", json=item(name="Miete", amount_rp=90000, match_text="miete"))
    client.post("/api/recurring", json=item(name="Leasing", amount_rp=20000, match_text="leasing"))
    client.post("/api/recurring", json=item(name="Police", amount_rp=7000, interval="yearly", due_month=3))
    charge(client, "2026-12-02", "Miete", 90000)
    with db.session() as c:
        r = budget.cash(c, date(2026, 12, 17))
    assert r["total_rp"] == 100000 - 30000 + 600000 - 20000   # Karte am 10. Januar fällig, zählt im Dezember
    assert [x["name"] for x in r["expense"]] == ["Leasing"]
    assert [(x["name"], x["amount_rp"], x["date"]) for x in r["done"]] == [("Miete", -90000, "2026-12-02")]
    with db.session() as c:
        assert budget.cash(c, date(2027, 1, 5))["total_rp"] == 100000 - 30000 + 500000 - 110000
    charge(client, "2026-11-24", "Leasing AG", 20000)
    with db.session() as c:
        assert budget.cash(c, date(2026, 12, 17))["expense"][0]["day"] == 24


def test_plan_of_next_month(client):
    from datetime import date
    from app import forecast
    client.post("/api/recurring", json=item(kind="income", name="Firma", person="Alexander", amount_rp=500000, extra_rp=100000, extra_month=12))
    client.post("/api/recurring", json=item(name="Miete", amount_rp=90000))
    client.post("/api/recurring", json=item(name="Police", amount_rp=7000, interval="yearly", due_month=1))
    with db.session() as c:
        assert forecast.forecast(c, date(2026, 12, 17))["months"][0]["end_rp"] is None   # ohne Kontostand kein Stand
    client.put("/api/balances", json={"name": "Konto", "kind": "bank", "amount_rp": 10000})
    with db.session() as c:
        m = forecast.forecast(c, date(2026, 12, 17))["months"]
    assert [i["name"] for i in m[0]["incomes"]] == ["Firma"] and m[0]["monthly"][0]["name"] == "Miete"
    assert m[0]["result_rp"] == 500000 - 97000 and m[0]["start_rp"] == 10000 + 600000 - 90000
    assert m[1]["start_rp"] == m[0]["end_rp"] == m[0]["start_rp"] + m[0]["result_rp"]
    assert m[11]["incomes"][0]["extra"] and m[11]["incomes"][0]["amount_rp"] == 600000


def test_result_counts_bills_when_paid(client):
    client.post("/api/recurring", json=item(kind="income", name="Lohn", amount_rp=500000))
    client.post("/api/recurring", json=item(name="Steuern", amount_rp=120000, interval="yearly", due_month=12, match_text="gemeinde"))
    charge(client, "2026-11-17", "Migros", 10000)
    charge(client, "2026-12-17", "Gemeinde", 120000)
    nov, dec = (client.get(f"/api/summary?month=2026-{m}").json() for m in (11, 12))
    assert nov["left_rp"] == 480000 and nov["result_rp"] == 490000
    assert dec["left_rp"] == 490000 and dec["result_rp"] == 380000


def test_bill_month_and_unbilled_card(client, monkeypatch):
    from app import budget
    m = lambda d: budget.bill_month({"date": d, "amount_rp": 1})
    assert [m(d) for d in ("2026-12-14", "2026-11-09", "2026-08-10", "2026-08-28", "2027-01-08")] == [
        "2026-11", "2026-10", "2026-07", "2026-08", "2026-12"]
    with db.session() as c:
        c.execute("INSERT INTO balances(name,kind,amount_rp,as_of) VALUES ('Karte B','card',44000,'2026-12-17')")
        assert budget.month_totals(c, "2026-12")["variable_rp"] == 44000
        iid = c.execute("INSERT INTO imports(filename,sha256,account,source,status) VALUES ('b','b','Konto','bank','done')").lastrowid
        c.execute("INSERT INTO transactions(import_id,date,description,merchant_key,amount_rp,kind) VALUES (?,'2027-01-11','UBS Card Center AG','UBS',50000,'transfer')", (iid,))
        assert budget.month_totals(c, "2026-12")["variable_rp"] == 50000   # die echte Rechnung ersetzt den offenen Betrag
        assert budget.month_totals(c, "2027-01")["variable_rp"] == 0


def test_pensum_change_from_month_and_undo(client):
    pay = item(kind="income", name="BADWELT", amount_rp=300000, pensum=50, allowance_rp=50000, extra_rp=240000, start_month="2026-04")
    rid = client.post("/api/recurring", json=pay).json()["id"]
    inc = lambda: {m["month"]: m["income_rp"] for m in client.get("/api/forecast").json()["months"]}
    before = inc()
    put = lambda **k: client.put(f"/api/recurring/{rid}/pensum", json={"from_month": "2027-07", "pensum": 80, **k}).status_code
    assert put(from_month="2026-04") == put(pensum=101) == 422
    assert put() == 200
    after = inc()
    assert after["2027-06"] == 300000 and after["2027-07"] == 250000 * 80 // 50 + 50000
    assert after["2027-12"] == 450000 + 240000 * 65 // 50   # 13. nach dem Schnitt: halbes Jahr 50%, halbes 80%
    assert put(pensum=0) == 200 and inc()["2027-07"] == 50000  # gleicher Monat ersetzt
    put()
    # Lohnerhöhung ab September gilt für die dann laufenden 80%
    new = client.post(f"/api/recurring/{rid}/change", json={"from_month": "2027-09", "amount_rp": 460000}).json()["id"]
    assert inc()["2027-08"] == 450000 and inc()["2027-09"] == 460000
    assert next(r for r in client.get("/api/recurring").json() if r["id"] == new)["pensum"] == 80
    client.delete(f"/api/recurring/{new}")
    assert client.delete(f"/api/recurring/{rid}/pensum/2027-07").status_code == 200
    assert client.delete(f"/api/recurring/{rid}/pensum/2027-07").status_code == 404
    assert {m: v for m, v in inc().items() if m < "2027-09"} == {m: v for m, v in before.items() if m < "2027-09"}


def test_month_view_matches_result_and_cash(client, monkeypatch):
    from app import budget, month as mv
    from datetime import date
    client.post("/api/recurring", json=item(kind="income", name="Firma", person="Alex", amount_rp=500000, match_text="firma ag"))
    client.post("/api/recurring", json=item(kind="income", name="Laden", person="Julia", amount_rp=200000))
    client.post("/api/recurring", json=item(name="Miete", amount_rp=90000, match_text="vermieter", category_id=3))
    client.post("/api/recurring", json=item(name="Police", amount_rp=60000, interval="yearly", due_month=12, category_id=5))
    client.post("/api/recurring", json=item(name="Steuern", amount_rp=100000, interval="yearly", due_month=12, match_text="gemeinde", category_id=15))
    charge(client, "2026-12-01", "Firma AG", -510000, "income")
    charge(client, "2026-12-02", "Gemeinde", 101000)
    charge(client, "2026-12-03", "Coop", 5000)
    charge(client, "2026-12-04", "TWINT Max", -3000, "credit")
    charge(client, "2026-12-05", "Umbuchung", 7000, "transfer")
    cat3, cat5, cat15 = (next(x["name"] for x in client.get("/api/categories").json() if x["id"] == n) for n in (3, 5, 15))
    client.put("/api/balances", json={"name": "Karte B", "kind": "card", "amount_rp": 40000})
    total = lambda b: sum(g["amount_rp"] for g in b["income"]) - sum(g["amount_rp"] for g in b["expense"])
    with db.session() as c:
        c.execute("UPDATE balances SET as_of='2026-12-17'")
        # hochgeladen, aber noch nicht bestätigt: der offene Betrag zählt weiter
        c.execute("INSERT INTO imports(filename,sha256,account,source,status) VALUES ('b','b','Karte B','card','review')")
        for m in ("2026-10", "2026-11", "2026-12", "2028-03"):
            v = mv.view(c, m, date(2026, 12, 17))
            assert total(v["booked"]) + total(v["open"]) == budget.month_totals(c, m)["result_rp"]
            for g in v["booked"]["income"] + v["booked"]["expense"] + v["open"]["expense"]:
                assert g["amount_rp"] == sum(i["amount_rp"] for i in g["items"])
        v = mv.view(c, "2026-12", date(2026, 12, 17))
        names = lambda gs: {g["name"]: g["amount_rp"] for g in gs}
        assert names(v["booked"]["income"]) == {"Lohn Alex": 510000, "Gutschriften & TWINT": 3000}
        assert names(v["booked"]["expense"]) == {cat15: 101000, "Ohne Kategorie": 5000, "Kreditkarte ohne Details": 40000}
        assert names(v["open"]["income"]) == {"Lohn Julia": 200000}
        assert names(v["open"]["expense"]) == {cat3: 90000, cat5: 60000}
        f = budget.cash(c, date(2026, 12, 17))
        assert sum(i["amount_rp"] for i in f["expense"]) == 150000
        from app import forecast
        for m in forecast.forecast(c, date(2026, 12, 17))["months"]:
            assert total(mv.view(c, m["month"], date(2026, 12, 17))["open"]) == m["result_rp"]


def test_eaters(client):
    from app import eaters
    from datetime import date
    assert [eaters.shop(k) for k in ("COOP KRIENS", "TWINT COOP", "WWW COOPATHOME", "PAYPAL JYSK", "SBB EASYRIDE", "TWINT K.K. 079***0000 CHE")] == [
        "Coop", "Coop", "Coop", "Jysk", "SBB", "TWINT an K.K. 079***0000"]
    charge(client, "2026-07-03", "Coop Luzern", 3000)
    for d, text, rp, kind in (("2026-09-02", "Coop Luzern", 9000, "purchase"), ("2026-11-02", "TWINT *Coop", 1500, "purchase"), ("2026-10-05", "Spital", 105000, "purchase"),
                              ("2026-10-06", "Max", 70000, "transfer"), ("2026-11-10", "Zahlung", -90000, "payment"), ("2026-12-02", "Coop Luzern", 4000, "purchase")):
        charge(client, d, text, rp, kind)
    charge(client, "2026-06-01", "Coop Luzern", 0)
    with db.session() as c:
        iid = c.execute("INSERT INTO imports(filename,sha256,account,source,status) VALUES ('a','a','Karte A','card','done')").lastrowid
        c.execute("UPDATE transactions SET import_id=?", (iid,))
        r = eaters.report(c, date(2026, 12, 17), 3)
        assert (r["first"], r["last"], r["total_rp"], r["avg_rp"], r["before_rp"]) == ("2026-09", "2026-11", 115500, 38500, 1000)
        assert [(s["name"], s["avg_rp"], s["count"], s["before_rp"]) for s in r["shops"]] == [("Coop", 3500, 2, 1000)]
        assert [b["amount_rp"] for b in r["big"]] == [105000] and r["small"] == {"count": 0, "avg_rp": 500}
        assert eaters.report(c, date(2026, 12, 17), 0)["total_rp"] == 4000
        assert eaters.report(c, date(2026, 12, 17), 3, "Karte B")["total_rp"] == 0


def test_chat_tools_and_undo(client, monkeypatch):
    import json
    from app import chat
    client.put("/api/balances", json={"name": "Lohnkonto Alex", "kind": "bank", "amount_rp": 100000})
    client.put("/api/balances", json={"name": "Karte Alex", "kind": "card", "amount_rp": 5000})
    assert chat.numbers("am 2026-12-17 CHF110 und 1'250.50, 12,5 Fr. 110.-") == {11000, 125050, 1250}
    script = []

    def fake(messages, tools):
        step = script.pop(0)
        if isinstance(step, str):
            return {"role": "assistant", "content": step}
        return {"role": "assistant", "content": "", "tool_calls": [{"id": "x", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}} for n, a in step]}
    monkeypatch.setattr(chat, "ask", fake)

    def say(text, *steps):
        script[:] = steps
        r = client.post("/api/chat", json={"messages": [{"role": "user", "content": text}]})
        return [json.loads(x) for x in r.text.splitlines()][-1]
    stand = lambda: {b["name"]: b["amount_rp"] for b in client.get("/api/cash").json()["accounts"]}
    txs = lambda: [t for m in {str(__import__("datetime").date.today())[:7]} for t in client.get(f"/api/transactions?month={m}").json()]
    book = ("buchung_eintragen", {"betrag": 110, "richtung": "eingang", "text": "Anna via TWINT", "konto": "Lohnkonto Alex"})
    r = say("ich hab 110 chf via twint von Anna bekommen", [book], [book], "Eingetragen: 110.00")   # zweiter gleicher Aufruf bucht nicht nochmals
    assert len(r["actions"]) == 1 and r["unknown"] == [] and stand()["Lohnkonto Alex"] == 111000
    assert [(t["amount_rp"], t["kind"], t["description"]) for t in txs()] == [(-11000, "credit", "Anna; Gutschrift UBS TWINT")]
    aid = r["actions"][0]["id"]
    assert client.post(f"/api/chat/undo/{aid}").status_code == 200 and client.post(f"/api/chat/undo/{aid}").status_code == 409
    assert stand()["Lohnkonto Alex"] == 100000 and txs() == []
    # Betrag, den niemand geschrieben hat, wird nicht gebucht
    r = say("ich habe Geld bekommen", [book], "Wie viel?")
    assert r["actions"] == [] and txs() == []
    r = say("Coop 45.50 mit Karte", [("buchung_eintragen", {"betrag": 45.5, "richtung": "ausgabe", "text": "Coop", "konto": "Karte Alex"})], "ok, total CHF 999.00", "ok, total CHF 999.00")
    assert stand()["Karte Alex"] == 9550 and r["unknown"] == ["999.00"]
    client.put("/api/balances", json={"name": "Konto Julia", "kind": "bank", "amount_rp": 0})
    julia = ("buchung_eintragen", {"betrag": 20, "richtung": "ausgabe", "text": "Migros", "konto": "Konto Julia"})
    assert say("20 Migros bezahlt", [julia], "hm")["actions"] == []   # fremdes Konto nur, wenn es genannt wird
    r = say("Karte mit 50 bezahlt", [("uebertrag", {"von": "Lohnkonto Alex", "nach": "Karte Alex", "betrag": 50})], "ok")
    assert (stand()["Lohnkonto Alex"], stand()["Karte Alex"], len(txs())) == (95000, 4550, 1)
    client.post(f"/api/chat/undo/{r['actions'][0]['id']}")
    assert (stand()["Lohnkonto Alex"], stand()["Karte Alex"]) == (100000, 9550)
    say("mach das rückgängig", [("rueckgaengig", {})], "weg")
    assert stand()["Karte Alex"] == 5000 and txs() == []
    client.post("/api/recurring", json=item(name="Leasing", car="Kombi", amount_rp=90000))
    client.post("/api/recurring", json=item(name="Steuer Kombi", car="Kombi", amount_rp=12000, interval="yearly"))
    with db.session() as c:
        ctx = {"today": __import__("datetime").date.today()}
        assert chat.t_fixkosten(c, ctx, nur_autos=True)["total_pro_auto"] == {"Kombi": 910.0}
        assert chat.t_rechnen(c, ctx, "(900+10)*12") == {"resultat": 10920}
        for name in ("monat", "prognose", "kontostaende", "kreditkarten", "loehne", "buchungen_suchen"):
            json.dumps(chat.RUN[name](c, ctx))


def test_only_allowed_tailscale_users(client, monkeypatch):
    monkeypatch.setattr(main, "USERS", {"alex@example.com"})
    get = lambda **h: client.get("/api/categories", headers={k.replace("_", "-"): v for k, v in h.items()}).status_code
    assert get() == 200 and get(tailscale_user_login="Alex@example.com", x_forwarded_for="100.1.1.1") == 200
    assert get(tailscale_user_login="fremd@example.com", x_forwarded_for="100.1.1.1") == 403
    assert get(x_forwarded_for="100.1.1.1") == 403
    monkeypatch.setattr(main, "USERS", set())
    assert get(tailscale_user_login="", x_forwarded_for="100.1.1.1") == 403


def test_chat_income_and_future_bonus(client):
    from app import chat
    from datetime import date
    client.put("/api/balances", json={"name": "Lohnkonto Alex", "kind": "bank", "amount_rp": 0})
    today = date.today()
    ctx = lambda t: {"today": today, "said": chat.numbers(t), "actions": [], "undone": [], "person": "Alexander", "text": t}
    with db.session() as c:
        chat.t_buchung(c, ctx("Feuerwehrsold 1300.20"), 1300.2, "eingang", "Feuerwehrsold", "Lohnkonto Alex", einkommen=True)
        chat.t_buchung(c, ctx("Babysitting 120"), 120, "eingang", "Babysitting", "Lohnkonto Alex")
        chat.t_buchung(c, ctx("Rückzahlung 30"), 30, "eingang", "Rückzahlung Mittagessen", "Lohnkonto Alex")
        nxt = budget.add_months(today.isoformat()[:7], 1)
        chat.t_fixposten(c, ctx("Prämie 1000 im Januar"), "Vermittlungsprämie", 1000, "once", nxt, richtung="einnahme")
        try:
            chat.t_fixposten(c, ctx("Prämie 1000"), "x", 1000, "once", "2020-01", richtung="einnahme")
            raise AssertionError("vergangener Monat")
        except chat.ToolError:
            pass
    m = today.isoformat()[:7]
    assert client.get(f"/api/summary?month={m}").json()["income_rp"] == 130020 + 12000
    f = client.get("/api/forecast").json()["months"][0]
    assert {i["name"]: (i["person"], i["amount_rp"]) for i in f["incomes"]} == {"Vermittlungsprämie": ("Alexander", 100000)}


def test_chat_day_must_be_said():
    from datetime import date

    from app import chat
    today = date(2026, 12, 18)
    ok = lambda text, day: chat.said_day({"text": text, "today": today}, date(2026, *day))
    assert not ok("Julia hat den Lohn samt 13. Monatslohn bekommen, 5900.00", (12, 13))
    assert not ok("Lohn am 13. Monatslohn inklusive", (12, 13))
    assert not ok("Lohn 5900.00", (12, 13))
    assert ok("Lohn 5900.00", (12, 18))
    assert ok("am 13. kam der Lohn", (12, 13)) and ok("Lohn vom 13.12.", (12, 13)) and ok("13. Dezember", (12, 13))
    assert ok("gestern bezahlt", (12, 17)) and ok("am Montag bezahlt", (12, 14))
    assert not ok("am 13. November", (12, 13))


def test_manual_entry_not_counted_twice_on_import(client):
    with db.session() as c:
        for d, text, rp, kind in [("2026-12-18", "BADWELT Musterstadt AG; Lohn Julia", -590000, "income"),
                                  ("2026-12-17", "Herr Max Muster u/o Frau Anna,; Gutschrift UBS TWINT", -11000, "credit"),
                                  ("2026-12-17", "Znüni", 2000, "purchase")]:
            c.execute("INSERT INTO transactions(date,description,merchant_key,amount_rp,kind) VALUES (?,?,?,?,?)",
                      (d, text, main.parsing.merchant_key(text), rp, kind))
        row = lambda d, text, rp, kind: {"date": d, "description": text, "amount_rp": rp, "kind": kind}
        rows = [row("2026-12-17", "BADWELT Musterstadt AG;9999 Musterstadt; Saläreingang", -590000, "income"),
                row("2026-12-25", "BADWELT Musterstadt AG;9999 Musterstadt; Saläreingang", -310000, "income"),
                row("2026-12-18", "Muster, Max; Gutschrift UBS TWINT", -11000, "credit"),
                row("2026-12-19", "Muster, Max; Gutschrift UBS TWINT", -11000, "credit"),
                row("2026-12-17", "Volg St. Gallen", 2000, "purchase"),
                row("2027-01-25", "BADWELT Musterstadt AG; Saläreingang", -590000, "income")]
        main.mark_duplicates(c, rows, "bank")
    assert [r["duplicate"] for r in rows] == ["sure", None, "sure", None, "maybe", None]
    assert "18.12.2026 BADWELT" in rows[0]["duplicate_of"]


def test_card_pace(client):
    from datetime import date
    assert budget.card_period(date(2026, 12, 15)) == (date(2026, 11, 16), date(2026, 12, 15))
    assert budget.card_period(date(2027, 1, 3)) == (date(2026, 12, 16), date(2027, 1, 15))
    assert budget.card_period(date(2027, 3, 1)) == (date(2027, 2, 16), date(2027, 3, 15))
    client.put("/api/cards", json={"name": "Karte T", "limit_rp": 150000, "from_month": "2027-01"})
    client.put("/api/balances", json={"name": "Karte T", "kind": "card", "amount_rp": 500000})
    with db.session() as c:
        c.execute("UPDATE balances SET as_of='2026-12-17'")
        iid = c.execute("INSERT INTO imports(filename,sha256,account,source,status) VALUES ('a','a','Karte T','card','done')").lastrowid
        add = lambda d, rp, kind="purchase", imp=iid: c.execute(
            "INSERT INTO transactions(import_id,date,description,merchant_key,amount_rp,kind) VALUES (?,?,'x','X',?,?)", (imp, d, rp, kind)).lastrowid
        add("2026-12-15", 99900), add("2026-12-16", 10000)
        bal = c.execute("SELECT id FROM balances").fetchone()[0]
        act = lambda u: c.execute("INSERT INTO chat_actions(at,text,undo) VALUES ('2026-12-18 08:00:00','',?)", (__import__("json").dumps(u),))
        act({"tx": add("2026-12-18", 1000, imp=None), "balance": {"id": bal, "delta": 1000}})
        p = budget.pace(c, date(2026, 12, 18))
        k = p["cards"][0]
        assert (p["day"], p["days"], k["allowed_rp"], k["spent_rp"], k["ok_from"]) == (3, 31, 14516, 11000, "2026-12-18")   # alte Rechnung zählt nicht
        due = lambda d: [(x["date"], x["amount_rp"]) for x in budget.cash(c, d)["accounts"][0]["due"]]
        assert due(date(2026, 12, 18)) == [("2027-01-10", 489000), ("2027-02-10", 11000)]
        act({"balances": [{"id": bal, "delta": -476676}]})
        c.execute("UPDATE balances SET amount_rp=20024")
        k = budget.pace(c, date(2026, 12, 18))["cards"][0]
        assert (k["spent_rp"], k["ok_from"]) == (20024, "2026-12-20")   # bezahlt: der offene Betrag ist die laufende Periode
        assert due(date(2026, 12, 18)) == [("2027-02-10", 20024)]
        assert due(date(2027, 1, 16))[0][0] == "2027-02-10"   # neue Periode, die Rechnung bleibt am selben Tag fällig
        assert budget.pace(c, date(2026, 12, 15))["cards"] == []   # Limite gilt erst ab der Januar-Rechnung


TAX_2025 = {"kids": 1, "upkeep": 45000, "rental": 18000, "interest": 9000, "pillar_1": 5000, "pillar_2": 3000, "km_1": 15000,
            "meals_1": 1600, "days_2": 100, "km_day_2": 0, "childcare": 0, "other_income": 0, "prepaid": 0}


def test_taxcalc_couple(client):
    """Von Hand nachgerechnetes Beispiel. Gegen eine eigene Verfügung prüfen lohnt sich."""
    from app import taxcalc
    r = taxcalc.assess(2025, {"Alexander": 100000, "Julia": 40000}, {**taxcalc.INPUTS, **TAX_2025, "km_day_2": 30})
    lines = {x["name"]: (x["lu"], x["ch"]) for x in r["lines"]}
    assert lines["Lohn Alexander"] == (100000, 100000) and lines["Unterhalt Haus"] == (-45000, -45000)
    assert lines["Berufskosten Alexander"] == (-(6500 + 1600 + 3000), -(3300 + 1600 + 3000)) and lines["Berufskosten Julia"] == (-(2100 + 1500 + 2000), -(2100 + 1500 + 2000))
    assert [p["name"] for p in r["parts"]][:2] == ["Staatssteuer", "Gemeindesteuer Musterwil"]
    state, commune = (r["parts"][i]["amount_rp"] for i in (0, 1))
    assert abs(commune / state - 2.25 / 1.55) < .001
    for rule in taxcalc.RULES.values():   # Bundestarif ohne Sprünge
        for (a, t, s), (b, u, _) in zip(rule["ch"], rule["ch"][1:]):
            assert abs(t + (b - a) // 100 * s - u) <= 3, (a, b)


def test_premium_reduction(client):
    from app import taxcalc
    inp = {**taxcalc.INPUTS, "kids": 2, "rental": 10000, "upkeep": 50000, "pillar_1": 7000, "interest": 5000}
    calc = lambda wage, **more: taxcalc.ipv(taxcalc.assess(2027, {"Alexander": wage}, {**inp, **more}), {**inp, **more})
    # 100000 + 10000 - 2000 (Unterhalt höchstens 20%) - 3000 Beruf - 5000 Zins - 6600 Versicherung - 18000, Säule 3a zählt nicht
    assert calc(100000) == {"income": 75400, "limit": 98867, "amount_rp": 197760}
    assert calc(130000)["amount_rp"] == 0                                   # über der Grenze
    assert calc(100000, wealth=240000)["income"] == 99400
    low = calc(60000)                                                       # Berufskosten mindestens 2000: auch für die Erwachsenen
    assert low["income"] == 36400 and low["amount_rp"] == 197760 + 663385   # 10704 + 494.40 - 12.54% von 36400, auf 5 Rappen
    assert calc(60000, wealth=300000)["amount_rp"] == 0


def test_taxcalc_forecast_and_simulation(client):
    from datetime import date

    from app import forecast, taxcalc
    for who, rp, extra in (("Alexander", 800000, 800000), ("Julia", 300000, 250000)):
        client.post("/api/recurring", json=item(kind="income", name=f"Firma {who}", person=who, amount_rp=rp, extra_rp=extra, pensum=100 if who == "Alexander" else 50, start_month="2025-01"))
    client.post("/api/recurring", json=item(name="Gemeinde- und Staatssteuern", amount_rp=1100000, interval="yearly", due_month=12, start_month="2025-01"))
    today = date(2026, 12, 18)
    special = lambda: {m["month"]: {x["name"]: x["amount_rp"] for x in m["special"]} for m in forecast.forecast(c, today)["months"]}
    with db.session() as c:
        assert special()["2027-12"] == {"Gemeinde- und Staatssteuern": 1100000}   # ohne Angaben bleibt alles beim Alten
        assert taxcalc.overview(c, today, []) == {"years": []}
    base = {**TAX_2025, "kids": 2, "km_day_2": 42}
    assert client.put("/api/taxcalc/2026", json={**base, "upkeep": 10000, "prepaid": 10400}).status_code == 200
    assert client.put("/api/taxcalc/2027", json={**base, "upkeep": 0}).status_code == 200
    with db.session() as c:
        y26, y27 = taxcalc.overview(c, today, [])["years"]
        assert y27["flat_upkeep"] and not y26["flat_upkeep"] and y27["taxable_lu"] > y26["taxable_lu"]
        s = special()
        assert s["2027-03"] == {"Direkte Bundessteuer 2026 (Steuerrechner)": y26["federal_rp"]}
        assert s["2027-12"] == {"Staats- und Gemeindesteuern 2027 (Steuerrechner)": y27["state_rp"], "Guthaben Steuern 2026 (Steuerrechner)": y26["state_rp"] - 1040000}
        rid = next(i["id"] for i in budget.recurring(c) if i["person"] == "Alexander")
        sim = taxcalc.overview(c, today, [(rid, "2027-01", 80)])["years"]
        assert sim[0]["sim_total_rp"] == y26["total_rp"] and sim[1]["sim_total_rp"] < y27["total_rp"] - 150000
        o = taxcalc.overview(c, today, [(rid, "2027-06", 50)])["ipv"]   # zählt als ganzes Jahr
        assert o["now"]["amount_rp"] == 0 and o["sim"] == taxcalc.overview(c, today, [(rid, "2027-01", 50)])["ipv"]["sim"] and o["sim"]["amount_rp"] >= 197760
    assert client.get(f"/api/taxcalc?sim={rid}:2027-01:80").status_code == 200 and client.get("/api/taxcalc?sim=x").status_code == 422


ETAX = """<data domain="d"><domain id="d"><version><value key="x">1</value></version><scope id="/">
<scope id="businessexpenses:0"><scope id="personal:0"><value key="firstName">Alexander</value></scope><scope id="personal:1"><value key="firstName">Julia</value></scope></scope>
<scope id="revenue:0"><scope id="dependent:0"><value key="amount">90000</value><value key="person">p1</value><value key="description">Firma A</value></scope>
<scope id="dependent:1"><value key="amount">30000</value><value key="person">p2</value><value key="description">Firma B</value></scope></scope>
<scope id="children:0"><scope id="children:0"><value key="firstName">Kind</value></scope></scope>
<scope id="debts:0"><scope id="private:0"><scope id="detail:0"><value key="description">Muster Hans und Eva, Dorf</value><value key="amount">50000</value></scope></scope></scope>
<scope id="properties:0"><scope id="property:0"><value key="grossRevenue">18000</value><scope id="maintenance:0"><value key="amount">1228</value></scope>
<scope id="effectiveCostsDetail:0"><value key="amount">1228</value><value key="description">GLB, Bad</value></scope></scope></scope>
</scope></domain></data>"""


def test_taxguide_and_upkeep(client, tmp_path, monkeypatch):
    import json
    import zipfile

    monkeypatch.setattr(tax, "TOKEN", "")
    folder = tmp_path / "steuern" / "2025"
    folder.mkdir(parents=True)
    with zipfile.ZipFile(folder / "a.etax.zip", "w") as z:
        z.writestr("header", json.dumps({"attributes": {"dbId": "abc", "domainModelId": "com.riag.ch.np.lu.2025.1"}}))
        z.writestr("abc/content", ETAX)
    (folder / "hinweise.json").write_text(json.dumps({"lohn_julia": "Achtung"}))
    assert client.get("/api/taxguide").json() is None   # ohne Angaben im Steuerrechner
    client.put("/api/taxcalc/2026", json={**TAX_2025, "kids": 2, "km_day_2": 42, "upkeep": 5000})
    client.post("/api/recurring", json=item(name="Darlehen Hans Muster", amount_rp=40000, match_text="hans muster"))
    with db.session() as c:
        cat = c.execute("SELECT id FROM categories WHERE name='Wohnen & Haus'").fetchone()[0]
        for i, (day, text, rp) in enumerate([("2026-01-26", "GLB Genossenschaft;Bern", 122780), ("2026-05-04", "Storen AG", 300000), ("2026-05-05", "Schrauben", 500),
                                             ("2026-02-26", "Hans Muster;Darlehen", 40000)], 1):
            c.execute("INSERT INTO transactions(id,date,description,amount_rp,kind,category_id,merchant_key) VALUES (?,?,?,?,'purchase',?,?)", (i, day, text, rp, cat, text))
    u = client.get("/api/upkeep/2026").json()
    assert [(x["id"], x["already"], x["counts"]) for x in u["items"]] == [(2, False, None), (1, True, None)]   # Kleines und Darlehen fehlen
    before = client.get("/api/taxcalc").json()["years"][0]
    assert client.put("/api/upkeep/2", json={"counts": True}).status_code == 200 and client.put("/api/upkeep/1", json={"counts": False}).status_code == 200
    after = client.get("/api/taxcalc").json()["years"][0]
    assert after["upkeep_booked"] == 3000 and next(x["lu"] for x in after["lines"] if x["name"] == "Unterhalt Haus") == -8000   # Angabe plus Buchungen
    assert after["total_rp"] <= before["total_rp"]
    assert client.put("/api/upkeep/99", json={"counts": True}).status_code == 404
    g = client.get("/api/taxguide").json()
    rows = {r["key"]: r for s in g["sections"] for r in s["rows"]}
    assert rows["lohn_julia"]["last"] == 30000 and rows["lohn_julia"]["note"] == "Achtung" and (rows["kinder"]["last"], rows["kinder"]["now"]) == (1, 2)
    assert rows["unterhalt"]["now"] == 8000 and rows["schuld_0"]["now"] < 50000 and g["paperless"] is False
    assert client.put("/api/upkeep/2", json={"counts": None}).status_code == 200 and client.get("/api/upkeep/2026").json()["counted_rp"] == 0
    assert [s["key"] for s in g["sections"]] == list(__import__("app.taxguide").taxguide.STEPS) and not g["sections"][0]["done"]
    assert client.put("/api/taxguide/2026/lohn", json={"done": True}).status_code == 200 and client.put("/api/taxguide/2026/quatsch", json={"done": True}).status_code == 404
    assert [s["key"] for s in client.get("/api/taxguide").json()["sections"] if s["done"]] == ["lohn"]
    good = (folder / "a.etax.zip").read_bytes()
    assert client.post("/api/taxguide/file", files={"file": ("x.zip", good)}).json() == {"year": 2025} and len(list(folder.glob("*.etax.zip"))) == 2
    assert client.post("/api/taxguide/file", files={"file": ("x.zip", b"nein")}).status_code == 422 and not list((tmp_path / "steuern").glob("*.tmp"))
    for f in folder.glob("*.etax.zip"):
        f.write_bytes(b"kaputt")
    assert client.get("/api/taxguide").status_code == 422


def test_receipts_catalog(client, monkeypatch):
    from app import contracts, receipts

    assert len(receipts.CATALOG) == len(receipts.BY_CODE) == 216
    assert receipts.share("6.10.1 a") == 0 and receipts.share("6.10.1 d") == 1 and receipts.share("6.4.1 f") * 3 == 2   # Heizöl nein, Kaminfeger ja, Parkett statt anderem Belag 2/3
    docs = [{"id": 1, "title": "GLB Rechnung Boden", "created": "2026-05-01", "tags": [1, 2]}, {"id": 2, "title": "Bauhaus Quittung Bohrer", "created": "2026-05-02", "tags": [1]},
            {"id": 3, "title": "Garage Rechnung", "created": "2026-05-02", "tags": [1, 3]}, {"id": 4, "title": "GLB Rechnung alt", "created": "2026-05-02", "tags": [1, 4]},
            {"id": 5, "title": "Muster Rechnung Storen", "created": "2026-06-01", "tags": [1]}]
    text = {1: "Parkett 900.00 Bohrer 100.00 Total inkl. MWST 1'081.00 " + "x" * 100, 2: "Total 50.00 " + "x" * 100, 5: "Total 200.00 Skonto 196.00 " + "x" * 100}

    def get(path, **params):
        if path == "tags":
            return {"results": [{"id": 1, "name": "Haus"}, {"id": 2, "name": "Steuern 2026"}, {"id": 3, "name": "Fahrzeug"}, {"id": 4, "name": "Steuern 2025"}]}
        return {"results": docs} if path == "documents" else {"content": text[int(path.split("/")[1])]}
    one = lambda code, amount, question=None: {"text": "t", "amount": amount, "why": "w", "code": code, "question": question}
    answers = {"Boden": {"what": "b", "total": 1081, "items": [one("6.4.1 f", 900), one("6.10.4 h", 100)]},
               "Bohrer": {"what": "b", "total": 55, "items": [one("6.10.4 h", 55)]}, "Storen": {"what": "s", "total": 200, "items": [one("6.1.1 Storen a", 200, "Neu oder Ersatz?")]}}
    asked = []
    monkeypatch.setattr(contracts, "_get", get)
    monkeypatch.setattr(tax, "TOKEN", "x")
    monkeypatch.setattr(llm, "ask_json", lambda s, u, *a: asked.append(u) or next(v for k, v in answers.items() if k in u.split("»")[0]))
    with db.session() as c:
        for i, (day, name, rp) in enumerate([("2026-05-28", "GLB Genossenschaft", 108100), ("2026-05-02", "BAUHAUS Oftringen", 5000), ("2026-06-08", "Muster Storen", 19600)], 1):
            c.execute("INSERT INTO transactions(id,date,description,amount_rp,kind,merchant_key) VALUES (?,?,?,?,'purchase',?)", (i, day, name, rp, name))
    assert client.post("/api/upkeep/2026/read").status_code == 200 and len(asked) == 3   # Fahrzeug und Vorjahr nicht
    client.post("/api/upkeep/2026/read")
    assert len(asked) == 3   # Gelesenes bleibt
    u = client.get("/api/upkeep/2026").json()
    got = {x["id"]: x["receipt"] for x in u["items"]}
    assert not u["reading"] and not u["error"] and not u["unpaid"] and {k: v["doc_id"] for k, v in got.items()} == {1: 1, 2: 2, 3: 5}   # 3 über Skonto
    assert got[1]["deduct_rp"] == 64860 and not got[1]["issue"]   # 2/3 von 900 aus 1000, auf den bezahlten Betrag
    assert got[2]["issue"] and got[3]["deduct_rp"] == 0   # Total steht nicht auf dem Beleg
    assert client.put("/api/upkeep/1", json={"counts": True}).status_code == 200 and client.put("/api/upkeep/3", json={"counts": True}).status_code == 200
    assert client.get("/api/upkeep/2026").json()["counted_rp"] == 64860 + 19600   # ohne Anteil laut Katalog gilt der Entscheid von Hand
    assert client.put("/api/receipts/1/0", json={"code": "6.4.1 a"}).status_code == 200 and client.put("/api/receipts/5/0", json={"code": "6.1.1 Storen b"}).status_code == 200
    assert client.get("/api/upkeep/2026").json()["counted_rp"] == 97290 + 19600
    client.put("/api/receipts/1/0", json={"code": "keine"})
    assert [x["counts"] for x in client.get("/api/upkeep/2026").json()["items"] if x["id"] == 1] == [False]
    assert client.put("/api/receipts/1/0", json={"code": "9.9 z"}).status_code == 422 and client.put("/api/receipts/1/7", json={"code": "keine"}).status_code == 404
    assert len(client.get("/api/unterhalt").json()) == 216


def test_docs_overview(client, monkeypatch):
    from app import contracts, docs

    docs._cache["data"] = None
    raw = [("Steueramt Musterwil Kontoauszug 2021", [2]), ("UBS Kontoauszug 2025", [3]), ("Kasse Muster Steuernachweis\n Lena 2025", []), ("Muster Darlehensvertrag Pensionskasse", []), ("Oel-Muster Rechnung Heizöl", [1]),
           ("Muster Police Tierversicherung Mimi", []), ("Sonstwer Rechnung", []), ("Etwas", []), ("Sabag Rechnung", [4])]

    def get(path, **params):
        if path == "tags":
            return {"results": [{"id": 1, "name": "Heizöl"}, {"id": 2, "name": "dup-geprueft"}, {"id": 3, "name": "Alexander Muster"}, {"id": 4, "name": "ersetzt"}]}
        if path == "correspondents":
            return {"results": [{"id": 1, "name": "Unknown"}]}
        if "query" in params:
            assert params["query"] == "heizöl 2025"   # ohne Suchbefehle
            return {"results": [{"id": 4}]}
        return {"results": [{"id": i, "title": t, "created": "2025-01-01", "added": "2026-01-01T10:00", "tags": tags, "correspondent": 1, "page_count": 2} for i, (t, tags) in enumerate(raw)]}
    monkeypatch.setattr(contracts, "_get", get)
    d = client.get("/api/docs").json()["docs"]
    assert [x["topic"] for x in d] == ["steuern", "bank", "gesundheit", "schulden", "haus", "tiere", "einkauf", "rest", "haus"]
    assert d[2]["title"] == "Kasse Muster Steuernachweis Lena 2025" and d[2]["people"] == ["Lena"] and d[1]["people"] == ["Alexander"] and d[1]["sender"] == "UBS"
    assert d[0]["tags"] == [] and d[8]["old"] and not d[0]["old"]
    assert client.get("/api/docs/search", params={"q": "heizöl* (2025)"}).json() == [4] and client.get("/api/docs/search", params={"q": "*"}).json() == []
    docs._cache["data"] = None


def test_android_app(client, tmp_path):
    assert client.get("/api/app/family-tool.apk").status_code == 404
    (tmp_path / "android").mkdir()
    (tmp_path / "android" / "family-tool.apk").write_bytes(b"PK")
    r = client.get("/api/app/family-tool.apk")
    assert r.status_code == 200 and r.headers["content-type"] == "application/vnd.android.package-archive"
    assert client.get("/api/app/pass").status_code == 404   # der Schlüssel daneben bleibt, wo er ist


def test_chat_finds_documents(client, monkeypatch):
    import json
    from app import chat, contracts, docs, tax

    docs._cache["data"] = None
    raw = {1: ("Hornbach Quittung Wandfarbe Dezember 2026", "2024-01-03"), 2: ("Hornbach Katalog", "2026-12-01"), 3: ("Jumbo Quittung", "2025-05-01")}

    def get(path, **p):
        if path != "documents":
            return {"results": []}
        if "id__in" in p:
            return {"results": [{"id": int(i), "content": "Kopf\nTOTAL CHF 59.90"} for i in p["id__in"].split(",")]}
        if "query" in p or "content__icontains" in p:
            return {"results": [{"id": 3}] if "Dispersion" in p.values() else []}
        return {"results": [{"id": i, "title": t, "created": d, "added": d, "tags": [], "correspondent": None} for i, (t, d) in raw.items()]}
    monkeypatch.setattr(contracts, "_get", get)
    ids = lambda *a, **k: [d["id"] for d in docs.find(*a, **k)[0]]
    assert ids(["hornbach"], receipt=True) == [1] and ids(["Dispersion", "Hornbach"]) == [2, 1, 3]   # Titel vor Inhalt
    assert ids(["hornbach", "Quittung"]) == [2, 1] and docs.find(["Jumbo", "Hornbach"])[2] == 1   # Füllwort zählt nicht
    assert ids(["hornbach"], first="2026-12", last="2026-12") == [2, 1]   # Datum falsch, Monat im Titel stimmt
    assert docs.find(["jumbo"], first="2026-12")[1] == ["Zeitraum"] and docs.find(["gibtsnicht"]) == ([], [], 0)

    script = [{"role": "assistant", "content": "", "tool_calls": [{"id": "x", "type": "function", "function": {"name": "dokumente_suchen", "arguments": json.dumps({"suche": "Hornbach", "nur_quittungen": True})}},
                                                                  {"id": "y", "type": "function", "function": {"name": "rueckgaengig", "arguments": "{}"}}]},
              {"role": "assistant", "content": "- Wandfarbe, 59.90 [[1]]\n- Erfunden [[99]]"}]
    seen = []
    monkeypatch.setattr(chat, "ask", lambda messages, tools: (seen.append(messages[-1]["content"]), script.pop(0))[1])
    r = json.loads(client.post("/api/chat", json={"messages": [{"role": "user", "content": "ich suche eine quittung von hornbach"}]}).text.splitlines()[-1])
    assert [d["id"] for d in r["docs"]] == [1] and "[[" not in r["text"] and r["unknown"] == [] and "Dokumentsuche" in seen[-1]

    def broken(*a, **k):
        raise tax.PaperlessError("weg")
    monkeypatch.setattr(docs, "find", broken)
    try:
        chat.t_dokumente(None, {}, "x")
        raise AssertionError
    except chat.ToolError as e:
        assert "nicht erreichbar" in str(e)
    docs._cache["data"] = None


def test_scan(client, monkeypatch, tmp_path):
    import json
    import subprocess

    import cv2
    import numpy as np
    from app import contracts, docs, scan, tax

    # Blatt schräg auf dunklem Tisch, mit Helligkeitsverlauf
    page = np.full((1400, 990, 3), 235, np.uint8)
    for y in range(150, 1250, 60):
        cv2.putText(page, "Rechnung 123.45", (90, y), 0, 1.4, (40, 40, 40), 3)
    quad = np.array([[180, 150], [1010, 210], [960, 1400], [120, 1330]], np.float32)
    m = cv2.getPerspectiveTransform(np.array([[0, 0], [990, 0], [990, 1400], [0, 1400]], np.float32), quad)
    img = np.full((1600, 1200, 3), (50, 60, 70), np.uint8)
    cv2.warpPerspective(page, m, (1200, 1600), img, borderMode=cv2.BORDER_TRANSPARENT)
    img = (img * np.linspace(1, .55, 1200)[None, :, None]).astype(np.uint8)
    photo = cv2.imencode(".jpg", img)[1].tobytes()
    r = client.post("/api/scan/detect", files={"photo": photo}).json()
    assert r["found"] and np.abs(np.array(r["corners"]) * [1200, 1600] - quad).max() < 15
    blank = cv2.imencode(".jpg", np.full((800, 600, 3), 200, np.uint8))[1].tobytes()
    assert client.post("/api/scan/detect", files={"photo": blank}).json() == {"corners": [[0, 0], [1, 0], [1, 1], [0, 1]], "found": False}
    assert client.post("/api/scan/detect", files={"photo": b"GIF89a"}).status_code == 422
    # Weisses Blatt auf hellem Tisch wird gefunden, die Tabelle auf einem angeschnittenen Blatt ist kein Blatt
    light = np.full((1600, 1200, 3), 214, np.uint8)
    cv2.warpPerspective(page, m, (1200, 1600), light, borderMode=cv2.BORDER_TRANSPARENT)
    corners, found = scan.detect(light)
    assert found and np.abs(np.array(corners) * [1200, 1600] - quad).max() < 20
    cut = np.full((1600, 1200, 3), 235, np.uint8)
    cv2.rectangle(cut, (150, 500), (1050, 900), (90, 180, 240), 6)
    cv2.rectangle(cut, (150, 500), (1050, 580), (90, 180, 240), -1)
    assert not scan.detect(cut)[1]

    send = lambda **d: client.post("/api/scan/render", files={"photo": photo}, data={"corners": json.dumps(r["corners"]), **d})
    out = cv2.imdecode(np.frombuffer(send().content, np.uint8), 1)
    assert abs(out.shape[0] / out.shape[1] - 2 ** .5) < .01 and np.percentile(out[:, -60:], 50) > 245 and out.min() < 40   # Schatten weg, Schrift dunkel
    assert cv2.imdecode(np.frombuffer(send(turns="1", mode="sw").content, np.uint8), 1).shape[:2] == out.shape[1::-1]
    assert send(corners="[[0,0],[0,0],[0,0],[0,0]]").status_code == 422 and send(corners="[[0,0]]").status_code == 422 and send(corners='x", "y').status_code == 422

    sent = []
    monkeypatch.setattr(scan, "store", lambda data, name: sent.append((data, name)) or "t")
    one, two = send().content, send(mode="grau").content
    assert client.post("/api/scan/store", files=[("files", ("1.jpg", one)), ("files", ("2.jpg", two))]).json() == {"task": "t"}
    (tmp_path / "x.pdf").write_bytes(sent[0][0])
    info = subprocess.run(["pdfinfo", str(tmp_path / "x.pdf")], capture_output=True, text=True, check=True)
    assert "Pages:           2" in info.stdout and "A4" in info.stdout and not info.stderr and sent[0][1].startswith("Scan vom ")
    client.post("/api/scan/store", files=[("files", ("../Rechnung Öl.pdf", sent[0][0]))])
    assert sent[1] == (sent[0][0], "Rechnung Öl.pdf")
    assert client.post("/api/scan/store", files=[("files", ("a.jpg", b"nix"))]).status_code == 422

    row, tags = {"status": "success", "related_document_ids": [7]}, [5]
    get = lambda path, **p: {"tasks": {"results": [row]}, "tags": {"results": [{"id": 5, "name": scan.AUTO_TAG}]}, "documents/7": {"tags": tags}}[path]
    monkeypatch.setattr(contracts, "_get", get)
    monkeypatch.setattr(docs, "overview", lambda: {"docs": [{"id": 7, "title": "Neu"}]})
    state = lambda: client.get("/api/scan/state/28594153-1baf-4a67-bfb7-0260d86f289f").json()
    assert state()["state"] == "benennt"
    tags.clear()
    assert state() == {"state": "fertig", "doc": {"id": 7, "title": "Neu"}}
    row.update(status="failure", result_data={"duplicate_of": 3})
    assert state()["text"] == "Dieses Dokument ist schon im Archiv." and client.get("/api/scan/state/..%2Fx").status_code in (404, 422)


@pytest.mark.parametrize("app,title,text,expected", [
    ("google", "Migros Luzern", "CHF 23.45 mit Visa •• 1234", ("booked", 2345, "purchase", "Migros Luzern", "1234")),
    ("google", "Google Pay", "CHF 1’250.00 bei Digitec Galaxus mit Mastercard ••9876 bezahlt", ("booked", 125000, "purchase", "Digitec Galaxus", "9876")),
    ("google", "Coop-2044", "12.50 CHF with Visa ••1234", ("booked", 1250, "purchase", "Coop-2044", "1234")),
    ("google", "Filiale 12", "Visa •• 1234 CHF 5.00", ("booked", 500, "purchase", "Filiale 12", "1234")),
    ("google", "Bäckerei Paris", "EUR 8.50 mit Visa ••1234", ("check", None, "purchase", "Bäckerei Paris", "1234")),
    ("google", "Migros", "Zahlung von CHF 5.00 abgelehnt", ("dismissed", 500, "purchase", "Migros", "")),
    ("google", "RESTAURANT MUSTER", "CHF 3.50 mit UBS Visa Gold ••1234", ("booked", 350, "purchase", "RESTAURANT MUSTER", "1234")),
    ("twint", "TWINT", "Du hast CHF 12.– bei Volg St. Gallen bezahlt.", ("booked", 1200, "purchase", "Volg St. Gallen", "")),
    ("twint", "UBS TWINT", "Max Muster hat dir CHF 20.00 gesendet", ("booked", 2000, "credit", "Max Muster; Gutschrift UBS TWINT", "")),
    ("twint", "Geld erhalten", "Du hast CHF 20.00 von Max Muster erhalten", ("booked", 2000, "credit", "Max Muster; Gutschrift UBS TWINT", "")),
    ("twint", "TWINT", "Du hast CHF 30.00 an Max Muster gesendet", ("booked", 3000, "purchase", "TWINT *Geld an Max Muster", "")),
    ("twint", "Anforderung", "Max Muster fordert CHF 30.00 von dir an", ("dismissed", 3000, "purchase", None, "")),
    ("twint", "Super Deal", "Spare jetzt CHF 10.00", ("dismissed", 1000, "purchase", None, "")),
    ("ubs", "Kartenzahlung", "CHF 84.35 bei COOP-1931 LUZERN. Karte •• 1234. Verfügbar CHF 900.00", ("booked", 8435, "purchase", "COOP-1931 LUZERN", "1234")),
    # So schreibt die UBS ihre Meldungen
    ("ubs", "Kartenbelastung 💳", 'CHF 40.00 wurden der Karte "1234" belastet. THAI MUSTER RESTAURANT LUZERN     LU CHE. Verfügbarer Betrag: CHF 1’234.50.', ("booked", 4000, "purchase", "THAI MUSTER RESTAURANT LUZERN", "1234")),
    ("ubs", "Kartenbelastung 💳", 'CHF 71.20 wurden der Karte "1234" belastet. MIGROS MM MUSTERPLATZ BEISPIELDORLU CHE. Verfügbarer Betrag: CHF 1’163.30.', ("booked", 7120, "purchase", "MIGROS MM MUSTERPLATZ BEISPIELDORLU", "1234")),
    ("ubs", "Kontobelastung", 'Ihr Konto "Lohnkonto" wurde mit CHF 66.60 belastet. Der neue Kontosaldo beträgt CHF 2’345.05.', ("check", 6660, "purchase", "", "")),
    ("ubs", "Gutschrift", "CHF 5'900.00 von BADWELT AG auf Ihr Konto", ("check", 590000, "credit", "BADWELT AG", "")),
    ("ubs", "Belastung", "CHF 950.00 an Muster Bank belastet", ("check", 95000, "purchase", "Muster Bank", "")),
    ("ubs", "UBS", "Neue Buchung CHF 10.00", ("check", 1000, "purchase", "", "")),
])
def test_notice_text(app, title, text, expected):
    from app import notices
    r = notices.read(app, title, text)
    got = tuple(r[k] for k in ("status", "amount_rp", "kind", "description", "card"))
    assert got == tuple(g if e is None and i == 3 else e for i, (e, g) in enumerate(zip(expected, got)))


def test_notices_until_import(client):
    """Meldung → vorläufige Buchung → Import ersetzt sie, ohne etwas doppelt zu zählen."""
    from datetime import datetime, timedelta
    client.put("/api/cards", json={"name": "Karte T", "limit_rp": 150000, "from_month": "2026-01"})
    client.put("/api/balances", json={"name": "Karte T", "kind": "card", "amount_rp": 10000})
    now = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    n = iter(range(1, 99))
    item = lambda app, title, text, **ago: {"key": f"{next(n):032x}", "app": app, "title": title, "text": text, "at": int((now - timedelta(**ago)).timestamp() * 1000)}
    send = lambda *items: client.post("/api/notices", json={"items": list(items)}).json()["new"]
    stand = lambda: client.get("/api/cash").json()["accounts"][0]["amount_rp"]
    txs = lambda: [t for m in {now.strftime("%Y-%m")} for t in client.get(f"/api/transactions?month={m}").json()]

    first = item("ubs", "Kartenzahlung", "CHF 23.45 bei MIGROS LUZERN. Karte •• 1234")
    assert send(first) == 1 and send(first) == 0
    assert send({**first, "key": "f" * 32}) == 0   # dieselbe Meldung, von Android neu angezeigt
    assert send(item("google", "Migros", "CHF 23.45 mit Visa ••1234", minutes=-5)) == 1   # dieselbe Zahlung, andere App
    assert send(item("google", "Migros", "CHF 23.45 mit Visa ••1234", hours=4)) == 1      # ein anderer Einkauf
    assert [t["amount_rp"] for t in txs()] == [2345, 2345] and all(t["provisional"] for t in txs())

    assert stand() == 10000   # Konto noch unbekannt
    login = client.get("/api/notices").json()["sources"][0]["login"]
    for app in ("ubs", "google"):
        assert client.put("/api/notices/account", json={"login": login, "app": app, "card": "1234", "account": "Karte T"}).status_code == 200
    assert budget.pace(next(iter([db.connect()])), now.date())["cards"][0]["spent_rp"] == 4690
    assert client.put("/api/notices/account", json={"login": login, "app": "ubs", "card": "", "account": "Gibt es nicht"}).status_code == 422
    before = stand()
    send(item("google", "Volg", "CHF 10.00 mit Visa ••1234", minutes=1))
    assert stand() == before + 1000
    volg = next(t for t in txs() if t["description"] == "Volg")
    assert volg["account"] == "Karte T"
    assert client.delete(f"/api/transactions/{volg['id']}").status_code == 200 and stand() == before

    send(item("twint", "TWINT", "Neu: CHF 7.00"))
    todo = next(i for i in client.get("/api/notices").json()["items"] if i["status"] == "check")
    body = {"amount_rp": 700, "description": "Parkplatz", "kind": "purchase"}
    assert client.post(f"/api/notices/{todo['id']}/book", json=body).status_code == 200
    assert client.post(f"/api/notices/{todo['id']}/book", json=body).status_code == 404
    assert client.post(f"/api/notices/{todo['id']}/dismiss").status_code == 200

    cat = client.get("/api/categories").json()[0]["id"]
    kept = txs()[0]["id"]
    client.patch(f"/api/transactions/{kept}", json={"category_id": cat, "learn": False})
    with db.session() as c:
        iid = c.execute("INSERT INTO imports(filename,sha256,account,source,status) VALUES ('a','a','Karte T','card','review')").lastrowid
        rows = [{"date": now.date().isoformat(), "description": "MIGROS LUZERN, Luzern CHE", "amount_rp": 2345, "kind": "purchase"}]
        main.mark_duplicates(c, rows, "card")
        assert rows[0]["duplicate"] is None
    body = [{k: rows[0][k] for k in ("date", "description", "amount_rp", "kind")}] * 2
    assert client.post(f"/api/imports/{iid}/confirm", json={"rows": body}).json() == {"count": 2, "replaced": 2}
    after = txs()
    assert len(after) == 2 and not any(t["provisional"] for t in after) and stand() == before
    assert next(t for t in after if t["id"] == kept)["category_id"] == cat
    with db.session() as c:   # im Import ohne Meldung: das Handy war offline und schickt sie erst jetzt
        c.execute("INSERT INTO transactions(import_id,date,description,merchant_key,amount_rp,kind) VALUES (?,?,'COOP','COOP',990,'purchase')", (iid, now.date().isoformat()))
    assert send(item("google", "Coop", "CHF 9.90 mit Visa ••1234", hours=5)) == 1
    assert len(txs()) == 3 and any(i["status"] == "check" and "importiert" in i["reason"] for i in client.get("/api/notices").json()["items"])
    assert client.post("/api/notices", json={"items": [{**first, "app": "whatsapp"}]}).status_code == 422


def test_notice_debits(client):
    """Die UBS nennt den Empfänger nicht: fällige Posten mit genau diesem Betrag, auch zweimal mit demselben Text."""
    from datetime import datetime
    now = datetime.now().replace(hour=4, minute=0, second=0, microsecond=0)
    month, n = now.strftime("%Y-%m"), iter(range(1, 99))
    with db.session() as c:
        for name, rp, text in (("Katze Mimi", 6660, "44431 0"), ("Katze Luna", 6660, "44431 1"), ("Vorsorge", 50000, "8080 5471")):
            c.execute("INSERT INTO recurring(kind,name,amount_rp,interval,due_month,start_month,match_text) VALUES ('expense',?,?,'yearly',?,?,?)", (name, rp, now.month, month, text))
    def debit(amount, saldo="2’345.05"):
        item = {"key": f"{next(n):032x}", "app": "ubs", "title": "Kontobelastung", "at": int(now.timestamp() * 1000),
                "text": f'Ihr Konto "Lohnkonto" wurde mit CHF {amount} belastet. Der neue Kontosaldo beträgt CHF {saldo}.'}
        return item, client.post("/api/notices", json={"items": [item]}).json()["new"]
    items = lambda: client.get("/api/notices").json()["items"]
    first, new = debit("66.60")
    assert new == 1 and debit("66.60")[1] == 1
    assert client.post("/api/notices", json={"items": [first]}).json()["new"] == 0   # nochmals geschickt
    assert sorted(i["description"] for i in items() if i["status"] == "booked") == ["Katze Luna; 44431 1", "Katze Mimi; 44431 0"]
    assert debit("66.60")[1] == 1   # kein Posten mehr offen: nachfragen statt verschlucken
    assert [i["reason"] for i in items() if i["status"] == "check"] == ["Zweimal dieselbe Meldung, vielleicht zwei Zahlungen"]
    debit("500.00")   # runder Betrag: nur ein Vorschlag
    assert (items()[0]["status"], items()[0]["description"]) == ("check", "Vorsorge; 8080 5471")
    debit("12.35")
    assert (items()[0]["status"], items()[0]["reason"]) == ("check", "Empfänger steht nicht in der Meldung")


def test_chat_explains_notice(client, monkeypatch):
    """Meldung «Was war das?» → der Chat fragt → die Antwort bucht genau diese Meldung, umkehrbar, nur die eigene."""
    import json
    from datetime import date, datetime
    from app import chat, notices
    now = datetime.now().replace(hour=4, minute=0, second=0, microsecond=0)
    client.put("/api/balances", json={"name": "Lohnkonto Alex", "kind": "bank", "amount_rp": 100000})
    with db.session() as c:
        c.execute("INSERT INTO recurring(kind,name,amount_rp,interval,due_month,start_month,match_text) VALUES ('expense','Katze Luna',9000,'yearly',?,?,'44431 1')", (now.month, now.strftime("%Y-%m")))
        for k, login in (("a", "a@x.ch"), ("b", "b@x.ch")):
            notices.receive(c, login, k * 32, "ubs", "Kontobelastung", 'Ihr Konto "Lohnkonto" wurde mit CHF 66.60 belastet.', now)
        assert "Was war diese Zahlung?" in notices.question(c, "a@x.ch")["text"] and "66.60" in notices.question(c, "a@x.ch")["text"]
        assert notices.question(c, "c@x.ch")["count"] == 0
        nid, foreign = (c.execute("SELECT id FROM notices WHERE login=?", (x,)).fetchone()["id"] for x in ("a@x.ch", "b@x.ch"))
        assert "Offene Meldungen" in chat.system(c, "Alexander", date.today(), "a@x.ch") and "Offene Meldungen" not in chat.system(c, "Alexander", date.today(), "c@x.ch")
        ctx = {"today": date.today(), "said": set(), "actions": [], "undone": [], "person": "Alexander", "text": "Luna", "login": "a@x.ch"}
        with pytest.raises(chat.ToolError):
            chat.t_zuordnen(c, ctx, foreign, "ausgabe", "x")
        with pytest.raises(chat.ToolError):
            chat.t_zuordnen(c, ctx, nid, "ausgabe")
        chat.t_zuordnen(c, ctx, nid, "ausgabe", "Versicherung Luna", fixposten="luna", konto="Lohnkonto Alex")
        tx = c.execute("SELECT t.* FROM notices n JOIN transactions t ON t.id=n.tx_id WHERE n.id=?", (nid,)).fetchone()
        stand = lambda: c.execute("SELECT amount_rp FROM balances").fetchone()[0]
        assert (tx["description"], tx["amount_rp"]) == ("Versicherung Luna; 44431 1", 6660)
        assert stand() == 100000 - 6660
        with pytest.raises(chat.ToolError):   # schon gebucht
            chat.t_zuordnen(c, ctx, nid, "ausgabe", "x")
        chat.undo(c, ctx["actions"][0]["id"])
        assert stand() == 100000 and c.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0 and notices.question(c, "a@x.ch")["count"] == 1
        chat.t_zuordnen(c, ctx, nid, "ausgabe", "Luna")   # Posten mit 90.00 passt nicht zu 66.60
        assert c.execute("SELECT description FROM transactions").fetchone()[0] == "Luna"
        chat.undo(c, ctx["actions"][1]["id"])
        c.execute("UPDATE recurring SET amount_rp=6660")
        assert chat.t_zuordnen(c, ctx, nid, "ausgabe", "Luna")["noch_offene_meldungen"] == 0   # Qwen vergisst fixposten
        assert c.execute("SELECT description FROM transactions").fetchone()[0] == "Katze Luna; 44431 1"
        chat.undo(c, ctx["actions"][2]["id"])
        chat.t_zuordnen(c, ctx, nid, "nicht_buchen")
        assert notices.question(c, "a@x.ch")["count"] == 0
        chat.undo(c, ctx["actions"][3]["id"])
        assert notices.question(c, "a@x.ch")["count"] == 1


def test_notice_again(client):
    """Google Pay meldet denselben Kauf nach 26 Minuten nochmals: fragen statt doppelt buchen."""
    from datetime import datetime, timedelta
    from app import notices, pushes
    now = datetime.now().replace(microsecond=0)
    put = lambda c, k, app, title, text, minutes: notices.receive(c, "a@x.ch", k * 32, app, title, text, now - timedelta(minutes=minutes))
    with db.session() as c:
        put(c, "a", "google", "JYSK Luzern", "CHF 55.40 mit UBS Visa Gold ••1234", 40)
        put(c, "b", "google", "JYSK Luzern", "CHF 55.40 mit UBS Visa Gold ••1234", 14)
        state = lambda: [r["status"] for r in c.execute("SELECT status FROM notices ORDER BY id")]
        assert state() == ["booked", "check"] and "wirklich zweimal" in notices.question(c, "a@x.ch")["text"]
        pushes.payment(c, "a@x.ch", "b" * 32, now)
        assert c.execute("SELECT title FROM pushes").fetchone()[0] == "Zweimal bezahlt? · CHF 55.40"
        put(c, "c", "google", "JYSK Luzern", "CHF 61.40 mit UBS Visa Gold ••1234", 10)     # anderer Betrag
        put(c, "d", "google", "Kantine", "CHF 3.50 mit UBS Visa Gold ••1234", 600)
        put(c, "e", "google", "Kantine", "CHF 3.50 mit UBS Visa Gold ••1234", 5)           # Stunden später: neuer Kauf
        assert state() == ["booked", "check", "booked", "booked", "booked"]


def test_notice_same_card(client):
    """Die UBS meldet vor Google Pay: eine Buchung, gleich auf der richtigen Karte."""
    from datetime import datetime
    client.put("/api/balances", json={"name": "Karte T", "kind": "card", "amount_rp": 0})
    at = int(datetime.now().timestamp() * 1000)
    send = lambda k, app, title, text, t: client.post("/api/notices", json={"items": [{"key": k * 32, "app": app, "title": title, "text": text, "at": t}]})
    send("a", "google", "Volg", "CHF 5.00 mit Visa ••1234", at - 7_200_000)
    login = client.get("/api/notices").json()["sources"][0]["login"]
    client.put("/api/notices/account", json={"login": login, "app": "google", "card": "1234", "account": "Karte T"})
    send("b", "ubs", "Kartenbelastung 💳", 'CHF 40.00 wurden der Karte "1234" belastet. THAI MUSTER LUZERN     LU CHE. Verfügbarer Betrag: CHF 80.46.', at - 6000)
    one = client.get("/api/notices").json()["items"][0]
    assert (one["status"], one["account"]) == ("booked", "Karte T")
    send("c", "google", "THAI MUSTER", "CHF 40.00 mit UBS Visa Gold ••1234", at)
    booked = [i for i in client.get("/api/notices").json()["items"] if i["status"] == "booked"]
    assert len(booked) == 2 and booked[0]["also"] == ["google"]


def test_pushes(client, monkeypatch):
    """Zahlung → eine Meldung mit dem Stand der Karte, nie doppelt, nie an andere, nichts Altes."""
    from datetime import datetime, timedelta
    from app import pushes
    me, other = {"tailscale-user-login": "a@x.ch"}, {"tailscale-user-login": "b@x.ch"}
    main.USERS, before = {"a@x.ch", "b@x.ch"}, main.USERS
    try:
        client.put("/api/cards", json={"name": "Karte T", "limit_rp": 150000, "from_month": "2026-01"})
        client.put("/api/balances", json={"name": "Karte T", "kind": "card", "amount_rp": 0})
        client.put("/api/notices/account", json={"login": "a@x.ch", "app": "google", "card": "1234", "account": "Karte T"})
        n = iter(range(1, 99))
        def send(app, title, text, **ago):
            at = int((datetime.now() - timedelta(**ago)).timestamp() * 1000)
            assert client.post("/api/notices", headers=me, json={"items": [{"key": f"{next(n):032x}", "app": app, "title": title, "text": text, "at": at}]}).status_code == 200
        get = lambda after, h=me: client.get(f"/api/push?after={after}", headers=h).json()
        assert get(-1) == {"last": 0, "pending": False, "items": []}
        send("google", "Migros", "CHF 1'600.00 mit Visa ••1234")
        one = get(0)
        mine = [i for i in one["items"] if i["channel"] != "woche"]
        assert [(i["title"], i["text"], i["page"]) for i in mine] == [("CHF 1'600.00 · Migros", "Karte T: Limite um CHF 100 überschritten", "karten")]
        send("ubs", "Kartenzahlung", "CHF 1'600.00 bei MIGROS. Karte •• 1234")   # dieselbe Zahlung, andere App
        send("google", "Volg", "CHF 5.00 mit Visa ••1234", hours=20)              # kam viel zu spät
        assert get(one["last"])["items"] == []
        send("twint", "TWINT", "Neu: CHF 7.00")
        assert [(i["channel"], i["title"], i["page"]) for i in get(one["last"])["items"]] == [("offen", "Was war das? · CHF 7.00", "chatfrage")]
        assert [i for i in get(0, other)["items"] if i["channel"] != "woche"] == [] and len(get(-1)["items"]) >= 2
        with db.session() as c:   # erster Kontakt: Älteres wird nicht nachgereicht
            assert pushes.fetch("a@x.ch", -1, datetime.now() + timedelta(hours=4))["items"] == []
        assert client.post("/api/push/test", headers=me).status_code == 200
        get(one["last"])
        # Der Spruch steht vor dem Stand der Karte und wird nur einmal geschrieben. Zahlen im Spruch könnten falsch sein.
        seen = []
        monkeypatch.setattr(llm, "ask_json", lambda system, facts, *a, **k: (seen.append(facts) or {"spruch": "Schon wieder im Baumarkt, du Schlingel?"}) if system == pushes.JOKE else {})
        send("google", "Hornbach", "CHF 20.00 mit Visa ••1234")
        fun = [get(one["last"])["items"][-1]["text"] for _ in range(2)]
        assert fun[0] == fun[1] == "Schon wieder im Baumarkt, du Schlingel?\nKarte T: Limite um CHF 125 überschritten"
        assert len(seen) == 1 and "Häufigkeit: zum ersten Mal" in seen[0] and "20" not in seen[0]
        send("google", "Apotheke Luzern", "CHF 8.00 mit Visa ••1234")
        assert get(one["last"])["items"][-1]["text"].startswith("Karte T") and len(seen) == 1
        for bad in ("Das dritte Mal!", "Schon 3 Käufe", "Viermal dort"):
            monkeypatch.setattr(llm, "ask_json", lambda *a, **k: {"spruch": bad})
            assert pushes.joke("x") == ""
        at = lambda *a: pushes.fetch("w@x.ch", 0, datetime(*a))["items"]
        assert at(2026, 12, 20, 17, 59) == []                       # Sonntag, noch zu früh
        assert len(at(2026, 12, 20, 18, 5)) == 1 and len(at(2026, 12, 20, 20, 0)) == 1   # einmal pro Woche
        assert pushes.fetch("spaet@x.ch", 0, datetime(2026, 12, 22, 9, 0))["items"] == []
        with db.session() as c:
            assert c.execute("SELECT COUNT(*) FROM pushes WHERE login='w@x.ch'").fetchone()[0] == 1
    finally:
        main.USERS = before


def test_chat_card_limit(client):
    """«Wie viel darf ich bis Sonntag noch ausgeben?» rechnet der Code, nicht das Modell."""
    client.put("/api/cards", json={"name": "Karte T", "limit_rp": 150000, "from_month": "2026-01"})
    with db.session() as c:
        ctx = {"today": date(2026, 12, 18)}
        now, sunday = chat.t_limite(c, ctx)["karten"][0], chat.t_limite(c, ctx, "2026-12-20")["karten"][0]
        assert now["darf_bis_datum_noch_ausgeben"] == 145.16 and sunday["darf_bis_datum_noch_ausgeben"] == 241.94
        for bad in ("2026-12-17", "2027-01-16", "Sonntag"):
            with pytest.raises(chat.ToolError):
                chat.t_limite(c, ctx, bad)


def test_push_waits_for_joke(client, monkeypatch):
    """Solange Qwen schreibt, bleibt die Meldung zurück und geht nie verloren. Zu lange: sie geht ohne Spruch raus."""
    from datetime import datetime, timedelta
    from app import pushes
    now, write = datetime.now(), pushes.write
    monkeypatch.setattr(pushes, "write", lambda pid: None)   # Qwen ist noch dran
    with db.session() as c:
        pushes.add(c, "a", "1", "offen", "Eins", "eins", "meldungen", now)
        pushes.add(c, "a", "2", "zahlung", "Zwei", "zwei", "karten", now, "Händler: Volg")
        pushes.add(c, "a", "3", "offen", "Drei", "drei", "meldungen", now)
    first = pushes.fetch("a", 0, now)
    assert [i["title"] for i in first["items"]] == ["Eins"] and first["pending"]
    again = pushes.fetch("a", first["last"], now)
    assert again["items"] == [] and again["pending"] and again["last"] == first["last"]
    monkeypatch.setattr(pushes, "joke", lambda facts: "Spruch")
    write(again["last"] + 1)
    write(again["last"] + 1)   # schon fertig, nicht nochmals davorsetzen
    done = pushes.fetch("a", first["last"], now)
    assert [(i["title"], i["text"]) for i in done["items"]] == [("Zwei", "Spruch\nzwei"), ("Drei", "drei")] and not done["pending"]
    with db.session() as c:
        pushes.add(c, "a", "4", "zahlung", "Vier", "vier", "karten", now, "Händler: Volg")
    late = pushes.fetch("a", done["last"], now + timedelta(seconds=pushes.WAIT_SECONDS + 5))
    assert [i["text"] for i in late["items"]] == ["vier"] and not late["pending"]


def test_reminders(client):
    from datetime import datetime, timedelta
    from app import pushes, reminders
    assert reminders.following(date(2026, 1, 31), "monthly", 31) == date(2026, 2, 28) and reminders.following(date(2026, 2, 28), "monthly", 31) == date(2026, 3, 31)
    assert reminders.following(date(2026, 12, 31), "yearly", 31) == date(2027, 12, 31)
    today = date.today()
    assert client.post("/api/reminders", json={"title": " ", "due": "kein Datum"}).status_code == 422
    rid = client.post("/api/reminders", json={"title": "Heizöl", "due": (today + timedelta(days=5)).isoformat(), "repeat": "monthly", "lead_days": 2}).json()["id"]
    assert not client.get("/api/reminders").json()[0]["now"]
    at = lambda days, hour=9: [i["title"] for i in pushes.fetch("e@x.ch", 0, datetime.combine(today + timedelta(days=days), datetime.min.time()).replace(hour=hour))["items"] if i["channel"] == "offen"]
    assert at(2) == [] and at(3, 7) == [] and at(3) == ["⏰ Heizöl"] and len(at(3, 11)) == 1   # Vorlauf, einmal
    def total():
        with db.session() as c:
            return c.execute("SELECT COUNT(*) FROM pushes WHERE login='e@x.ch' AND channel='offen'").fetchone()[0]
    for days, count in ((4, 1), (5, 2), (6, 2), (7, 2), (8, 3), (9, 3), (11, 4)):   # am Tag, dann alle 3 Tage
        at(days)
        assert total() == count, days
    with db.session() as c:
        ctx = {"today": today + timedelta(days=11), "actions": []}
        chat.t_erledigt(c, ctx, rid)
        assert c.execute("SELECT due FROM reminders").fetchone()[0] > ctx["today"].isoformat()
        chat.undo(c, ctx["actions"][0]["id"])
        assert c.execute("SELECT due FROM reminders").fetchone()[0] == (today + timedelta(days=5)).isoformat()
        chat.t_erinnern(c, ctx, "3a", (today + timedelta(days=20)).isoformat())
        with pytest.raises(chat.ToolError):
            chat.t_erinnern(c, ctx, "alt", today.isoformat())
    one = next(r for r in client.get("/api/reminders").json() if r["title"] == "3a")
    assert client.post(f"/api/reminders/{one['id']}/done").json() == {"next": None}
    assert client.post(f"/api/reminders/{one['id']}/done").status_code == 404 and len(client.get("/api/reminders").json()) == 1


def test_me(client, monkeypatch):
    monkeypatch.setattr(main, "USERS", {"alex@x.ch", "muster.julia@x.ch"})
    who = lambda login: client.get("/api/me", headers={"tailscale-user-login": login})
    assert who("Muster.Julia@x.ch").json()["person"] == "Julia" and who("alex@x.ch").json()["person"] == "Alexander"
    assert who("fremd@x.ch").status_code == 403


def test_emergency(client):
    start = client.get("/api/emergency").json()
    assert len(start["missing"]) == start["slots"] and not start["items"]
    b = {"section": "ort", "slot": "testament:Julia", "person": "Julia", "title": "Testament", "text": "Im Tresor – «grüne» Mappe … 🔑"}
    eid = client.post("/api/emergency", json=b).json()["id"]
    assert "testament:Julia" not in [m["slot"] for m in client.get("/api/emergency").json()["missing"]]
    for bad in ({"slot": "testament:Lena"}, {"text": " "}, {"phone": "javascript:1"}, {"section": "x"}, {"title": " "}):
        assert client.post("/api/emergency", json={**b, **bad}).status_code == 422, bad
    cats = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    for kw in ({"name": "Police A"}, {"name": "Police alt", "end_month": "2026-12"}):
        assert client.post("/api/recurring", json=item(category_id=cats["Versicherungen"], **kw)).status_code == 200
    client.post("/api/recurring", json=item(name="Hypothek", loan_rp=5000000))
    data = client.get("/api/emergency").json()
    assert [r["name"] for r in data["insurances"]] == ["Police A"] and data["loans"][0]["open_rp"] == 5000000
    client.put(f"/api/emergency/{eid}", json={**b, "text": "A" * 1500, "phone": "041 000 00 00"})   # ein Wort, breiter als die Seite
    r = client.get("/api/emergency/pdf")
    assert r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF") and len(r.content) > 2000
    assert client.delete(f"/api/emergency/{eid}").status_code == 200 and client.delete(f"/api/emergency/{eid}").status_code == 404
    assert len(client.get("/api/emergency").json()["missing"]) == start["slots"]


def test_oil(client, monkeypatch):
    from datetime import date, timedelta
    from app import forecast, oil
    today = date(2026, 12, 19)
    # Winter 4 Grad, Sommer 18 Grad: 16 oder 0 Heizgradtage
    days = {(d := date(2016, 10, 1) + timedelta(days=i)).isoformat(): 18.0 if 5 <= d.month <= 9 else 4.0 for i in range((today - date(2016, 10, 1)).days + 14)}
    with db.session() as c:
        assert oil.overview(c, today, days)["now"] is None
    for kind, on, litres in (("reading", "2026-09-15", 1050), ("reading", "2026-11-08", 800), ("reading", "2026-12-12", 500)):
        with db.session() as c:
            c.execute("INSERT INTO oil(date,kind,litres) VALUES (?,?,?)", (on, kind, litres))
    with db.session() as c:
        r = oil.overview(c, today, days)
        per_day = 300 / 34   # seit der Dämmung, gleich kalt: so geht es weiter
        assert r["measured"] and r["per_day"] == round(per_day, 1) and abs(r["now"] - (500 - 7 * per_day)) <= 1
        assert abs((date.fromisoformat(r["empty_on"]) - date(2026, 12, 12)).days - 57) <= 1
        assert date.fromisoformat(r["reserve_on"]) - date.fromisoformat(r["order_by"]) == timedelta(days=14)
        assert dict(map(tuple, r["level"]))["2026-11-08"] == 800 and r["options"][0]["cost_rp"] is None
        # Lieferung zwischen zwei Ablesungen zählt nicht als Verbrauch
        c.execute("INSERT INTO oil(date,kind,litres) VALUES ('2026-12-15','delivery',1500)")
        assert abs(oil.overview(c, today, days)["now"] - r["now"] - 1500) <= 1
        c.execute("DELETE FROM oil WHERE kind='delivery'")
    assert client.post("/api/oil/plan", json={"litres": 1000, "month": "2099-01"}).status_code == 422   # ohne Preis
    assert client.post("/api/oil/entries", json={"kind": "price", "date": "2025-01-01", "amount_rp": 12600}).status_code == 200
    assert client.post("/api/oil/entries", json={"kind": "delivery", "date": "2025-01-01"}).status_code == 422
    with db.session() as c:
        oil.plan(c, 1000, "2027-01")
        oil.plan(c, 1500, "2027-02")   # ersetzt den ersten Plan
        assert [(m["month"], s["amount_rp"]) for m in forecast.forecast(c, today)["months"] for s in m["special"]] == [("2027-02", 189000)]
    monkeypatch.setattr(oil, "_fetch", lambda t: (_ for _ in ()).throw(oil.httpx.ConnectError("weg")))
    assert client.get("/api/oil").status_code == 503


def test_household_setup(client):
    """Frische Installation: Schritt für Schritt, Umbenennen zieht nach, Steuern nur für Paare."""
    with db.session() as c:
        c.execute("DELETE FROM settings")
    me = lambda: client.get("/api/me").json()
    steps = lambda: {s["key"]: s["done"] for s in me()["setup"]["steps"]}
    put = lambda **b: client.put("/api/household", json=b).status_code
    assert not me()["named"] and me()["adults"] == ["Ich"] and not any(steps().values())
    assert put(adults=[]) == 422 and put(adults=["A", "a"]) == 422 and put(adults=["<b>"]) == 422 and put(adults=["Mia", "Tim", "Leo"]) == 422
    assert put(adults=["Mia"], children=["Zoé"]) == 200 and steps()["haushalt"]
    assert put(modules=["steuern"]) == 422 and put(modules=["quatsch"]) == 422
    client.put("/api/balances", json={"name": "Lohnkonto Mia", "kind": "bank", "amount_rp": 1})
    client.post("/api/recurring", json=item(kind="income", name="Firma", person="Mia"))
    assert client.post("/api/emergency", json={"section": "ort", "slot": "testament:Mia", "person": "Mia", "title": "Testament", "text": "x"}).status_code == 200
    assert put(adults=["Mira", "Anne-Marie"], logins={"X@x.ch": "Mira"}, modules=["steuern", "notfall"], commune_rates={"2026": "1.90"}) == 200
    assert client.get("/api/recurring").json()[0]["person"] == "Mia"   # Anzahl geändert: nicht raten, wer wer ist
    assert put(adults=["Mia", "Anne"]) == 200 and me()["logins"] == {"x@x.ch": "Mia"}
    assert client.post("/api/emergency", json={"section": "ort", "person": "Fremd", "title": "T", "text": "x"}).status_code == 422
    assert put(adults=["Mila", "Anne"]) == 200 and client.get("/api/recurring").json()[0]["person"] == "Mila"
    assert client.get("/api/emergency").json()["items"][0]["slot"] == "testament:Mila"
    assert put(adults=["Anne", "Mila"]) == 422   # vertauscht
    assert steps() == {"haushalt": True, "konten": True, "auszug": False, "fix": False, "handy": False, "extras": False}
    client.put("/api/setup", json={"step": "handy"})
    assert steps()["handy"] and client.put("/api/setup", json={"step": "x"}).status_code == 422
    client.put("/api/setup", json={"step": "handy", "done": False})
    client.put("/api/setup", json={"done": True})
    assert not steps()["handy"] and me()["setup"]["closed"]


def test_household_names(client):
    from app import chat
    assert household.of_login("muster.julia@x.ch") == "Julia" and household.of_login("sonst@x.ch") == "Alexander"
    assert chat.other_person("Konto Julia", "Alexander") == "juli" and chat.other_person("Lohnkonto Alex", "Alexander") is None
    with db.session() as c:
        household.put(c, adults=["Anna", "Annalena"])
        assert household.short("Annalena", household.adults(c)) == "annalena"
        household.put(c, adults=["Max"], children=[])
        assert "Max" in chat.system(c, "Max", date.today()) and chat.tools(c)
    assert not [m for m in client.get("/api/emergency").json()["missing"] if m["slot"].startswith("kind")]
