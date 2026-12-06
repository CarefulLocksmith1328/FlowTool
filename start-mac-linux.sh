#!/usr/bin/env sh
# FlowTool starten (macOS/Linux). Danach http://127.0.0.1:8765 im Browser öffnen.
cd "$(dirname "$0")" || exit 1
if command -v python3 >/dev/null 2>&1; then
  exec python3 app.py "$@"
elif command -v python >/dev/null 2>&1; then
  exec python app.py "$@"
fi
echo "Python 3.10 oder neuer wurde nicht gefunden. Bitte installieren und erneut starten."
exit 1
