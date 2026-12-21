# 🏡 Family Tool

Budget, Fixkosten, Dokumente und Papierkram für einen Schweizer Haushalt, auf dem eigenen Server. Kein Konto, keine Cloud, eine SQLite-Datei.

> Ein privates Projekt aus einem echten Haushalt. Es gibt keinen Support und keine Garantie. Steuer- und Budgetzahlen sind Schätzungen.

## Was es kann

- **Budget:** Import von Konto- und Kartenauszügen (CSV, XLSX, PDF), Löhne, Fixkosten, Abos, Kategorien, Prognose für 12 Monate
- **Zahlungen sofort:** Die Android-App liest Meldungen von Google Pay, TWINT und UBS mit und bucht sie vorläufig, bis der Import sie bestätigt. Ist etwas unklar, fragt sie nach.
- **Kartenlimite:** Wie viel liegt heute noch drin?
- **Chat** mit einem lokalen Sprachmodell: fragen, eintragen, Quittungen finden. Gerechnet wird im Code, nicht im Modell.
- **Dokumente** aus [Paperless-ngx](https://docs.paperless-ngx.com/): suchen, scannen, Steuerbelege abhaken
- **Extras:** Erinnerungen, Notfall-Mappe als PDF, Heizöl-Schätzung, Strom aus Home Assistant, Steuerrechner (nur Kanton Luzern, Ehepaare)

## Starten

Es braucht Docker mit Compose.

```
git clone https://github.com/tjsx1/family-tool.git && cd family-tool
mkdir -p data          # muss dem Benutzer mit der ID 1000 gehören
cp .env.example .env
docker compose up -d --build
```

Öffne http://localhost:8070. Beim ersten Mal führt dich die **Einrichtung** in sechs Schritten durch alles: Haushalt, Konten, Auszug, Löhne und Fixkosten, Handy, Extras. Du kannst jeden Schritt überspringen und später unter «Planung» weitermachen.

## Zugriff vom Handy

**Es gibt kein Login.** Darum lauscht das Tool nur auf `127.0.0.1`. Stell es nie offen ins Internet oder ins Heimnetz. Von aussen geht es über [Tailscale](https://tailscale.com/), das den Benutzer mitschickt:

```
tailscale serve --bg --https=8444 http://127.0.0.1:8070
```

In `.env` kommen der Name des Rechners zu `ALLOWED_HOSTS` und eure Tailscale-Konten zu `ALLOWED_USERS`. Danach `docker compose up -d`.

### Android-App

Die App baust du selber, weil die Adresse deines Servers fest drin steht:

```
android/build.sh 1 https://rechner.tail1234.ts.net:8444/
```

Danach lädst du sie auf dem Handy über die Einrichtung herunter. Der Signierschlüssel entsteht beim ersten Mal in `data/android/`. **Sichere ihn**, sonst lassen sich keine Updates installieren. Auf dem iPhone läuft das Tool im Browser, Zahlungsmeldungen mitlesen erlaubt Apple nicht.

## Freiwillig: Sprachmodell, Paperless, Home Assistant

Alles steht mit Erklärung in [`.env.example`](.env.example). Ohne Sprachmodell fehlen der Chat, automatische Kategorien und die Sprüche in den Meldungen, und PDF-Auszüge liest das Tool nur mit einfachen Regeln.

Entwickelt und getestet ist es mit llama.cpp und Qwen (rund 35B, mit Thinking). Das Modell muss JSON-Schema und Werkzeuge beherrschen.

## Was du wissen musst

- **Bank:** Getestet mit der UBS. Andere Auszüge klappen, wenn Datum, Text und Betrag in Spalten stehen.
- **Feste Annahmen im Code:** Die Kartenperiode geht vom 16. bis zum 15., die Rechnung ist am 10. fällig, der Lohn kommt am 25. (`app/budget.py`).
- **Steuern:** Tarife für den Kanton Luzern in `app/taxcalc.py`, sie müssen jeden Herbst nachgeführt werden. Andere Kantone gibt es nicht.
- **Was den Rechner verlässt:** Koordinaten auf zwei Stellen an Open-Meteo, falls Heizöl eingeschaltet ist. Sonst nur, was du in `.env` selber verbindest.

## Sicherung

Alle Daten liegen in `data/`. Von Hand: `sqlite3 data/family.db ".backup ziel.db"` plus der restliche Ordner.

`tools/backup.sh` macht eine verschlüsselte Sicherung über rclone. Es braucht ein Passwort in `~/.config/family-tool/backup.pass` und ein Ziel in `BACKUP_REMOTE`. Zurückholen:

```
mkdir family-tool && gpg -d family-tool-JJJJ-MM-TT.tar.gz.gpg | tar xz -C family-tool
cd family-tool && mv family.db data/ && docker compose up -d --build
```

## Entwicklung

```
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
(cd web && npm ci && npm run build)
.venv/bin/python -m pytest
DATA_DIR=/tmp/ft .venv/bin/uvicorn app.main:app --port 8071   # Testinstanz mit eigener Datenbank
```

Wie das Tool denkt, steht in [`CLAUDE.md`](CLAUDE.md). Lizenz: [MIT](LICENSE).
