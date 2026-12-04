# Downloads

## ✅ Weitergeben: `FlowTool-Windows-Portable.zip`

Aktueller Stand (Orchestrierungs-Engine, Sicherheitsfixes, CI grün).

- **Inhalt:** Quellcode (`app.py`, `web/`), `start-windows.bat`, Tests, Doku
- **Zielrechner:** Windows mit Python 3.10+ — ZIP entpacken, `start-windows.bat` doppelklicken, `http://127.0.0.1:8765` öffnen
- **Bauen auf jedem OS:** `python build_portable.py`
- Lokal-only (127.0.0.1), keine externen Kosten

## ⚠️ Nicht weitergeben: `legacy/FlowTool-Windows.zip`

Veralteter exe-Build ohne die neuen Funktionen und ohne den Token-Fix auf den GET-API-Routen. Details siehe [`legacy/README.md`](legacy/README.md).
