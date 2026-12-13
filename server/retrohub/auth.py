"""Anmeldung an der Weboberfläche mit Passwort (statt Token).

Das Passwort liegt nur als scrypt-Hash in data/auth.json, angemeldete Browser bekommen ein
zufälliges Sitzungs-Cookie (30 Tage). Vergessen? Im Container:

    retrohub-passwd            neues Passwort setzen
    retrohub-passwd --clear    Passwort löschen (danach beim nächsten Aufruf neu festlegen)
"""
from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import os
import secrets
import sys
import threading
import time
from pathlib import Path

from .config import DATA_DIR

AUTH_FILE = Path(os.environ.get("RETROHUB_AUTH", DATA_DIR / "auth.json"))
COOKIE = "retrohub_session"
SESSION_DAYS = 30
MIN_LENGTH = 6


def _hash(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


class Auth:
    def __init__(self, path: Path = AUTH_FILE):
        self.path = path
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._mtime = 0.0
        self._data = self._load()

    def _load(self) -> dict:
        try:
            self._mtime = self.path.stat().st_mtime
            d = json.loads(self.path.read_text("utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _fresh(self) -> None:
        """Neu lesen, wenn retrohub-passwd die Datei geändert hat."""
        try:
            m = self.path.stat().st_mtime
        except OSError:
            m = 0.0
        if m != self._mtime:
            with self._lock:
                self._data = self._load()
                self._mtime = m

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=1), "utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)
        self._mtime = self.path.stat().st_mtime

    # ------------------------------------------------------------ Passwort
    def has_password(self) -> bool:
        self._fresh()
        return bool(self._data.get("password"))

    def set_password(self, password: str) -> None:
        if len(password) < MIN_LENGTH:
            raise ValueError(f"Das Passwort braucht mindestens {MIN_LENGTH} Zeichen.")
        salt = secrets.token_bytes(16)
        with self._lock:
            self._data["password"] = f"scrypt${salt.hex()}${_hash(password, salt).hex()}"
            self._data["sessions"] = {}   # alle anderen Browser abmelden
            self._save()

    def clear_password(self) -> None:
        with self._lock:
            self._data = {}
            self._save()

    def verify(self, password: str) -> bool:
        stored = self._data.get("password", "")
        try:
            _, salt, digest = stored.split("$")
            return hmac.compare_digest(_hash(password, bytes.fromhex(salt)).hex(), digest)
        except (ValueError, TypeError):
            return False

    # ------------------------------------------------------------ Bremse gegen Raten
    def blocked(self, ip: str) -> bool:
        now = time.time()
        recent = [t for t in self._failures.get(ip, []) if now - t < 600]
        self._failures[ip] = recent
        return len(recent) >= 5 and now - recent[-1] < 60

    def failed(self, ip: str) -> None:
        self._failures.setdefault(ip, []).append(time.time())

    def succeeded(self, ip: str) -> None:
        self._failures.pop(ip, None)

    # ------------------------------------------------------------ Sitzungen
    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def new_session(self) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            sessions = {k: v for k, v in self._data.get("sessions", {}).items() if v > time.time()}
            sessions[self._key(token)] = time.time() + SESSION_DAYS * 86400
            self._data["sessions"] = sessions
            self._save()
        return token

    def valid(self, token: str | None) -> bool:
        if not token:
            return False
        self._fresh()
        exp = self._data.get("sessions", {}).get(self._key(token))
        return bool(exp and exp > time.time())

    def drop(self, token: str | None) -> None:
        if not token:
            return
        with self._lock:
            if self._data.get("sessions", {}).pop(self._key(token), None) is not None:
                self._save()


def main(argv: list[str]) -> int:
    """retrohub-passwd: Passwort im Container setzen oder löschen."""
    auth = Auth()
    if "--clear" in argv:
        auth.clear_password()
        print("Passwort gelöscht. Beim nächsten Aufruf der Weboberfläche ein neues festlegen.")
        return 0
    pw = getpass.getpass("Neues Passwort für die RetroHub-Weboberfläche: ")
    if pw != getpass.getpass("Nochmal: "):
        print("Die beiden Eingaben stimmen nicht überein.", file=sys.stderr)
        return 1
    try:
        auth.set_password(pw)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    print("Passwort gesetzt. Alle Browser sind abgemeldet.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
