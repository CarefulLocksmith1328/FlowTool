# Veraltet (Legacy)

`FlowTool-Windows.zip` ist der Build **vor** der Orchestrierungs-Engine (Stand vor PR #1).

- Keine parallele Ausführung, kein Retry/Fehler-Pfade, keine Subflows, kein Cron, keine Versionierung
- Enthält **nicht** den Sicherheitsfix: GET-API-Routen waren ohne Sitzungstoken lesbar

Nicht weitergeben. Aktuellen Stand siehe [`../FlowTool-Windows-Portable.zip`](../FlowTool-Windows-Portable.zip).
Zum Neuerzeugen der exe-Variante auf Windows: `python build_windows.py` (siehe Haupt-README).
