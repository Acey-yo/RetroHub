"""Gemeinsame Pfade und Umgebung für RetroHub unter Windows (Starter und Einrichtung).

Aufbau nach der Installation:
  {app}\\python\\            eingebettetes Python mit allen Paketen
  {app}\\server\\, {app}\\web\\ RetroHub selbst
  {app}\\retrohub.json       vom Installer: {"root": "C:\\\\RetroHub", "share": "RetroHub"}
  <root>\\roms, bios, saves, media, gamelists   die Spiele (vom Benutzer befüllt)
  <root>\\data\\              Einstellungen, RetroArch, Cores, Logs, retrohub.env
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[2]
SERVER = APP / "server"
WEB = APP / "web"
CONF = APP / "retrohub.json"
DEFAULT_ROOT = r"C:\RetroHub"
HTTP_PORT = 8787


def install_conf() -> dict:
    try:
        return json.loads(CONF.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def root_dir() -> Path:
    return Path(os.environ.get("RETROHUB_ROOT") or install_conf().get("root") or DEFAULT_ROOT)


def data_dir() -> Path:
    return root_dir() / "data"


def env_file() -> Path:
    return data_dir() / "retrohub.env"


def read_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        for line in path.read_text("utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    except OSError:
        pass
    return out


def write_env(path: Path, values: dict[str, str]) -> None:
    """Werte setzen, vorhandene Zeilen (und Kommentare) behalten."""
    lines: list[str] = []
    seen: set[str] = set()
    try:
        old = path.read_text("utf-8").splitlines()
    except OSError:
        old = ["# RetroHub – Zugangsdaten und Einstellungen für den Start (vom Installer)"]
    for line in old:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key in values:
            lines.append(f"{key}={values[key]}")
            seen.add(key)
        else:
            lines.append(line)
    lines += [f"{k}={v}" for k, v in values.items() if k not in seen]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", "utf-8")


def apply_env() -> None:
    """Umgebung für Server und Input-Daemon setzen."""
    root = root_dir()
    data = root / "data"
    os.environ["RETROHUB_ROOT"] = str(root)
    os.environ["RETROHUB_DATA"] = str(data)
    os.environ["RETROHUB_RUN"] = str(data / "run")
    os.environ["RETROHUB_WEB"] = str(WEB)
    os.environ["RETROHUB_APP"] = str(SERVER)
    os.environ.setdefault("RETROHUB_HTTP_PORT", str(HTTP_PORT))
    os.environ.setdefault("RETROHUB_REPO", "Acey-yo/RetroHub")
    share = install_conf().get("share")
    if share:
        os.environ.setdefault("RETROHUB_SMB_SHARE", share)
    for k, v in read_env(data / "retrohub.env").items():
        os.environ[k] = v
    if str(SERVER) not in sys.path:
        sys.path.insert(0, str(SERVER))


def python_exe(gui: bool) -> str:
    exe = Path(sys.executable)
    name = "pythonw.exe" if gui else "python.exe"
    cand = exe.with_name(name)
    return str(cand if cand.is_file() else exe)
