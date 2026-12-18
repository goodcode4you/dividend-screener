# Dividenden-Screener (Filter v4)

Screent jeden Morgen die Watchlist nach den Regeln „DIVIDEND GROWTH SCREENING FILTERS v4“ und veröffentlicht
das Ergebnis als Webseite (GitHub Pages). Die Watchlist ist ein Google Sheet, das jeder mit dem Link bearbeiten kann.

## Einrichten (einmalig)
1. **Google Sheet** anlegen: in Spalte A ein Ticker pro Zeile (Yahoo-Schreibweise, z.B. `KO`, `NESN.SW`, `ULVR.L`).
   „Teilen“ → Allgemeiner Zugriff: „Jeder mit dem Link“ → Rolle „Bearbeiter“. Link kopieren.
2. Den Link des Sheets in die Datei `watchlist_url.txt` schreiben (oder als Variable `WATCHLIST_EDIT_URL` unter
   Settings → Secrets and variables → Actions → Variables setzen).
   - optional als Variable `SEC_USER_AGENT` = z.B. `Vorname Nachname email@domain.ch` (die SEC bittet um einen Kontakt; ohne gilt ein neutraler Standard)
3. **Settings → Pages → Build and deployment → Source: „GitHub Actions“.**
   GitHub Pages braucht bei Gratis-Konten ein öffentliches Repo (Settings → General → Danger Zone → Change visibility)
   oder GitHub Pro.
4. **Actions → „Daily dividend screen“ → Run workflow** für den ersten Lauf. Danach läuft es täglich um 06:47 (Winterzeit).

Die Adresse der Seite steht danach unter Settings → Pages (meist `https://<konto>.github.io/dividend-screener/`).

## Sofort neu rechnen
Actions → „Daily dividend screen“ → „Run workflow“ (geht auch in der GitHub-App).

## Dateien
- `div_screener.py` – Screener (EDGAR für US-Titel und Auslandsfirmen mit US-Listing, Yahoo für den Rest = UNVERIFIED)
- `official_data.json` – von Hand erfasste Zahlen aus offiziellen Geschäftsberichten (Nestlé, Roche) und Sonderdividenden.
  Nach jedem neuen Jahres-/Halbjahresbericht nachführen.
- `get_watchlist.py` – liest das Google Sheet (Fallback: `watchlist.txt`)
- `web/` – Vorlage der Webseite
- `.github/workflows/screen.yml` – täglicher Lauf und Veröffentlichung

Lokal: `pip install -r requirements.txt` und `python div_screener.py KO PEP NESN.SW`.

Keine Anlageberatung.
