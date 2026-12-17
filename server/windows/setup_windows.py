"""RetroHub für Windows einrichten – läuft mit Administratorrechten aus dem Installer.

  setup_windows.py --root C:\\RetroHub [--components server,player] [--share RetroHub] [--cores mesen,snes9x]
                   [--skip-downloads]
  setup_windows.py --update        RetroArch und Cores neu laden (Startmenü „RetroHub aktualisieren“)
  setup_windows.py --stop          laufendes RetroHub beenden (vor Update/Deinstallation)
  setup_windows.py --uninstall     Firewall-Regeln und Freigabe entfernen (Spiele bleiben)

Server: Ordner, ViGEmBus-Treiber (virtuelle Controller), Sunshine (Streaming), RetroArch und
Cores vom libretro-Buildbot, Fire-TV-App/ESP32-Firmware vom RetroHub-Release, ADB (Fire TV
wecken), Firewall für Web-Oberfläche und ESP32-Empfänger, auf Wunsch Netzwerkfreigabe.
Spielen (Player): Moonlight zum Streamen von einem RetroHub-Server.
Nur Standardbibliothek – läuft mit dem eingebetteten Python.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import winenv  # noqa: E402

sys.path.insert(0, str(winenv.SERVER))

from retrohub import plat  # noqa: E402

BUILDBOT = "https://buildbot.libretro.com"
RETROARCH_FALLBACK = "1.22.2"
VIGEM_URL = "https://github.com/nefarius/ViGEmBus/releases/download/v1.22.0/ViGEmBus_1.22.0_x64_x86_arm64.exe"
VIGEM_SHA256 = "89220a7865076b342892f98865f3499fb7c4cfd673159e89d352c360fd014c6a"
SUNSHINE_URL = "https://github.com/LizardByte/Sunshine/releases/latest/download/Sunshine-Windows-AMD64-installer.msi"
ADB_URL = "https://dl.google.com/android/repository/platform-tools-latest-windows.zip"
MOONLIGHT_API = "https://api.github.com/repos/moonlight-stream/moonlight-qt/releases/latest"
MOONLIGHT_FALLBACK = ("https://github.com/moonlight-stream/moonlight-qt/releases/download/v6.2.0/"
                      "MoonlightPortable-x64-6.2.0.zip")
DOWNLOADS = ("retrohub-tv.apk", "retrohub-esp32-olimex-poe.bin", "retrohub-esp32-wt32-eth01.bin",
             "retrohub-esp32-wifi.bin", "retrohub-esp32-olimex-poe-app.bin", "retrohub-esp32-wt32-eth01-app.bin",
             "retrohub-esp32-wifi-app.bin")
FIREWALL_RULES = (
    ("RetroHub Weboberfläche", "TCP", "8787,80"),
    ("RetroHub ESP32-Empfänger", "UDP", "48200"),
)
PROGRAM_RULES = (
    ("RetroHub (Python)", winenv.APP / "python" / "pythonw.exe"),
    ("RetroHub (Moonlight)", winenv.APP / "moonlight" / "Moonlight.exe"),
)
USERS_SID = "*S-1-5-32-545"  # „Benutzer“ – unabhängig von der Sprache von Windows
PROGRAM_FILES = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
SUNSHINE_EXE = PROGRAM_FILES / "Sunshine" / "sunshine.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

warnings: list[str] = []


class Tee:
    """Ausgabe zusätzlich in data\\logs\\setup.log (der Installer zeigt das Fenster nur kurz)."""

    def __init__(self, stream, path: Path):
        self.stream = stream
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = path.open("a", encoding="utf-8")
        self.file.write(f"\n----- {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(sys.argv[1:])}\n")

    def write(self, s: str) -> int:
        self.file.write(s)
        self.file.flush()
        if self.stream:
            try:
                self.stream.write(s)
            except (OSError, ValueError):
                pass
        return len(s)

    def flush(self) -> None:
        self.file.flush()
        if self.stream:
            try:
                self.stream.flush()
            except (OSError, ValueError):
                pass


# ---------------------------------------------------------------- Ausgabe
def step(msg: str) -> None:
    print(f"\n==> {msg}", flush=True)


def ok(msg: str) -> None:
    print(f"    ✓ {msg}", flush=True)


def warn(msg: str) -> None:
    warnings.append(msg)
    print(f"    ! {msg}", flush=True)


def run(args: list[str], check: bool = False, **kw) -> subprocess.CompletedProcess:
    res = subprocess.run(args, capture_output=True, text=True, errors="replace", creationflags=NO_WINDOW, **kw)
    if check and res.returncode != 0:
        raise RuntimeError(f"{args[0]} fehlgeschlagen ({res.returncode}): {(res.stdout + res.stderr).strip()[:300]}")
    return res


# ---------------------------------------------------------------- Laden
def download(url: str, dest: Path, label: str = "", sha256: str | None = None, quiet: bool = False) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "RetroHub-Setup"})
    last = -1
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r, tmp.open("wb") as fh:
                total = int(r.headers.get("Content-Length") or 0)
                done = 0
                while chunk := r.read(1 << 20):
                    fh.write(chunk)
                    done += len(chunk)
                    if total and not quiet:
                        pct = done * 100 // total
                        if pct >= last + 10:
                            last = pct
                            print(f"    {label or dest.name}: {pct} %  ({done // (1 << 20)} von {total // (1 << 20)} MB)",
                                  flush=True)
            break
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            if attempt == 2:
                tmp.unlink(missing_ok=True)
                raise RuntimeError(f"{url}: {exc}") from exc
            time.sleep(3)
    if sha256:
        h = hashlib.sha256(tmp.read_bytes()).hexdigest()
        if h.lower() != sha256.lower():
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"Prüfsumme von {dest.name} stimmt nicht")
    tmp.replace(dest)
    return dest


def fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "RetroHub-Setup"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")


# ---------------------------------------------------------------- Schritte
def reset_rights(path: Path) -> None:
    """Rechte vom übergeordneten Ordner übernehmen.

    Python legt Temp-Ordner nur für Administratoren lesbar an. Was von dort verschoben wird, behält diese
    Rechte – dann sieht der angemeldete Benutzer RetroArch/Moonlight nicht („Zugriff verweigert“).
    Repariert auch Installationen von 0.7.0."""
    try:
        if not path.exists():
            return
    except OSError:
        pass
    res = run(["icacls", str(path), "/reset", "/T", "/C", "/Q"])
    if res.returncode != 0:
        # So gesperrt, dass auch Administratoren nichts ändern dürfen: Besitz übernehmen, dann zurücksetzen.
        # /D will die Antwort in der Sprache von Windows (Y, J, O, S …)
        for yes in ("Y", "J", "O", "S"):
            if run(["takeown", "/F", str(path), "/R", "/A", "/D", yes]).returncode == 0:
                break
        res = run(["icacls", str(path), "/reset", "/T", "/C", "/Q"])
    if res.returncode == 0:
        ok(f"Zugriffsrechte für {path.name} in Ordnung")
    else:
        warn(f"Rechte für {path} nicht zurückgesetzt: {(res.stdout + res.stderr).strip()[:200]}")


def make_folders(root: Path, set_rights: bool = True) -> None:
    from retrohub.systems import SYSTEMS
    step(f"Ordner anlegen in {root}")
    for sub in ("bios", "saves", "media", "gamelists", "data", "data/logs", "data/cores", "data/download"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    for s in SYSTEMS:
        (root / "roms" / s.id).mkdir(parents=True, exist_ok=True)
    # RetroHub läuft als angemeldeter Benutzer und schreibt hier Spielstände, Cover, Einstellungen
    if not set_rights:
        ok("Ordner vorhanden")
        return
    # (OI)(CI): gilt für alles darin, auch für Dateien, die später dazukommen
    res = run(["icacls", str(root), "/grant", f"{USERS_SID}:(OI)(CI)M", "/C", "/Q"])
    if res.returncode == 0:
        ok("Ordner angelegt, Benutzer dürfen darin schreiben")
    else:
        warn(f"Rechte für {root} nicht gesetzt: {res.stderr.strip()[:200]}")


def vigem_installed() -> bool:
    return run(["sc", "query", "ViGEmBus"]).returncode == 0


def install_vigem(tmp: Path) -> None:
    step("Treiber für virtuelle Controller (ViGEmBus)")
    if vigem_installed():
        ok("schon installiert")
        return
    exe = download(VIGEM_URL, tmp / "ViGEmBus_setup.exe", "ViGEmBus", sha256=VIGEM_SHA256)
    res = run([str(exe), "/exenoui", "/qn", "/norestart"])
    if res.returncode in (0, 1641, 3010) and vigem_installed():
        ok("installiert" + (" – Neustart von Windows empfohlen" if res.returncode in (1641, 3010) else ""))
    else:
        warn(f"ViGEmBus-Installation meldet {res.returncode} – Controller über die ESP32-Empfänger gehen erst "
             "nach Installation von https://github.com/nefarius/ViGEmBus/releases")


def sunshine_service(*args: str) -> subprocess.CompletedProcess:
    return run(["sc", *args])


def stop_sunshine() -> None:
    sunshine_service("stop", "SunshineService")
    for _ in range(30):
        if "STOPPED" in sunshine_service("query", "SunshineService").stdout:
            return
        time.sleep(0.5)


def start_sunshine() -> None:
    res = sunshine_service("start", "SunshineService")
    if res.returncode not in (0, 1056):  # 1056 = läuft schon
        warn(f"Sunshine-Dienst startet nicht ({res.returncode})")


def install_sunshine(tmp: Path, env: dict[str, str]) -> None:
    step("Sunshine (Streaming zum Fire TV)")
    fresh = not SUNSHINE_EXE.is_file()
    if fresh:
        msi = download(SUNSHINE_URL, tmp / "Sunshine.msi", "Sunshine")
        log = tmp / "sunshine-install.log"
        res = run(["msiexec", "/i", str(msi), "/qn", "/norestart", "/l*v", str(log)])
        if res.returncode not in (0, 1641, 3010) or not SUNSHINE_EXE.is_file():
            warn(f"Sunshine-Installation meldet {res.returncode} – bitte selbst installieren: "
                 "https://github.com/LizardByte/Sunshine/releases")
            return
        ok("installiert")
    else:
        ok("schon installiert")
    # Dienst mit Windows starten (verzögert, damit der Desktop zuerst da ist)
    sunshine_service("config", "SunshineService", "start=", "delayed-auto")
    if env.get("SUNSHINE_PASSWORD"):
        ok("Zugangsdaten für RetroHub sind schon eingerichtet")
    elif fresh:
        pw = secrets.token_urlsafe(15)
        stop_sunshine()  # sonst überschreibt der laufende Dienst die Zugangsdaten wieder
        res = run([str(SUNSHINE_EXE), "--creds", "admin", pw], cwd=str(SUNSHINE_EXE.parent))
        if res.returncode == 0:
            env["SUNSHINE_USER"], env["SUNSHINE_PASSWORD"] = "admin", pw
            ok("Zugang für RetroHub angelegt (Benutzer admin)")
        else:
            warn("Sunshine-Zugang nicht angelegt – in RetroHub unter „Stream“ eintragen")
    else:
        # Vorhandenes Sunshine: dessen Passwort lassen wir in Ruhe
        warn("Sunshine war schon installiert: Benutzer und Passwort von Sunshine bitte in RetroHub "
             "unter „Stream“ eintragen")
    start_sunshine()


def latest_retroarch() -> str:
    try:
        versions = re.findall(r'href="/?(?:stable/)?(\d+\.\d+\.\d+)/"', fetch_text(f"{BUILDBOT}/stable/"))
        if versions:
            return max(versions, key=lambda v: tuple(int(x) for x in v.split(".")))
    except (urllib.error.URLError, OSError):
        pass
    return RETROARCH_FALLBACK


def seven_zip() -> Path | None:
    for p in (winenv.APP / "tools" / "7zr.exe", PROGRAM_FILES / "7-Zip" / "7z.exe"):
        if p.is_file():
            return p
    return None


def install_retroarch(data: Path, tmp: Path, force: bool) -> None:
    step("RetroArch (Emulator-Oberfläche)")
    target = data / "retroarch-app"
    if plat.is_file(target / "retroarch.exe") and not force:
        ok("schon vorhanden")
        return
    sz = seven_zip()
    if not sz:
        warn("7zr.exe fehlt – RetroArch nicht installiert")
        return
    version = latest_retroarch()
    archive = download(f"{BUILDBOT}/stable/{version}/windows/x86_64/RetroArch.7z", tmp / "RetroArch.7z",
                       f"RetroArch {version}")
    # Direkt neben dem Ziel entpacken (nicht im Temp-Ordner), damit die Dateien die Rechte von data erben
    out = data / "retroarch-app.neu"
    shutil.rmtree(out, ignore_errors=True)
    print("    entpacken …", flush=True)
    res = run([str(sz), "x", "-y", f"-o{out}", str(archive)])
    exe = next(out.rglob("retroarch.exe"), None)
    if res.returncode != 0 or not exe:
        shutil.rmtree(out, ignore_errors=True)
        warn(f"RetroArch ließ sich nicht entpacken ({res.returncode})")
        return
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    shutil.move(str(exe.parent), str(target))
    shutil.rmtree(out, ignore_errors=True)
    reset_rights(target)
    ok(f"RetroArch {version} in {target}")


def install_cores(data: Path, tmp: Path, cores: list[str], force: bool) -> None:
    step("Emulatoren (RetroArch-Cores)")
    dest = data / "cores"
    dest.mkdir(parents=True, exist_ok=True)
    loaded = 0
    for core in cores:
        dll = dest / f"{core}_libretro.dll"
        if dll.is_file() and not force:
            continue
        try:
            z = download(f"{BUILDBOT}/nightly/windows/x86_64/latest/{core}_libretro.dll.zip", tmp / f"{core}.zip",
                         quiet=True)
            with zipfile.ZipFile(z) as zf:
                zf.extractall(dest)
            loaded += 1
            ok(core)
        except (RuntimeError, zipfile.BadZipFile) as exc:
            warn(f"Core {core} nicht geladen: {exc}")
    have = len(list(dest.glob("*_libretro.dll")))
    ok(f"{have} Cores vorhanden ({loaded} neu geladen)")


def install_info(data: Path, tmp: Path) -> None:
    ra = data / "retroarch-app"
    if (ra / "info").is_dir() or (data / "retroarch" / "info").is_dir():
        return
    try:
        z = download(f"{BUILDBOT}/assets/frontend/info.zip", tmp / "info.zip", quiet=True)
        with zipfile.ZipFile(z) as zf:
            zf.extractall(data / "retroarch" / "info")
        ok("Core-Infos geladen")
    except (RuntimeError, zipfile.BadZipFile) as exc:
        warn(f"Core-Infos nicht geladen: {exc}")


def install_downloads(data: Path) -> None:
    step("Fire-TV-App und ESP32-Firmware (neuestes RetroHub-Release)")
    repo = os.environ.get("RETROHUB_REPO", "Acey-yo/RetroHub")
    for name in DOWNLOADS:
        try:
            download(f"https://github.com/{repo}/releases/latest/download/{name}", data / "download" / name, quiet=True)
            ok(name)
        except RuntimeError as exc:
            warn(f"{name} nicht geladen: {exc}")


def install_adb(tmp: Path) -> None:
    step("ADB (Fire TV beim Einschalten eines Controllers wecken)")
    target = winenv.APP / "platform-tools"
    if (target / "adb.exe").is_file():
        ok("schon vorhanden")
        return
    try:
        z = download(ADB_URL, tmp / "platform-tools.zip", "ADB")
        with zipfile.ZipFile(z) as zf:
            zf.extractall(winenv.APP)
        ok("installiert")
    except (RuntimeError, zipfile.BadZipFile) as exc:
        warn(f"ADB nicht geladen ({exc}) – Fire TV wecken geht dann nicht")


def install_moonlight(tmp: Path, force: bool = False) -> None:
    step("Moonlight (Spiele vom RetroHub-Server auf diesem PC streamen)")
    target = winenv.APP / "moonlight"
    if plat.is_file(target / "Moonlight.exe") and not force:
        ok("schon vorhanden")
        return
    url = MOONLIGHT_FALLBACK
    try:
        rel = json.loads(fetch_text(MOONLIGHT_API))
        url = next(a["browser_download_url"] for a in rel.get("assets", [])
                   if re.fullmatch(r"MoonlightPortable-x64-[\d.]+\.zip", a.get("name", "")))
    except (urllib.error.URLError, OSError, ValueError, StopIteration):
        pass  # GitHub-API-Limit o. Ä.: bekannte Version nehmen
    out = winenv.APP / "moonlight.neu"   # neben dem Ziel entpacken, damit die Rechte stimmen
    try:
        z = download(url, tmp / "moonlight.zip", "Moonlight")
        shutil.rmtree(out, ignore_errors=True)
        with zipfile.ZipFile(z) as zf:
            zf.extractall(out)
        exe = next(out.rglob("Moonlight.exe"))
    except (RuntimeError, zipfile.BadZipFile, StopIteration) as exc:
        shutil.rmtree(out, ignore_errors=True)
        warn(f"Moonlight nicht installiert ({exc}) – Spielen von einem anderen Server geht dann nicht")
        return
    # Ohne portable.dat speichert Moonlight Kopplung und Einstellungen je Benutzer (Programme ist schreibgeschützt)
    (exe.parent / "portable.dat").unlink(missing_ok=True)
    shutil.rmtree(target, ignore_errors=True)
    shutil.move(str(exe.parent), str(target))
    shutil.rmtree(out, ignore_errors=True)
    reset_rights(target)
    ok(f"installiert ({url.rsplit('/', 1)[-1]})")


def firewall(remove_only: bool = False, ports: bool = True) -> None:
    if not remove_only:
        step("Firewall: RetroHub im Heimnetz erlauben")
    for name, proto, port_list in FIREWALL_RULES:
        run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}"])
        if remove_only or not ports:
            continue
        res = run(["netsh", "advfirewall", "firewall", "add", "rule", f"name={name}", "dir=in", "action=allow",
                   f"protocol={proto}", f"localport={port_list}", "remoteip=localsubnet", "profile=any"])
        if res.returncode == 0:
            ok(f"{name} ({proto} {port_list})")
        else:
            warn(f"Firewall-Regel „{name}“ nicht angelegt")
    # Auch das Programm freigeben – sonst fragt Windows beim ersten Start trotzdem nach
    for name, exe in PROGRAM_RULES:
        run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}"])
        if remove_only or not exe.is_file():
            continue
        res = run(["netsh", "advfirewall", "firewall", "add", "rule", f"name={name}", "dir=in", "action=allow",
                   f"program={exe}", "remoteip=localsubnet", "profile=any"])
        if res.returncode == 0:
            ok(name)


def account_name(sid: str) -> str:
    """Kontoname zu einer SID in der Sprache von Windows („Jeder“, „Everyone“ …)."""
    import ctypes
    from ctypes import wintypes
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    psid = ctypes.c_void_p()
    if not advapi.ConvertStringSidToSidW(ctypes.c_wchar_p(sid), ctypes.byref(psid)):
        return "Everyone"
    name = ctypes.create_unicode_buffer(256)
    domain = ctypes.create_unicode_buffer(256)
    n, d, use = wintypes.DWORD(256), wintypes.DWORD(256), wintypes.DWORD()
    try:
        if advapi.LookupAccountSidW(None, psid, name, ctypes.byref(n), domain, ctypes.byref(d), ctypes.byref(use)):
            return name.value
    finally:
        ctypes.windll.kernel32.LocalFree(psid)
    return "Everyone"


def share(root: Path, name: str, remove_only: bool = False) -> None:
    if not name:
        return
    run(["net", "share", name, "/delete", "/y"])
    if remove_only:
        return
    step(f"Netzwerkfreigabe \\\\{os.environ.get('COMPUTERNAME', 'PC')}\\{name}")
    # Freigabe für „Jeder“; wer hinein darf, regeln die Ordnerrechte (Benutzerkonten dieses PCs)
    res = run(["net", "share", f"{name}={root}", f"/GRANT:{account_name('S-1-1-0')},CHANGE",
               "/REMARK:RetroHub: roms, bios, saves"])
    if res.returncode == 0:
        ok("freigegeben (Anmeldung mit einem Windows-Benutzerkonto dieses PCs)")
    else:
        warn(f"Freigabe nicht angelegt: {(res.stdout + res.stderr).strip()[:200]}")


def stop_running() -> None:
    """RetroHub, Input-Daemon, Player und Moonlight aus diesem Programmordner beenden
    (sonst bleiben Dateien beim Aktualisieren oder Deinstallieren gesperrt)."""
    pid_file = winenv.data_dir() / "run" / "launcher.pid"
    try:
        run(["taskkill", "/PID", str(int(pid_file.read_text("ascii").strip())), "/T", "/F"])
    except (OSError, ValueError):
        pass
    pid_file.unlink(missing_ok=True)
    app = str(winenv.APP).replace("'", "''")
    # nicht sich selbst und nicht den Deinstaller (unins000.exe liegt auch im Programmordner)
    script = (f"Get-CimInstance Win32_Process | Where-Object {{ $_.ExecutablePath -like '{app}\\*' "
              f"-and $_.ProcessId -ne {os.getpid()} -and $_.Name -notlike 'unins*' }} | "
              f"ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}")
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    time.sleep(1)


# ---------------------------------------------------------------- Ablauf
def main() -> int:
    ap = argparse.ArgumentParser(description="RetroHub für Windows einrichten")
    ap.add_argument("--root", help="Spieleordner (Vorgabe aus retrohub.json oder C:\\RetroHub)")
    ap.add_argument("--share", default=None, help="Name der Netzwerkfreigabe, leer = keine")
    ap.add_argument("--components", default=None, help="server,player (Vorgabe: wie bei der Installation)")
    ap.add_argument("--cores", default="", help="nur diese Cores (Komma-getrennt)")
    ap.add_argument("--skip-downloads", action="store_true", help="nichts aus dem Internet laden (Tests)")
    ap.add_argument("--skip-drivers", action="store_true", help="ViGEmBus und Sunshine auslassen (Tests)")
    ap.add_argument("--update", action="store_true", help="RetroArch und Cores neu laden")
    ap.add_argument("--stop", action="store_true", help="laufendes RetroHub beenden")
    ap.add_argument("--uninstall", action="store_true", help="Firewall und Freigabe entfernen")
    ap.add_argument("--pause", action="store_true", help="am Ende auf Enter warten")
    args = ap.parse_args()
    # Ausgabe auch umgeleitet (Installer-Log, CI) als UTF-8
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    if args.stop:
        stop_running()
        return 0

    conf = winenv.install_conf()
    if args.root:
        conf["root"] = str(Path(args.root))
    if args.share is not None:
        conf["share"] = args.share.strip()
    if args.components is not None:
        conf["components"] = [c.strip() for c in args.components.split(",") if c.strip()]
    components = conf.get("components") or ["server", "player"]
    server = "server" in components
    root = Path(conf.get("root") or winenv.DEFAULT_ROOT)

    if args.uninstall:
        stop_running()
        firewall(remove_only=True)
        share(root, conf.get("share", ""), remove_only=True)
        print("RetroHub-Einstellungen entfernt. Deine Spiele bleiben in", root)
        return 0

    if not args.update:
        try:
            winenv.CONF.write_text(json.dumps(conf, indent=1), "utf-8")
        except OSError as exc:
            warn(f"{winenv.CONF} nicht geschrieben: {exc}")
    os.environ["RETROHUB_ROOT"] = str(root)
    data = root / "data"
    env_path = data / "retrohub.env"
    log_dir = data / "logs" if server else Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "RetroHub"
    try:
        sys.stdout = Tee(sys.stdout, log_dir / "setup.log")
    except OSError:
        pass
    print(f"RetroHub für Windows einrichten ({', '.join(components)})" + (f" – Spieleordner {root}" if server else ""))

    with tempfile.TemporaryDirectory(prefix="retrohub-") as t:
        tmp = Path(t)
        if not args.update:
            # Ordner aus 0.7.0 reparieren (dort aus dem Temp-Ordner verschoben, nur für Admins lesbar) –
            # vor den Prüfungen „schon vorhanden?“, die sonst an „Zugriff verweigert“ scheitern
            step("Zugriffsrechte prüfen")
            for p in (data / "retroarch-app", winenv.APP / "moonlight"):
                reset_rights(p)
        if server:
            make_folders(root, set_rights=not args.update)
            env = winenv.read_env(env_path)
            if not args.skip_drivers and not args.update:
                install_vigem(tmp)
                install_sunshine(tmp, env)
            if not args.skip_downloads:
                from retrohub.systems import all_core_ids
                cores = [c.strip() for c in args.cores.split(",") if c.strip()] or all_core_ids()
                install_retroarch(data, tmp, force=args.update)
                install_cores(data, tmp, cores, force=args.update)
                install_info(data, tmp)
                install_downloads(data)
                if not args.update:
                    install_adb(tmp)
            if not args.update:
                share(root, conf.get("share", ""))
            env.setdefault("RETROHUB_PADS", "4")
            env.setdefault("RETROHUB_UDP_PORT", "48200")
            winenv.write_env(env_path, env)
            if not args.update:
                run(["icacls", str(env_path), "/grant", f"{USERS_SID}:M", "/Q"])
        if "player" in components and not args.skip_downloads and not args.update:
            install_moonlight(tmp)
    if not args.update:
        firewall(ports=server)

    print("\nFertig." if not warnings else f"\nFertig – mit {len(warnings)} Hinweis(en):")
    for w in warnings:
        print(f"  - {w}")
    if server:
        print(f"\nRetroHub öffnen: http://localhost:{winenv.HTTP_PORT}/admin/   "
              f"Spiele nach {root}\\roms\\<konsole> kopieren.")
    if "player" in components:
        print("Spielen: im Startmenü „RetroHub spielen“.")
    if args.pause:
        input("\nEnter drücken zum Schließen …")
    return 0


if __name__ == "__main__":
    sys.exit(main())
