# FlowTool · Local Flow Studio

Ein lokal laufender visueller Flow-Editor für Automationen, ChatGPT, Claude, GitHub, Docker und Skripte. Flows können manuell oder mit dem KI-Assistenten als Entwurf angelegt werden.

## Windows installieren

**Variante A – portables Paket (aktuell, mit Python 3.10+ auf dem Zielrechner):**
1. [`FlowTool-Windows-Portable.zip`](downloads/FlowTool-Windows-Portable.zip) herunterladen und vollständig entpacken.
2. `start-windows.bat` doppelklicken (nutzt `py -3` oder `python`). Danach `http://127.0.0.1:8765` im Browser öffnen.
3. Daten liegen im lokalen Ordner `data/` neben der App.

**Variante B – installierbare App ohne Python (exe):** Die alte exe-ZIP liegt als veralteter Stand unter [`downloads/legacy/FlowTool-Windows.zip`](downloads/legacy/FlowTool-Windows.zip) — nicht weitergeben. Welche Datei weitergeben: siehe [`downloads/README.md`](downloads/README.md). Für einen aktuellen exe-Stand auf einem Windows-Rechner Für einen aktuellen Stand auf einem Windows-Rechner `python -m pip install -r requirements-build.txt` und danach `python build_windows.py` ausführen (erzeugt eine neue `downloads/FlowTool-Windows.zip`). Danach wie bisher: ZIP entpacken, `Install-FlowTool.cmd` doppelklicken — installiert ohne Administratorrechte unter `%LOCALAPPDATA%\Programs\FlowTool` mit Verknüpfungen, FlowTool starten, **FlowTool beenden** in der Seitenleiste schließt den Server. Eigene Flows liegen dauerhaft unter `%LOCALAPPDATA%\FlowTool\flows.db`. Python-Skript-Knoten benötigen ein separat installiertes Python; Git, Docker und JavaScript benötigen ihre jeweiligen Programme.

Das portable Paket (Variante A) kann auf jedem OS gebaut werden: `python build_portable.py`.

**Aus dem Quellcode starten:** Python 3.10+ installieren, unter Windows `start-windows.bat` öffnen oder `python app.py` ausführen. Unter macOS/Linux `python3 app.py`. Danach `http://127.0.0.1:8765` öffnen. Dabei liegen die Daten im lokalen Ordner `data/`.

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

## Flow manuell erstellen

1. „Neuer Flow“ wählen oder die Vorlage „KI-Recherche“ laden.
2. Knoten im Canvas hinzufügen und per Klick auf den Ausgang und dann auf den Eingang verbinden. Bei Bedingungen den Ausgang „Ja“ oder „Nein“ wählen.
3. Knoten anklicken und rechts konfigurieren. Felder verstehen `{{trigger.name}}`, `{{input.text}}`, `{{nodes.KNOTEN_ID.text}}` und `{{env.MEIN_SCHLUESSEL}}`. Ein Feld, das nur einen Ausdruck enthält, übernimmt auch Zahlen und Objekte.
4. „Speichern“ und „Flow starten“ wählen. Im Tab „Läufe“ erscheinen Ergebnisse und Fehler pro Knoten.

## Verbindungen

- **LLM:** Im LLM-Knoten den Anbieter auswählen. **OpenAI / kompatibel** verwendet `OPENAI_API_KEY` oder einen lokalen Endpoint wie Ollama (`http://127.0.0.1:11434/v1`, ohne Schlüssel). **Claude** verwendet `ANTHROPIC_API_KEY`, die Anthropic Messages API und eine konfigurierbare Grenze für Ausgabetoken. **Mistral AI** verwendet `MISTRAL_API_KEY` und die Chat Completions API. Schlüssel unter „Verbindungen“ für diese Sitzung eingeben; die Modell-ID und Basis-URL lassen sich im Knoten ändern. Bestehende Flows ohne Anbieterfeld bleiben OpenAI-kompatibel.
- **GitHub:** Unter „Verbindungen“ `GITHUB_TOKEN` mit einem Token für diese Sitzung verbinden. Der Tab prüft den Zugriff und klont ein Repository in den lokalen Ordner `data/repos/`. Git muss installiert sein. Ein Git-Knoten arbeitet auf einem dieser Klone; `commit_push` schreibt und pusht ausdrücklich.
- **Docker:** Docker Desktop/Engine installieren und starten. Der Tab „Verbindungen“ zeigt laufende Container. Ein Docker-Knoten führt `docker exec` in einem bestehenden Container aus. Er kann auf dessen Daten zugreifen.
- **Skripte:** Im Quellcode-Start ist Python verfügbar. In der installierten Windows-App muss Python für Python-Skript-Knoten separat installiert sein. JavaScript benötigt Node.js. `input` enthält die Ausgabe des Vorgängers. Ergebnis in `output` setzen, etwa `output = {"text": input["text"].upper()}`. Skripte laufen lokal mit den Rechten des angemeldeten Benutzers.
- **Webhook:** Im Flow einen Webhook-Startknoten anlegen. Der Editor zeigt die URL. `POST` mit JSON-Body und dem im Flow hinterlegten Token startet den Flow; Beispiel: `curl -X POST -H "Content-Type: application/json" -d '{"name":"Felix"}' 'http://127.0.0.1:8765/api/webhook/FLOW_ID/TOKEN'`.
- **Intervall:** Startknoten „Zeitplan“ mit Intervall in Sekunden oder Cron-Ausdruck (siehe Orchestrierung). Der Server muss laufen; Jobs werden beim Start neu registriert.

## Sicherheit und Grenzen

Die App bindet nur an `127.0.0.1`; alle API-Aufrufe außer Webhooks benötigen einen kurzlebigen Sitzungsschlüssel und prüfen bei vorhandenem `Origin`-Header den Ursprung. Webhooks verwenden eigene Token. Setze keine fremden Flows unbesehen in Gang: Skript-, Git- und Docker-Knoten können Dateien verändern. Schlüssel aus „Verbindungen“ bleiben bis zum Server-Neustart im Prozessspeicher; sie werden nicht in die Datenbank geschrieben. Verwende für HTTP-Zugangsdaten `{{env.NAME}}`, statt sie direkt in Felder zu schreiben. Exportierte Flows enthalten Konfiguration und Webhook-Token, daher Exporte vertraulich behandeln.

Dies ist ein funktionsfähiger lokaler Stand mit Orchestrierungskern (Parallelität, Retry, Fehler-Pfade, Subflows, Cron, Versionierung), **keine vollständige n8n-Nachbildung**. Es fehlen unter anderem der große Connector-Katalog, OAuth, Secret-Vault, kollaborative Rollen, Distributed Worker und eine produktionsreife externe Queue. Für eine öffentliche Bereitstellung ist die App nicht ausgelegt. KI-Entwürfe können Fehler enthalten und sollten vor der Ausführung geprüft werden.

## Tests

`python3 -m unittest discover -s tests -v`

## Windows-Paket selbst bauen

Portable ZIP auf jedem OS (Ergebnis `downloads/FlowTool-Windows-Portable.zip`): `python build_portable.py`.

Exe-Variante: Auf einem Windows-Rechner mit Python 3.10+ `python -m pip install -r requirements-build.txt` und danach `python build_windows.py` ausführen. Das Ergebnis liegt unter `downloads/FlowTool-Windows.zip`. PyInstaller bündelt Python, den lokalen Server und die Weboberfläche.

## Struktur

`app.py` – Server, Datenhaltung, KI-Entwurf und Ausführung; `desktop.py` – Windows-Starter; `web/` – Frontend; `installer/` – Installation; `tests/` – Kern- und API-Tests; `PLAN.md` – Rollen und Ausbauplan.
