"""SQLite-Zugriff. Beträge sind überall ganze Rappen, Monate 'YYYY-MM'."""
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

DATA = Path(os.environ.get("DATA_DIR", Path(__file__).parent.parent / "data"))

DEFAULT_CATEGORIES = [
    "Lebensmittel", "Restaurant & Take-away", "Wohnen & Haus", "Energie & Heizung",
    "Versicherungen", "Gesundheit", "Mobilität", "Kinder", "Abos & Medien",
    "Telefon & Internet", "Kleider", "Elektronik & Haushalt", "Garten & Heimwerken",
    "Freizeit & Ferien", "Steuern", "Kreditkarte ohne Details", "Sparen & Vorsorge", "Gebühren", "Sonstiges",
]

# Jede Migration läuft genau einmal; PRAGMA user_version merkt sich den Stand.
MIGRATIONS = [
    """
    CREATE TABLE categories (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
        budget_rp INTEGER CHECK (budget_rp IS NULL OR budget_rp >= 0)
    );
    CREATE TABLE recurring (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('income','expense')),
        name TEXT NOT NULL, person TEXT NOT NULL DEFAULT '',
        amount_rp INTEGER NOT NULL CHECK (amount_rp > 0),
        interval TEXT NOT NULL CHECK (interval IN ('monthly','quarterly','semiannual','yearly','once')),
        due_month INTEGER NOT NULL CHECK (due_month BETWEEN 1 AND 12),
        start_month TEXT NOT NULL, end_month TEXT,
        category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
        match_text TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE imports (
        id INTEGER PRIMARY KEY, filename TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE,
        account TEXT NOT NULL DEFAULT '', status TEXT NOT NULL, error TEXT,
        progress TEXT NOT NULL DEFAULT '', draft TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now'))
    );
    CREATE TABLE transactions (
        id INTEGER PRIMARY KEY,
        import_id INTEGER REFERENCES imports(id) ON DELETE CASCADE,
        date TEXT NOT NULL, description TEXT NOT NULL, merchant_key TEXT NOT NULL,
        amount_rp INTEGER NOT NULL, -- positiv = Ausgabe, negativ = Gutschrift
        kind TEXT NOT NULL CHECK (kind IN ('purchase','credit','fee','payment')),
        category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
        category_locked INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX tx_date ON transactions(date);
    CREATE INDEX tx_key ON transactions(merchant_key);
    CREATE TABLE merchant_rules (
        merchant_key TEXT PRIMARY KEY,
        category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE
    );
    """,
    """
    CREATE TABLE subscriptions (
        merchant_key TEXT PRIMARY KEY, name TEXT NOT NULL,
        interval TEXT NOT NULL CHECK (interval IN ('monthly','quarterly','semiannual','yearly')),
        status TEXT NOT NULL CHECK (status IN ('active','cancelled','ignored')),
        ends_on TEXT, -- erster Tag, an dem das Abo nicht mehr läuft
        person TEXT NOT NULL DEFAULT '',
        CHECK ((status = 'cancelled') = (ends_on IS NOT NULL))
    );
    """,
    # Bankkonto: Herkunft pro Import, neue Arten 'income' und 'transfer' (CHECK lässt sich nur per Neuaufbau ändern).
    """
    ALTER TABLE imports ADD COLUMN source TEXT NOT NULL DEFAULT 'card' CHECK (source IN ('card','bank'));
    CREATE TABLE transactions_new (
        id INTEGER PRIMARY KEY,
        import_id INTEGER REFERENCES imports(id) ON DELETE CASCADE,
        date TEXT NOT NULL, description TEXT NOT NULL, merchant_key TEXT NOT NULL,
        amount_rp INTEGER NOT NULL, -- positiv = Ausgabe, negativ = Geldeingang
        kind TEXT NOT NULL CHECK (kind IN ('purchase','credit','fee','payment','income','transfer')),
        category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
        category_locked INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO transactions_new SELECT id, import_id, date, description, merchant_key, amount_rp, kind,
        category_id, category_locked FROM transactions;
    DROP TABLE transactions;
    ALTER TABLE transactions_new RENAME TO transactions;
    CREATE INDEX tx_date ON transactions(date);
    CREATE INDEX tx_key ON transactions(merchant_key);
    """,
    """
    CREATE TABLE dismissed (kind TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY (kind, name));
    """,
    # Gelernte Art pro Gegenpartei und Richtung: Gutschrift der Krankenkasse ist Rückerstattung, ihre Rechnung Ausgabe.
    """
    CREATE TABLE kind_rules (
        merchant_key TEXT NOT NULL, inflow INTEGER NOT NULL CHECK (inflow IN (0,1)),
        kind TEXT NOT NULL CHECK (kind IN ('purchase','credit','income','transfer')),
        category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
        PRIMARY KEY (merchant_key, inflow)
    );
    """,
    """
    ALTER TABLE recurring ADD COLUMN is_sub INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE subscriptions ADD COLUMN is_sub INTEGER NOT NULL DEFAULT 1;
    """,
    "INSERT OR IGNORE INTO categories(name) VALUES ('Kreditkarte ohne Details');",
    """
    ALTER TABLE recurring ADD COLUMN doc_id INTEGER; -- Vertrag in Paperless
    ALTER TABLE recurring ADD COLUMN match_amount INTEGER NOT NULL DEFAULT 0; -- nur Buchungen mit etwa diesem Betrag
    """,
    """
    ALTER TABLE recurring ADD COLUMN pensum INTEGER;                          -- Prozent, nur Lohn
    ALTER TABLE recurring ADD COLUMN allowance_rp INTEGER NOT NULL DEFAULT 0; -- im Betrag enthalten, unabhängig vom Pensum
    ALTER TABLE recurring ADD COLUMN extra_rp INTEGER NOT NULL DEFAULT 0;     -- 13. Monatslohn, zusätzlich zum Monatslohn
    ALTER TABLE recurring ADD COLUMN extra_month INTEGER NOT NULL DEFAULT 12;
    """,
    "ALTER TABLE recurring ADD COLUMN car TEXT NOT NULL DEFAULT '';", # zu welchem Auto der Posten gehört
    """
    ALTER TABLE recurring ADD COLUMN loan_rp INTEGER NOT NULL DEFAULT 0;         -- Schuld zu Beginn
    ALTER TABLE recurring ADD COLUMN loan_interest INTEGER NOT NULL DEFAULT 0;   -- 1: Zahlung ist nur Zins, Schuld bleibt
    """,
    # Neuer Rhythmus «alle 4 Monate» (Strom). SQLite kann einen CHECK nur über eine neue Tabelle ändern.
    """
    CREATE TABLE recurring_new (
        id INTEGER PRIMARY KEY,
        kind TEXT NOT NULL CHECK (kind IN ('income','expense')),
        name TEXT NOT NULL, person TEXT NOT NULL DEFAULT '',
        amount_rp INTEGER NOT NULL CHECK (amount_rp > 0),
        interval TEXT NOT NULL CHECK (interval IN ('monthly','quarterly','fourmonthly','semiannual','yearly','once')),
        due_month INTEGER NOT NULL CHECK (due_month BETWEEN 1 AND 12),
        start_month TEXT NOT NULL, end_month TEXT,
        category_id INTEGER REFERENCES categories(id) ON DELETE SET NULL,
        match_text TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
        is_sub INTEGER NOT NULL DEFAULT 0, doc_id INTEGER, match_amount INTEGER NOT NULL DEFAULT 0, pensum INTEGER,
        allowance_rp INTEGER NOT NULL DEFAULT 0, extra_rp INTEGER NOT NULL DEFAULT 0, extra_month INTEGER NOT NULL DEFAULT 12,
        car TEXT NOT NULL DEFAULT '', loan_rp INTEGER NOT NULL DEFAULT 0, loan_interest INTEGER NOT NULL DEFAULT 0
    );
    INSERT INTO recurring_new (id, kind, name, person, amount_rp, interval, due_month, start_month, end_month, category_id, match_text, note, is_sub, doc_id, match_amount, pensum, allowance_rp, extra_rp, extra_month, car, loan_rp, loan_interest)
        SELECT id, kind, name, person, amount_rp, interval, due_month, start_month, end_month, category_id, match_text, note, is_sub, doc_id, match_amount, pensum, allowance_rp, extra_rp, extra_month, car, loan_rp, loan_interest FROM recurring;
    DROP TABLE recurring;
    ALTER TABLE recurring_new RENAME TO recurring;
    """,
    """
    CREATE TABLE cards (                      -- Monatslimite pro Kreditkarte, name = Bezeichnung beim Import
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        limit_rp INTEGER NOT NULL CHECK (limit_rp >= 0), from_month TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE balances (                   -- von Hand erfasste Stände; Karte = offener Betrag, positiv
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        kind TEXT NOT NULL CHECK (kind IN ('bank','card')), amount_rp INTEGER NOT NULL, as_of TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE pensum_steps (               -- neues Pensum ab Monat; der Lohn selbst bleibt unverändert, darum umkehrbar
        recurring_id INTEGER NOT NULL REFERENCES recurring(id) ON DELETE CASCADE,
        from_month TEXT NOT NULL, pensum INTEGER NOT NULL CHECK (pensum BETWEEN 0 AND 100),
        PRIMARY KEY (recurring_id, from_month)
    );
    """,
    """
    CREATE TABLE chat_actions (               -- was der Chat eingetragen hat, undo = JSON zum Zurücknehmen
        id INTEGER PRIMARY KEY, at TEXT NOT NULL DEFAULT (datetime('now')), text TEXT NOT NULL,
        undo TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0
    );
    """,
    """
    CREATE TABLE tax_inputs (                 -- persönliche Angaben für den Steuerrechner, JSON siehe taxcalc.INPUTS
        year INTEGER PRIMARY KEY, data TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE upkeep (                     -- zählt diese Buchung als Hausunterhalt in der Steuererklärung? Ohne Eintrag: offen
        tx_id INTEGER PRIMARY KEY REFERENCES transactions(id) ON DELETE CASCADE, counts INTEGER NOT NULL CHECK (counts IN (0,1))
    );
    CREATE TABLE tax_done (                   -- abgehakte Schritte der Ausfüllhilfe
        year INTEGER NOT NULL, key TEXT NOT NULL, PRIMARY KEY (year, key)
    );
    """,
    """
    ALTER TABLE upkeep ADD COLUMN deduct_rp INTEGER;   -- abziehbarer Teil der Buchung, leer = ganzer Betrag
    CREATE TABLE receipts (                   -- Hausbelege aus Paperless, nach Katalog eingeordnet (receipts.py)
        doc_id INTEGER PRIMARY KEY, year INTEGER NOT NULL, date TEXT NOT NULL, title TEXT NOT NULL, total_rp INTEGER,
        amounts TEXT NOT NULL, items TEXT NOT NULL, issue TEXT NOT NULL DEFAULT ''
    );
    """,
    """
    CREATE TABLE notices (                    -- Push-Meldungen vom Handy (notices.py); tx_id = vorläufige, später importierte Buchung
        id INTEGER PRIMARY KEY, login TEXT NOT NULL, key TEXT NOT NULL, app TEXT NOT NULL CHECK (app IN ('google','twint','ubs')),
        title TEXT NOT NULL, text TEXT NOT NULL, at TEXT NOT NULL, card TEXT NOT NULL DEFAULT '', account TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL CHECK (status IN ('check','booked','merged','dismissed','done')), reason TEXT NOT NULL DEFAULT '',
        amount_rp INTEGER, description TEXT NOT NULL DEFAULT '', kind TEXT NOT NULL, inflow INTEGER NOT NULL DEFAULT 0,
        tx_id INTEGER REFERENCES transactions(id) ON DELETE SET NULL, merged_into INTEGER REFERENCES notices(id) ON DELETE SET NULL,
        balance_id INTEGER REFERENCES balances(id) ON DELETE SET NULL, delta_rp INTEGER NOT NULL DEFAULT 0,
        UNIQUE (login, key)
    );
    CREATE INDEX notices_tx ON notices(tx_id);
    CREATE TABLE notice_accounts (            -- von welchem Konto zahlt diese App oder Karte?
        login TEXT NOT NULL, app TEXT NOT NULL, card TEXT NOT NULL, account TEXT NOT NULL, PRIMARY KEY (login, app, card)
    );
    """,
    """
    CREATE TABLE pushes (                     -- Meldungen an die Android-App (pushes.py); Nummern nie wiederverwenden, das Handy merkt sich die letzte
        id INTEGER PRIMARY KEY AUTOINCREMENT, login TEXT NOT NULL, key TEXT NOT NULL, channel TEXT NOT NULL CHECK (channel IN ('zahlung','offen','woche')),
        title TEXT NOT NULL, text TEXT NOT NULL, page TEXT NOT NULL, at TEXT NOT NULL,
        facts TEXT NOT NULL DEFAULT '',       -- nicht leer: beim Abholen schreibt Qwen noch einen Spruch dazu
        UNIQUE (login, key)
    );
    """,
    """
    CREATE TABLE reminders (                  -- Erinnerungen (reminders.py); due = nächster Termin, day = ursprünglicher Tag im Monat
        id INTEGER PRIMARY KEY, title TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', due TEXT NOT NULL, day INTEGER NOT NULL,
        repeat TEXT NOT NULL CHECK (repeat IN ('once','weekly','monthly','quarterly','semiannual','yearly')),
        lead_days INTEGER NOT NULL DEFAULT 0 CHECK (lead_days BETWEEN 0 AND 60), last_done TEXT, done_at TEXT
    );
    """,
    """
    CREATE TABLE emergency (                  -- Notfall-Mappe (emergency.py); slot = füllt eine der erwarteten Lücken, z. B. «testament:Vorname»
        id INTEGER PRIMARY KEY, section TEXT NOT NULL CHECK (section IN ('kontakt','gesundheit','leistung','ort','wunsch')),
        slot TEXT NOT NULL DEFAULT '', person TEXT NOT NULL DEFAULT '', title TEXT NOT NULL, text TEXT NOT NULL DEFAULT '',
        phone TEXT NOT NULL DEFAULT '', doc_id INTEGER
    );
    """,
    """
    CREATE TABLE oil (                        -- Heizöl (oil.py): Tank abgelesen, geliefert (amount_rp = Total) oder Preis (amount_rp pro 100 Liter)
        id INTEGER PRIMARY KEY, date TEXT NOT NULL, kind TEXT NOT NULL CHECK (kind IN ('reading','delivery','price')),
        litres INTEGER NOT NULL DEFAULT 0 CHECK (litres BETWEEN 0 AND 7000), amount_rp INTEGER NOT NULL DEFAULT 0 CHECK (amount_rp >= 0),
        doc_id INTEGER, note TEXT NOT NULL DEFAULT ''
    );
    """,
    """
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);   -- JSON; «household» = Personen und Einstellungen (household.py)
    """,
]


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DATA / "family.db", timeout=15, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


@contextmanager
def session():
    con = connect()
    try:
        with con:
            yield con
    finally:
        con.close()


def init() -> None:
    con = connect()
    try:
        con.execute("PRAGMA journal_mode = WAL")
        version = con.execute("PRAGMA user_version").fetchone()[0]
        for i, sql in enumerate(MIGRATIONS[version:], version + 1):
            con.executescript(f"BEGIN; {sql} PRAGMA user_version = {i}; COMMIT;")
        if version == 0:
            con.executemany("INSERT OR IGNORE INTO categories(name) VALUES (?)", [(c,) for c in DEFAULT_CATEGORIES])
        # Ein Neustart bricht laufende Analysen ab; ohne das hingen sie ewig auf 'processing'.
        con.execute("UPDATE imports SET status='error', error='Analyse wurde durch einen Neustart "
                    "unterbrochen. Bitte löschen und neu hochladen.' WHERE status='processing'")
        con.commit()
    finally:
        con.close()
