# FlowTool · Local Flow Studio

Ein lokal laufender visueller Flow-Editor für Automationen, ChatGPT, Claude, GitHub, Docker und Skripte. Flows können manuell oder mit dem KI-Assistenten als Entwurf angelegt werden.

## Herunterladen und installieren

Fertige Pakete werden bei jedem Push von GitHub Actions aus dem aktuellen Stand gebaut (Workflow **Build & Release**). Veröffentlichte Versionen liegen unter **[Releases](https://github.com/CarefulLocksmith1328/FlowTool/releases)**:

| Paket | Für | Voraussetzung |
| --- | --- | --- |
| `FlowTool-vX.Y.Z-Windows.zip` | Windows, installierbare App | keine (Python ist eingebaut) |
| `FlowTool-vX.Y.Z-Portable.zip` | Windows, macOS, Linux | Python 3.10+ |

**Windows-App (exe):** ZIP vollständig entpacken, `Install-FlowTool.cmd` doppelklicken. Installiert ohne Administratorrechte unter `%LOCALAPPDATA%\Programs\FlowTool` mit Verknüpfungen; **FlowTool beenden** in der Seitenleiste schließt den Server. Eigene Flows liegen dauerhaft unter `%LOCALAPPDATA%\FlowTool\flows.db`. Python-Skript-Knoten benötigen ein separat installiertes Python; Git, Docker und JavaScript ihre jeweiligen Programme.

**Portables Paket:** ZIP entpacken, unter Windows `start-windows.bat`, unter macOS/Linux `./start-mac-linux.sh` starten, dann `http://127.0.0.1:8765` öffnen. Daten liegen im Ordner `data/` neben der App. Eine Kopie des aktuellen portablen Pakets liegt auch im Repository unter [`downloads/FlowTool-Windows-Portable.zip`](downloads/FlowTool-Windows-Portable.zip).

Zwischenstände ohne Release: im Actions-Tab den letzten Lauf von **Build & Release** öffnen und die Artefakte `FlowTool-Windows` bzw. `FlowTool-Portable` herunterladen.

**Aus dem Quellcode starten:** Python 3.10+ installieren, `python app.py` (Windows) bzw. `python3 app.py` (macOS/Linux) ausführen und `http://127.0.0.1:8765` öffnen. `python3 app.py --version` zeigt die Version.

**Neue Version veröffentlichen:** `__version__` in `app.py` anheben, auf `main` mergen und einen Tag `vX.Y.Z` pushen. Der Workflow prüft, dass Tag und Version übereinstimmen, baut beide Pakete und legt das Release an.

## Flow mit ChatGPT oder Claude entwerfen

1. Unter **Verbindungen** einen `OPENAI_API_KEY` für ChatGPT über die OpenAI API oder `ANTHROPIC_API_KEY` für Claude setzen. Ein ChatGPT-Abonnement allein ist kein API-Schlüssel. Für API-Aufrufe können Kosten entstehen.
2. **KI-Assistent** öffnen, Anbieter wählen und den gewünschten Ablauf in Alltagssprache beschreiben.
3. Den Entwurf prüfen und **Im Editor bearbeiten** wählen. Er ist zunächst deaktiviert und wird weder gespeichert noch gestartet.
4. Knoten und Einstellungen bei Bedarf anpassen, dann **Speichern** und **Flow starten** wählen.

Die Beschreibung wird an den gewählten API-Anbieter übertragen. API-Schlüssel bleiben nur für die laufende FlowTool-Sitzung im Prozessspeicher.

## Orchestrierung

- **Parallele Ausführung:** Unabhängige Zweige eines Flows laufen gleichzeitig (bis zu 8 Knoten parallel, bis zu 4 Läufe gleichzeitig in der Warteschlange).
- **Retry und Fehlerbehandlung:** Jeder Aktionsknoten kann Wiederholungen mit exponentiellem Backoff (`retry`, `retry_delay`) konfigurieren. Bei Fehler lässt sich das Verhalten wählen: `Abbrechen` oder `Weiter mit Fehler-Ausgabe` (`on_error`). Über den **Fehler-Ausgang** eines Knotens (rote Kante) läuft ein eigener Fehler-Pfad weiter.
- **Subflows:** Der Knoten „Subflow“ führt einen anderen gespeicherten Flow synchron aus und gibt dessen Ergebnis zurück (Verschachtelung max. 5 Ebenen).
- **Cron-Zeitpläne:** Startknoten „Zeitplan“ mit Modus `cron` (5-Felder-Cron, z. B. `0 9 * * 1-5`) oder klassischem Intervall.
- **Läufe verwalten:** Laufende oder wartende Läufe lassen sich in der Ansicht „Läufe“ abbrechen (Status `Abgebrochen`). Jeder Lauf speichert sein Endergebnis.
- **Knoten testen:** Im Inspektor kann ein einzelner Knoten mit Test-Eingabe ausgeführt werden, ohne den Flow zu starten oder zu speichern.
- **Versionen:** Jeder Speichervorgang legt eine Version an (max. 50 pro Flow). Über **Verlauf** im Editor lassen sich ältere Stände ansehen und wiederherstellen.
- **Webhook-Antwort:** Webhook-Startknoten können mit `result` den Lauf abwarten und das Endergebnis als JSON-Antwort zurückgeben (statt sofort `202`).

## Export und Import

- **Einzelner Flow:** Im Editor **Export** lädt den geöffneten Flow als JSON. **Import** öffnet eine solche Datei im Editor (deaktiviert, noch nicht gespeichert).
- **Alle Flows (Paket):** In der Seitenleiste neben „Deine Flows“ **⇩** lädt alle gespeicherten Flows als ein Paket `flowtool-export-DATUM.json` (Format `flowtool-export`, Version 1). Webhook-Token werden dabei **entfernt**, damit das Paket weitergegeben werden kann.
- **Paket importieren:** **Import** im Editor erkennt ein Paket automatisch. Alle Flows werden mit neuen IDs **deaktiviert** angelegt, Webhook-Knoten bekommen neue Token, Subflow-Verweise innerhalb des Pakets werden auf die neuen IDs umgeschrieben. Ist ein Flow ungültig, wird nichts übernommen.
- **Kommandozeile (Backup, Umzug, Automatisierung):**
  - `python3 app.py --export flows.json` exportiert alle Flows (`-` schreibt nach stdout); `--with-tokens` schreibt Webhook-Token mit (dann vertraulich behandeln).
  - `python3 app.py --import flows.json` importiert ein Paket oder einen einzelnen Flow.
- **API:** `GET /api/export` (optional `?ids=a,b` und `?tokens=1`), `POST /api/import` mit dem Paket als JSON; beide brauchen den Sitzungsschlüssel `X-Flow-Token`.

Pakete enthalten keine API-Schlüssel (die liegen nie in der Datenbank), wohl aber Prompts, URLs und Skripte der Flows.

## Flow manuell erstellen

1. „Neuer Flow“ wählen oder die Vorlage „KI-Recherche“ laden.
2. Knoten im Canvas hinzufügen und per Klick auf den Ausgang und dann auf den Eingang verbinden. Bei Bedingungen den Ausgang „Ja“ oder „Nein“ wählen.
3. Knoten anklicken und rechts konfigurieren. Felder verstehen `{{trigger.name}}`, `{{input.text}}`, `{{nodes.KNOTEN_ID.text}}` und `{{env.FLOW_MEIN_WERT}}`. Ein Feld, das nur einen Ausdruck enthält, übernimmt auch Zahlen und Objekte.
4. „Speichern“ und „Flow starten“ wählen. Im Tab „Läufe“ erscheinen Ergebnisse und Fehler pro Knoten.

## Verbindungen

**Umgebungsvariablen in Flows:** `{{env.NAME}}` sieht nur Variablen mit dem Präfix `FLOW_` (z. B. `FLOW_API_URL`) und Schlüssel, die in dieser Sitzung unter „Verbindungen“ gesetzt wurden. Andere Variablen des Betriebssystems sind für Flows unsichtbar. Wer bisher eine OS-Variable wie `MY_API_KEY` genutzt hat, benennt sie in `FLOW_MY_API_KEY` um oder setzt sie unter „Verbindungen“. Das gilt auch für das Feld `key_env` im LLM-Knoten.


- **LLM:** Im LLM-Knoten den Anbieter auswählen. **OpenAI / kompatibel** verwendet `OPENAI_API_KEY` oder einen lokalen Endpoint wie Ollama (`http://127.0.0.1:11434/v1`, ohne Schlüssel). **Claude** verwendet `ANTHROPIC_API_KEY`, die Anthropic Messages API und eine konfigurierbare Grenze für Ausgabetoken. **Mistral AI** verwendet `MISTRAL_API_KEY` und die Chat Completions API. Schlüssel unter „Verbindungen“ für diese Sitzung eingeben; die Modell-ID und Basis-URL lassen sich im Knoten ändern. Bestehende Flows ohne Anbieterfeld bleiben OpenAI-kompatibel.
- **GitHub:** Unter „Verbindungen“ `GITHUB_TOKEN` mit einem Token für diese Sitzung verbinden. Der Tab prüft den Zugriff und klont ein Repository in den lokalen Ordner `data/repos/`. Git muss installiert sein. Ein Git-Knoten arbeitet auf einem dieser Klone; `commit_push` schreibt und pusht ausdrücklich.
- **Docker:** Docker Desktop/Engine installieren und starten. Der Tab „Verbindungen“ zeigt laufende Container. Ein Docker-Knoten führt `docker exec` in einem bestehenden Container aus. Er kann auf dessen Daten zugreifen.
- **Skripte:** Im Quellcode-Start ist Python verfügbar. In der installierten Windows-App muss Python für Python-Skript-Knoten separat installiert sein. JavaScript benötigt Node.js. `input` enthält die Ausgabe des Vorgängers. Ergebnis in `output` setzen, etwa `output = {"text": input["text"].upper()}`. Skripte laufen lokal mit den Rechten des angemeldeten Benutzers.
- **Webhook:** Im Flow einen Webhook-Startknoten anlegen. Der Editor zeigt die URL. `POST` mit JSON-Body und dem im Flow hinterlegten Token startet den Flow; Beispiel: `curl -X POST -H "Content-Type: application/json" -d '{"name":"Felix"}' 'http://127.0.0.1:8765/api/webhook/FLOW_ID/TOKEN'`.
- **Intervall:** Startknoten „Zeitplan“ mit Intervall in Sekunden oder Cron-Ausdruck (siehe Orchestrierung). Der Server muss laufen; Jobs werden beim Start neu registriert.

## Sicherheit und Grenzen

Die App bindet nur an `127.0.0.1` und lehnt Anfragen mit fremdem `Host`-Header ab (Schutz gegen DNS-Rebinding); alle API-Aufrufe außer Webhooks benötigen einen kurzlebigen Sitzungsschlüssel und prüfen bei vorhandenem `Origin`-Header den Ursprung. Webhooks verwenden eigene Token. Setze keine fremden Flows unbesehen in Gang: Skript-, Git- und Docker-Knoten können Dateien verändern. Schlüssel aus „Verbindungen“ bleiben bis zum Server-Neustart im Prozessspeicher; sie werden nicht in die Datenbank geschrieben. Verwende für HTTP-Zugangsdaten `{{env.FLOW_NAME}}` oder einen unter „Verbindungen“ gesetzten Schlüssel, statt sie direkt in Felder zu schreiben. Der Einzel-Export aus dem Editor enthält Webhook-Token; das Paket-Export (⇩) entfernt sie. Exporte trotzdem nicht ungeprüft öffentlich teilen.

Dies ist ein funktionsfähiger lokaler Stand mit Orchestrierungskern (Parallelität, Retry, Fehler-Pfade, Subflows, Cron, Versionierung), **keine vollständige n8n-Nachbildung**. Es fehlen unter anderem der große Connector-Katalog, OAuth, Secret-Vault, kollaborative Rollen, Distributed Worker und eine produktionsreife externe Queue. Für eine öffentliche Bereitstellung ist die App nicht ausgelegt. KI-Entwürfe können Fehler enthalten und sollten vor der Ausführung geprüft werden.

## Tests

`python3 -m unittest discover -s tests -v`

## Windows-Paket selbst bauen

Normalerweise übernimmt das GitHub Actions (siehe oben). Lokal: portables ZIP auf jedem OS (Ergebnis `downloads/FlowTool-Windows-Portable.zip`): `python build_portable.py`.

Exe-Variante: Auf einem Windows-Rechner mit Python 3.10+ `python -m pip install -r requirements-build.txt` und danach `python build_windows.py` ausführen. Das Ergebnis liegt unter `downloads/FlowTool-Windows.zip`. PyInstaller bündelt Python, den lokalen Server und die Weboberfläche.

## Struktur

`app.py` – Server, Datenhaltung, Export/Import, KI-Entwurf und Ausführung; `desktop.py` – Windows-Starter; `web/` – Frontend; `installer/` – Installation; `tests/` – Kern- und API-Tests; `.github/workflows/` – Tests, Paket-Build und Release; `PLAN.md` – Rollen und Ausbauplan.
