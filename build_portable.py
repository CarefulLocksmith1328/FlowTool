"""Build the portable FlowTool ZIP (builds on any OS; target needs Python 3.10+, Windows/macOS/Linux)."""
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "downloads" / "FlowTool-Windows-Portable.zip"
FILES = ["app.py", "start-windows.bat", "start-mac-linux.sh", "README.md", "PLAN.md"]
DIRS = ["web", "tests"]


def main():
    if OUTPUT.exists():
        OUTPUT.unlink()
    with zipfile.ZipFile(OUTPUT, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in FILES:
            info = zipfile.ZipInfo.from_file(ROOT / name, name)
            if name.endswith(".sh"):
                info.external_attr = 0o755 << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, (ROOT / name).read_bytes())
        for folder in DIRS:
            for file in sorted((ROOT / folder).rglob("*")):
                if file.is_file() and "__pycache__" not in file.parts:
                    archive.write(file, file.relative_to(ROOT))
    marker = zipfile.ZipFile(OUTPUT).read("app.py").decode("utf-8", "replace")
    for needle in ("run_steps", "cron_next", "not self.secure()", "def host_ok", "def export_flows", "def import_flows"):
        if needle not in marker:
            raise SystemExit(f"Paket enthält nicht den aktuellen Stand: {needle} fehlt")
    print(f"Fertig: {OUTPUT} ({OUTPUT.stat().st_size:,} Bytes)")


if __name__ == "__main__":
    sys.exit(main())
