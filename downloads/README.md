# Downloads

## Empfohlen: GitHub Releases

Die aktuellen Pakete (Windows-App **und** portables Paket) baut GitHub Actions aus dem neuesten Stand und hängt sie an das jeweilige [Release](https://github.com/CarefulLocksmith1328/FlowTool/releases). Zwischenstände: Actions-Tab → **Build & Release** → Artefakte.

## ✅ Im Repository: `FlowTool-Windows-Portable.zip`

Aktueller Stand v1.2.0 (Orchestrierungs-Engine, Host-Check, Env-Allowlist, Export/Import von Flow-Paketen).

- **Inhalt:** Quellcode (`app.py`, `web/`), `start-windows.bat`, `start-mac-linux.sh`, Tests, Doku
- **Zielrechner:** Windows, macOS oder Linux mit Python 3.10+ — ZIP entpacken, Startskript ausführen, `http://127.0.0.1:8765` öffnen
- **Bauen auf jedem OS:** `python build_portable.py`
- Lokal-only (127.0.0.1), keine externen Kosten

## ⚠️ Nicht weitergeben: `legacy/FlowTool-Windows.zip`

Veralteter exe-Build ohne die neuen Funktionen und ohne den Token-Fix auf den GET-API-Routen. Eine aktuelle exe gibt es über die Releases bzw. das Actions-Artefakt `FlowTool-Windows`. Details siehe [`legacy/README.md`](legacy/README.md).
