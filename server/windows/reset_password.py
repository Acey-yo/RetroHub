"""Startmenü „RetroHub-Passwort zurücksetzen“: Passwort der Weboberfläche löschen oder neu setzen."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import winenv  # noqa: E402

winenv.apply_env()
from retrohub.auth import main  # noqa: E402

print("RetroHub-Passwort für die Einstellungen (http://localhost:8787/admin/)\n")
choice = input("[1] Passwort löschen (beim nächsten Öffnen neu festlegen)\n[2] Neues Passwort setzen\nAuswahl: ").strip()
rc = main(["--clear"] if choice != "2" else [])
if rc == 0:
    print("\nDamit es sofort gilt: RetroHub im Infobereich beenden und über das Startmenü wieder starten.")
input("\nEnter drücken zum Schließen …")
sys.exit(rc)
