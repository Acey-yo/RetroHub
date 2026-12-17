"""Unterschiede zwischen Linux (Proxmox-Container) und Windows (Installer) an einer Stelle.

Unter Linux bleibt alles wie bisher. Unter Windows liegt alles unter einem Ordner (RETROHUB_ROOT,
Vorgabe C:\\RetroHub): roms, bios, saves und data (Einstellungen, RetroArch, Cores, Logs).
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

WINDOWS = os.name == "nt"
CORE_EXT = ".dll" if WINDOWS else ".so"


def root_dir() -> Path:
    """Ordner mit roms, bios, saves (Linux: /srv/retrohub)."""
    if WINDOWS:
        return Path(os.environ.get("RETROHUB_ROOT") or r"C:\RetroHub")
    return Path(os.environ.get("RETROHUB_ROOT") or "/srv/retrohub")


def default_data_dir() -> Path:
    return root_dir() / "data" if WINDOWS else Path("/var/lib/retrohub")


def default_run_dir(data_dir: Path) -> Path:
    return data_dir / "run" if WINDOWS else Path("/run/retrohub")


# ---------------------------------------------------------------- Programme
def is_file(p) -> bool:
    """Wie Path.is_file(), aber ohne Ausnahme, wenn Windows den Zugriff verweigert."""
    try:
        return bool(p) and Path(p).is_file()
    except OSError:
        return False


def _first_file(candidates) -> str | None:
    for c in candidates:
        if is_file(c):
            return str(c)
    return None


def retroarch_dir(data_dir: Path) -> Path:
    """Windows: hier legt der Installer RetroArch ab (vom libretro-Buildbot)."""
    return data_dir / "retroarch-app"


def find_retroarch(data_dir: Path) -> str | None:
    env = os.environ.get("RETROHUB_RETROARCH")
    if is_file(env):
        return env
    if WINDOWS:
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        return _first_file([retroarch_dir(data_dir) / "retroarch.exe",
                            Path(pf) / "RetroArch" / "retroarch.exe", Path(r"C:\RetroArch-Win64\retroarch.exe")])
    return shutil.which("retroarch")


def find_browser() -> str | None:
    """Browser für den Launcher im Stream: Chromium (Linux) bzw. Edge/Chrome (Windows)."""
    if WINDOWS:
        dirs = [os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("LOCALAPPDATA", "")]
        names = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"]
        return _first_file([Path(d) / n for n in names for d in dirs if d])
    for name in ("chromium", "chromium-browser", "google-chrome"):
        p = shutil.which(name)
        if p:
            return p
    return None


def find_adb() -> str | None:
    if WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA", ""))
        here = Path(__file__).resolve().parents[2]  # Installationsordner (…\RetroHub)
        found = _first_file([here / "platform-tools" / "adb.exe",
                             local / "Android" / "Sdk" / "platform-tools" / "adb.exe"])
        if found:
            return found
    return shutil.which("adb")


def python_gui() -> str:
    """Python ohne Konsolenfenster (Windows: pythonw.exe) – für Befehle, die Sunshine startet."""
    exe = Path(sys.executable)
    if WINDOWS:
        w = exe.with_name("pythonw.exe")
        if w.is_file():
            return str(w)
    return str(exe)


# ---------------------------------------------------------------- Prozesse
def popen_kwargs() -> dict:
    """Eigene Prozessgruppe, damit sich ein Programm samt Kindern beenden lässt."""
    if WINDOWS:
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(pid: int, force: bool = False) -> None:
    if WINDOWS:
        args = ["taskkill", "/PID", str(pid), "/T"] + (["/F"] if force else [])
        subprocess.run(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=subprocess.CREATE_NO_WINDOW)
        return
    try:
        os.killpg(pid, signal.SIGKILL if force else signal.SIGTERM)
    except ProcessLookupError:
        pass


def no_window() -> dict:
    """Für Hilfsprogramme (Konsole) unter Windows kein Fenster aufblitzen lassen."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}


# ---------------------------------------------------------------- Schrift für Kachelbilder
FONTS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "segoeuib.ttf"),
    os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "arialbd.ttf"),
)


# Hinweis in Fehlermeldungen, wie man Fehlendes nachlädt
UPDATE_HINT = ("im Startmenü „RetroHub aktualisieren“ ausführen" if WINDOWS
               else "im Container retrohub-update ausführen")


# ---------------------------------------------------------------- Fenster nach vorn (Windows)
def bring_to_front(pid: int, timeout: float = 20.0) -> bool:
    """Das Fenster eines gerade gestarteten Programms (RetroArch, Launcher) in den Vordergrund holen.

    RetroHub startet Programme aus dem Hintergrund. Windows lässt solche Fenster nicht nach vorn
    („Fokusdiebstahl-Schutz“) – das Spiel läge sonst hinter dem Player bzw. dem Launcher im Stream.
    Wartet, bis das Fenster da ist, und hält es kurz vorn (RetroArch baut es beim Start ggf. neu auf).
    Blockiert: in einem Thread aufrufen."""
    if not WINDOWS:
        return False
    import ctypes
    import time
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32")
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
    for name in ("IsWindowVisible", "IsIconic", "BringWindowToTop", "SetForegroundWindow"):
        getattr(user32, name).argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def owner(hwnd) -> int:
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        return p.value

    def window_of(target: int):
        found = []

        def cb(hwnd, _lparam):
            # sichtbares Hauptfenster (kein Unterfenster) des Prozesses
            if owner(hwnd) == target and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):
                found.append(hwnd)
                return False
            return True

        user32.EnumWindows(enum_proc(cb), 0)
        return found[0] if found else None

    class _Mouse(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _Input(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("mi", _Mouse)]  # 40 Bytes wie INPUT unter 64 Bit

    def force(hwnd) -> None:
        msg = wintypes.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)  # Nachrichtenschlange für diesen Thread
        fg = user32.GetForegroundWindow()
        me = kernel32.GetCurrentThreadId()
        fg_thread = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        attached = bool(fg_thread and fg_thread != me and user32.AttachThreadInput(me, fg_thread, True))
        try:
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(me, fg_thread, False)
        if user32.GetForegroundWindow() == hwnd:
            return
        # Eigene (leere) Eingabe hebt die Sperre auf: erst eine Mausbewegung um 0 Pixel, dann Alt
        inp = _Input(type=0, mi=_Mouse(0, 0, 0, 0x0001, 0, 0))  # INPUT_MOUSE, MOUSEEVENTF_MOVE
        user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(inp))
        if user32.SetForegroundWindow(hwnd) and user32.GetForegroundWindow() == hwnd:
            return
        user32.keybd_event(0x12, 0, 0, 0)        # Alt drücken …
        user32.keybd_event(0x12, 0, 0x0002, 0)   # … und loslassen
        user32.SetForegroundWindow(hwnd)

    deadline = time.monotonic() + timeout
    stable = 0
    while time.monotonic() < deadline:
        hwnd = window_of(pid)
        if hwnd:
            fg = user32.GetForegroundWindow()
            if fg and owner(fg) == pid:
                stable += 1
                if stable >= 4:  # gut eine Sekunde lang vorn
                    return True
            else:
                stable = 0
                try:
                    force(hwnd)
                except OSError:
                    pass
        time.sleep(0.3)
    return False
