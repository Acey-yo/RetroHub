"""Startmenü „RetroHub aktualisieren“: neueste Version von GitHub holen.

Ist ein neueres Release da, wird dessen Installer geladen und gestartet (Windows fragt nach
Administratorrechten). Sonst werden RetroArch und die Cores neu geladen.
"""
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import winenv  # noqa: E402

winenv.apply_env()
import os  # noqa: E402

REPO = os.environ.get("RETROHUB_REPO", "Acey-yo/RetroHub")


def version_tuple(v: str) -> tuple:
    try:
        return tuple(int(x) for x in v.lstrip("v").split(".")[:3])
    except ValueError:
        return (0,)


def latest_tag() -> str:
    # Die Weiterleitung von /releases/latest verrät die neueste Version (ohne API-Limit)
    req = urllib.request.Request(f"https://github.com/{REPO}/releases/latest", method="HEAD",
                                 headers={"User-Agent": "RetroHub-Update"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.geturl().rstrip("/").rsplit("/", 1)[-1]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    installed = (winenv.APP / "VERSION").read_text("utf-8").strip() if (winenv.APP / "VERSION").is_file() else "0"
    print(f"Installiert: RetroHub {installed}")
    try:
        tag = latest_tag()
    except OSError as exc:
        print(f"GitHub nicht erreichbar: {exc}")
        input("\nEnter drücken zum Schließen …")
        return 1
    print(f"Neueste Version: {tag}")
    if version_tuple(tag) > version_tuple(installed):
        url = f"https://github.com/{REPO}/releases/download/{tag}/RetroHub-Setup.exe"
        dest = Path(tempfile.gettempdir()) / "RetroHub-Setup.exe"
        print("Lade den Installer …")
        req = urllib.request.Request(url, headers={"User-Agent": "RetroHub-Update"})
        with urllib.request.urlopen(req, timeout=120) as r:
            dest.write_bytes(r.read())
        print("Starte den Installer – deine Spiele und Einstellungen bleiben erhalten.")
        os.startfile(str(dest))  # noqa: S606 – fragt per UAC nach Adminrechten
        return 0
    print("\nRetroHub ist aktuell. Lade RetroArch und die Cores neu …")
    rc = subprocess.call([winenv.python_exe(gui=False), str(Path(__file__).with_name("setup_windows.py")), "--update"])
    input("\nEnter drücken zum Schließen …")
    return rc


if __name__ == "__main__":
    sys.exit(main())
