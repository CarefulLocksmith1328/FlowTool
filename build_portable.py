"""Build the portable Windows source ZIP (works on any OS, needs Python 3.10+ on target)."""
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "downloads" / "FlowTool-Windows-Portable.zip"
FILES = ["app.py", "start-windows.bat", "README.md", "PLAN.md"]
DIRS = ["web", "tests"]


def main():
    if OUTPUT.exists():
        OUTPUT.unlink()
    with zipfile.ZipFile(OUTPUT, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in FILES:
            archive.write(ROOT / name, name)
        for folder in DIRS:
            for file in sorted((ROOT / folder).rglob("*")):
                if file.is_file() and "__pycache__" not in file.parts:
                    archive.write(file, file.relative_to(ROOT))
    marker = zipfile.ZipFile(OUTPUT).read("app.py").decode("utf-8", "replace")
    for needle in ("run_steps", "cron_next", "not self.secure()"):
        if needle not in marker:
            raise SystemExit(f"Paket enthält nicht den aktuellen Stand: {needle} fehlt")
    print(f"Fertig: {OUTPUT} ({OUTPUT.stat().st_size:,} Bytes)")


if __name__ == "__main__":
    sys.exit(main())
