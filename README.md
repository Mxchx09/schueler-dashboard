# Schul-Dashboard

Eine Seite für WebUntis, Moodle und TSNmail: neue Mails, Entfälle, Abgaben, Tests,
eigene Termine und ToDos. Flask-Backend + eine HTML-Seite, Daten in SQLite.

```
Browser ──/api/…──▶ Flask (app.py) ──▶ WebUntis  (JSON-RPC)
                        │          ──▶ Moodle    (REST-API mit Token)
                        │          ──▶ TSNmail   (IMAP über SSL)
                        └── SQLite: eigene Termine, ToDos
```

## 1. Installieren und starten

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py                      # http://localhost:8000
```

oder dauerhaft mit Docker:

```bash
docker compose up -d --build       # http://<rechner-ip>:8000
```

Optional kannst du eine `.env` anlegen (Vorlage `.env.example`), mindestens mit `SECRET_KEY`.
Ohne festen Schlüssel musst du dich nach jedem Neustart neu anmelden. Das passiert aber
ohnehin, siehe „Sicherheit“.

## 2. Einrichten (einmalig im Browser)

Beim ersten Aufruf erscheint die Einrichtung:

| Feld | Wert für die HTL Anichstraße |
|---|---|
| WebUntis-Benutzer/-Passwort | deine Untis-Zugangsdaten (Server `htl1-innsbruck.webuntis.com`, Schule `htl1-innsbruck` sind vorausgefüllt) |
| TSN-Konto | TSN-Benutzername **ohne @tsn.at** + Passwort, gilt für Moodle und TSNmail |
| Adressen | Moodle `https://moodle2.htlinn.ac.at`, Mail `imap.tsn.at:993` (vorausgefüllt) |
| Hauptpasswort | frei wählbar, mind. 8 Zeichen. Damit meldest du dich künftig an |

Die App meldet sich sofort bei allen Diensten an und zeigt pro Dienst ✓ oder ✗.
Gespeichert wird erst, wenn alle eingetragenen Dienste geklappt haben. Einen Dienst, der
noch nicht geht, kannst du leer lassen bzw. das Häkchen entfernen und später nachholen.

Für Moodle erzeugt die App einen **Token** und speichert nur diesen, nicht dein Passwort.
WebUntis und IMAP haben keine Token. Dort muss das Passwort (verschlüsselt) gespeichert werden.

Danach: **Anmelden nur noch mit dem Hauptpasswort.**

Unter **Verbindungen** (oben rechts) kannst du Dienste neu verbinden (z. B. nach einer
Passwortänderung im TSN), trennen, das Hauptpasswort ändern oder alles neu einrichten.

### Hauptpasswort vergessen?
Lässt sich nicht wiederherstellen, das ist der Sinn der Verschlüsselung. `data/vault.json`
löschen, App neu starten, neu einrichten. Termine und ToDos bleiben erhalten.

## 3. Fehlersuche

```bash
python test_connection.py untis    # oder: moodle | mail
```

Testet einen Dienst ohne Web-App und zeigt u. a., wie viele Tests (gelbe Stunden) erkannt
wurden. Fragt fehlende Werte ab. Die Ausgabe enthält keine Passwörter und keine Mailinhalte.

## Was wie abgefragt wird

| Bereich | Quelle | Abfrage | Aktualisierung |
|---|---|---|---|
| Mails | IMAP | `SEARCH SINCE`, Header + Textanfang, `readonly` | alle `REFRESH_MINUTES` |
| Abgaben | Moodle | `core_calendar_get_action_events_by_timesort` | alle `REFRESH_MINUTES` |
| Stundenplan, Entfälle | WebUntis | `getTimetable` für den sichtbaren Monat | beim Anzeigen, 10 min Cache |
| Tests, Schularbeiten | WebUntis | gelbe Stunden: Wochen-Endpoint der Web-Oberfläche (`is.exam`), `lstype = ex`, `getExams` falls erlaubt | mit dem Stundenplan |
| Termine, ToDos | SQLite | – | sofort |

Fällt ein Dienst aus, zeigt die App beim betroffenen Bereich die Fehlermeldung und den letzten
Stand. Die anderen Bereiche laufen normal weiter.

## Bekannte Grenzen

* **WebUntis mit SSO**: Läuft der Untis-Login nur über Microsoft, scheitert die Anmeldung.
  An der HTL Anichstraße ist das nicht der Fall.
* **Tests**: Die gelben Felder liest die App aus dem Wochen-Endpoint der WebUntis-Oberfläche.
  Ändert Untis diesen Endpoint, bleiben `lstype` und Stichwörter („Schularbeit“, „Test“) als
  Rückfall. `test_connection.py untis` zeigt, welcher Weg funktioniert.
* **Lehrernamen** gibt WebUntis Schülern manchmal nicht heraus. Dann bleibt die Spalte leer.
* Ein Benutzer pro Installation.

## Sicherheit

* Zugangsdaten liegen in `data/vault.json`, verschlüsselt mit einem Schlüssel aus deinem
  Hauptpasswort (scrypt → Fernet/AES). Wer nur die Datei hat, kann nichts damit anfangen.
* Der Schlüssel existiert nur im Arbeitsspeicher. **Nach einem Neustart ist alles gesperrt,**
  bis sich jemand mit dem Hauptpasswort anmeldet. Bis dahin ruht auch die automatische
  Aktualisierung.
* Die Einrichtung ist nur möglich, solange noch kein Speicher existiert. Danach kann niemand
  im WLAN die Zugangsdaten austauschen.
* Login-Sperre nach 5 Fehlversuchen für 10 Minuten. Session-Cookie `HttpOnly` + `SameSite=Lax`.
* Nur im Heimnetz betreiben. Für Zugriff von unterwegs Tailscale oder einen Reverse Proxy mit
  HTTPS verwenden, dann `COOKIE_SECURE=1`.
* `data/` und `.env` nie in Git hochladen (stehen in `.gitignore`).
* Hattest du deine Passwörter vorher in der `.env`: nach der Einrichtung dort löschen.
# schueler-dashboard
