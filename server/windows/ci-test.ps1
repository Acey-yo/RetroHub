# Installer auf dem Windows-Runner testen: still installieren, RetroHub starten, API, Controller
# (simulierter ESP32), Sunshine-Apps und einen Spielstart prüfen, wieder deinstallieren.
#   pwsh server/windows/ci-test.ps1 [-Setup dist\RetroHub-Setup.exe]
param([string]$Setup = "dist\RetroHub-Setup.exe")
$ErrorActionPreference = "Stop"
$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$root = "C:\RHTest"
$app = Join-Path $env:ProgramFiles "RetroHub"
$api = "http://127.0.0.1:8787"
$script:failed = @()
$script:soft = @()

function Check([string]$name, [bool]$ok, [string]$detail = "", [switch]$Soft) {
    if ($ok) { Write-Host "  OK    $name $detail" -ForegroundColor Green; return }
    if ($Soft) { Write-Host "  WARN  $name $detail" -ForegroundColor Yellow; $script:soft += $name; return }
    Write-Host "  FAIL  $name $detail" -ForegroundColor Red
    $script:failed += $name
}
function Section([string]$t) { Write-Host "`n=== $t" -ForegroundColor Cyan }
function Tail([string]$path, [int]$n = 40) {
    if (Test-Path $path) { Write-Host "--- $path"; Get-Content $path -Tail $n } else { Write-Host "--- $path fehlt" }
}
# Der Test läuft als Administrator – RetroHub später als normaler Benutzer. Also prüfen, dass
# "Benutzer" die Programme lesen dürfen (0.7.0: aus dem Temp-Ordner verschoben, nur für Admins lesbar).
function UsersCanRead([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return $false }
    foreach ($r in (Get-Acl -LiteralPath $path).Access) {
        try { $sid = $r.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value } catch { continue }
        if ($sid -in @("S-1-5-32-545", "S-1-5-11", "S-1-1-0") -and $r.AccessControlType -eq "Allow" -and
            ($r.FileSystemRights -band [Security.AccessControl.FileSystemRights]::ReadData)) { return $true }
    }
    return $false
}

function Wait-Api([int]$seconds = 90) {
    for ($i = 0; $i -lt $seconds; $i++) {
        try { return Invoke-RestMethod "$api/api/info" -TimeoutSec 3 } catch { Start-Sleep 1 }
    }
    return $null
}

# ------------------------------------------------------------------ Installieren
Section "Installieren (still)"
$log = Join-Path $env:RUNNER_TEMP "retrohub-setup.log"
$p = Start-Process $Setup -Wait -PassThru -ArgumentList @(
    "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/ROOT=$root", "/CORES=mesen,snes9x", "/TASKS=share", "/LOG=$log")
Tail "$root\data\logs\setup.log" 200
Check "Installer beendet" ($p.ExitCode -eq 0) "(Exit $($p.ExitCode))"
if ($p.ExitCode -ne 0) { Tail $log 80; exit 1 }

Section "Dateien"
Check "Python" (Test-Path "$app\python\pythonw.exe")
Check "RetroHub-Server" (Test-Path "$app\server\retrohub\api.py")
Check "Weboberfläche" (Test-Path "$app\web\admin\index.html")
Check "retrohub.json" ((Get-Content "$app\retrohub.json" -Raw) -match [regex]::Escape("RHTest"))
Check "ROM-Ordner je Konsole" (Test-Path "$root\roms\snes")
Check "RetroArch" (Test-Path "$root\data\retroarch-app\retroarch.exe")
Check "Cores" ((Test-Path "$root\data\cores\mesen_libretro.dll") -and (Test-Path "$root\data\cores\snes9x_libretro.dll"))
Check "Fire-TV-App geladen" (Test-Path "$root\data\download\retrohub-tv.apk") -Soft
Check "ADB" (Test-Path "$app\platform-tools\adb.exe") -Soft
Check "Autostart-Eintrag" (Test-Path "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\StartUp\RetroHub.lnk")
$fw = netsh advfirewall firewall show rule name="RetroHub ESP32-Empfänger"
Check "Firewall-Regel ESP32" ($LASTEXITCODE -eq 0)
$share = net share RetroHub 2>&1
Check "Netzwerkfreigabe" ($LASTEXITCODE -eq 0) -Soft
Check "ViGEmBus-Treiber" ((sc.exe query ViGEmBus | Out-String) -match "STATE") -Soft
Check "Sunshine" (Test-Path "$env:ProgramFiles\Sunshine\sunshine.exe") -Soft
Check "Moonlight (für 'RetroHub spielen')" (Test-Path "$app\moonlight\Moonlight.exe")
Check "Kein portable.dat (Einstellungen je Benutzer)" (-not (Test-Path "$app\moonlight\portable.dat"))
Check "Benutzer dürfen RetroArch lesen" (UsersCanRead "$root\data\retroarch-app\retroarch.exe")
Check "Benutzer dürfen Moonlight lesen" (UsersCanRead "$app\moonlight\Moonlight.exe")
Check "Benutzer dürfen Cores lesen" (UsersCanRead "$root\data\cores\mesen_libretro.dll")
Check "Startmenü 'RetroHub spielen'" (Test-Path "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\RetroHub\RetroHub spielen.lnk")

# ------------------------------------------------------------------ Testspiel (selbst gebaut, frei)
Section "Testspiel anlegen"
& "$app\python\python.exe" -c @"
import struct
# iNES: 16 KB Programm (Endlosschleife), 8 KB Grafik – ein gültiges, leeres NES-Spiel
prg = bytearray(16384); prg[0:3] = bytes([0x4C, 0x00, 0xC0])          # JMP `$C000
prg[0x3FFA:0x4000] = struct.pack('<HHH', 0xC000, 0xC000, 0xC000)       # NMI, RESET, IRQ
open(r'$root\roms\nes\RetroHub Test (World).nes', 'wb').write(b'NES\x1a\x01\x01' + bytes(10) + prg + bytes(8192))
"@
Check "Testspiel" (Test-Path "$root\roms\nes\RetroHub Test (World).nes")

# ------------------------------------------------------------------ Starten
Section "RetroHub starten"
$launcher = Start-Process "$app\python\pythonw.exe" -WorkingDirectory "$app\server" -PassThru `
    -ArgumentList "`"$app\server\windows\retrohub_launcher.py`""
$info = Wait-Api
Check "Server antwortet" ($null -ne $info)
if (-not $info) { Tail "$root\data\logs\retrohub.log" 80; exit 1 }
Check "Plattform" ($info.platform -eq "windows") $info.platform
Check "Version" ($info.version -eq (Get-Content "$repo\VERSION").Trim()) $info.version

$scan = Invoke-RestMethod "$api/api/library/scan" -Method Post
Check "Bibliothek" ($scan.total -ge 1) "($($scan.total) Spiele)"
$games = Invoke-RestMethod "$api/api/games?system=nes"
$game = $games | Where-Object { $_.title -like "RetroHub Test*" } | Select-Object -First 1
Check "Testspiel in der Bibliothek" ($null -ne $game)

Start-Sleep 3
Section "Diagnose"
$diag = Invoke-RestMethod "$api/api/diagnostics"
$diag | ForEach-Object { Write-Host ("  {0,-5} {1,-34} {2}" -f ($(if ($_.ok) { "ok" } else { "--" })), $_.name, $_.detail) }
foreach ($n in "RetroArch", "Cores installiert", "ROM-Ordner", "Input-Daemon") {
    Check "Diagnose: $n" ([bool]($diag | Where-Object { $_.name -eq $n -and $_.ok }))
}
$vigem = [bool]($diag | Where-Object { $_.name -like "ViGEmBus*" -and $_.ok })
Check "Diagnose: ViGEmBus" $vigem -Soft

# ------------------------------------------------------------------ Sunshine
Section "Sunshine"
$sun = Invoke-RestMethod "$api/api/sunshine/status"
Write-Host ($sun | ConvertTo-Json -Depth 4 -Compress)
Check "Sunshine erreichbar" ([bool]$sun.online) -Soft
if (-not $sun.online) {
    # Zur Einordnung: läuft der Dienst? (Auf Runnern ohne angemeldeten Benutzer startet Sunshine oft nicht)
    sc.exe query SunshineService | Out-String | Write-Host
    Tail "$env:ProgramFiles\Sunshine\config\sunshine.log" 25
}
if ($sun.online) {
    $envFile = Get-Content "$root\data\retrohub.env" -Raw | ConvertFrom-StringData
    $pair = "$($envFile.SUNSHINE_USER):$($envFile.SUNSHINE_PASSWORD)"
    $hdr = @{ Authorization = "Basic " + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($pair)) }
    $apps = $null
    for ($i = 0; $i -lt 20; $i++) {
        $apps = Invoke-RestMethod "https://127.0.0.1:47990/api/apps" -Headers $hdr -SkipCertificateCheck
        if ($apps.apps.name -contains "RetroHub") { break }
        Start-Sleep 2
    }
    Write-Host "  Apps: $($apps.apps.name -join ', ')"
    Check "Sunshine-App 'RetroHub' angelegt" ($apps.apps.name -contains "RetroHub")
    $cmd = ($apps.apps | Where-Object { $_.name -eq "RetroHub" }).cmd
    Check "Startbefehl zeigt auf pythonw" ($cmd -like "*pythonw.exe*retrohub-session*") $cmd
}

# ------------------------------------------------------------------ Controller über simulierten ESP32
Section "Controller (simulierter ESP32-Empfänger)"
$fake = Start-Process "$app\python\python.exe" -PassThru -WindowStyle Hidden `
    -ArgumentList "`"$repo\server\tools\fake_esp32.py`"", "--server", "127.0.0.1", "--hold" `
    -RedirectStandardOutput "$env:RUNNER_TEMP\fake.log" -RedirectStandardError "$env:RUNNER_TEMP\fake.err"
Start-Sleep 6
$ctl = Invoke-RestMethod "$api/api/controllers"
Write-Host ($ctl | ConvertTo-Json -Depth 6 -Compress).Substring(0, [Math]::Min(1500, ($ctl | ConvertTo-Json -Depth 6 -Compress).Length))
Check "ESP32 gemeldet" (@($ctl.esp32).Count -ge 1)
$c = @($ctl.esp32)[0].controllers | Select-Object -First 1
Check "Controller verbunden" ($null -ne $c -and $c.pad -eq 1) "(Spieler $($c.pad))"
$pad1 = @($ctl.pads) | Where-Object { $_.pad -eq 1 }
# Windows Server (Runner) unterstützt ViGEmBus offiziell nicht – auf echten PCs muss das klappen
Check "Virtuelles Xbox-Pad angeschlossen" ([bool]$pad1.active) -Soft
$drv = (Invoke-RestMethod "$api/api/diagnostics") | Where-Object { $_.name -like "ViGEmBus*" }
Write-Host "  Treiberstatus: $($drv.detail)"
Stop-Process -Id $fake.Id -Force -ErrorAction SilentlyContinue

# ------------------------------------------------------------------ Spielstart (Software-Grafik des Runners)
Section "Spielstart"
Add-Type @"
using System; using System.Runtime.InteropServices;
public static class FG {
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
}
"@
function ForegroundPid { $fp = [uint32]0; [FG]::GetWindowThreadProcessId([FG]::GetForegroundWindow(), [ref]$fp) | Out-Null; return $fp }
if ($game) {
    # Ein anderes Fenster liegt vorn (wie der Player oder ein Browser) – RetroArch muss trotzdem nach vorn
    $note = Start-Process notepad -PassThru
    Start-Sleep 2
    Invoke-RestMethod "$api/api/settings" -Method Put -ContentType "application/json" `
        -Body '{"retroarch": {"video_driver": "d3d11"}}' | Out-Null
    $r = Invoke-RestMethod "$api/api/launch" -Method Post -ContentType "application/json" `
        -Body (@{ game_id = $game.id; mode = "stream" } | ConvertTo-Json)
    Write-Host "  Start: $($r.action)"
    Start-Sleep 8
    $s = Invoke-RestMethod "$api/api/session"
    Check "RetroArch läuft" ($s.state -eq "playing") "($($s.state))" -Soft
    $ra = Get-Process retroarch -ErrorAction SilentlyContinue | Select-Object -First 1
    $fp = ForegroundPid
    $fname = (Get-Process -Id $fp -ErrorAction SilentlyContinue).ProcessName
    Check "RetroArch liegt im Vordergrund" ($ra -and $fp -eq $ra.Id) "(vorn: $fname)" -Soft
    Stop-Process -Id $note.Id -Force -ErrorAction SilentlyContinue
    Invoke-RestMethod "$api/api/session/stop-game" -Method Post | Out-Null
    Start-Sleep 4
    $s = Invoke-RestMethod "$api/api/session"
    Check "Spiel beendet" ($s.state -ne "playing") "($($s.state))"
    # Controller am PC: RetroArch soll den SDL-Treiber nutzen (gleiche Belegung für alle Controller)
    $sdl = Get-ChildItem "$root\data\retroarch-app" -Filter "SDL*.dll" -ErrorAction SilentlyContinue
    Write-Host "  SDL-Dateien bei RetroArch: $(($sdl | ForEach-Object Name) -join ', ')"
    $cfgLine = Select-String -Path "$root\data\retroarch\retroarch.cfg" -Pattern '^input_joypad_driver' -ErrorAction SilentlyContinue
    Write-Host "  $cfgLine"
    $ralog = "$root\data\logs\retroarch\retroarch.log"
    $joy = Select-String -Path $ralog -Pattern 'joypad driver|Joypad' -ErrorAction SilentlyContinue | Select-Object -First 6
    $joy | ForEach-Object { Write-Host "  $($_.Line)" }
    $fallback = Select-String -Path $ralog -Pattern "Couldn't find any joypad driver" -ErrorAction SilentlyContinue
    Check "RetroArch kennt den gewählten Controller-Treiber" (-not $fallback) "$($fallback.Line)"
    Check "RetroArch-Protokoll vorhanden" (Test-Path $ralog) -Soft
    Tail $ralog 25
}

# ------------------------------------------------------------------ 'RetroHub spielen' (ohne Fenster)
Section "RetroHub spielen (Player)"
$player = Start-Process "$app\python\pythonw.exe" -WorkingDirectory "$app\server" -PassThru `
    -ArgumentList "`"$app\server\windows\player.py`"", "--headless"
$pstate = $null
for ($i = 0; $i -lt 30 -and -not $pstate; $i++) {
    try { $pstate = Invoke-RestMethod "http://127.0.0.1:8788/player/api/state" -TimeoutSec 2 } catch { Start-Sleep 1 }
}
Check "Player antwortet" ($null -ne $pstate)
if ($pstate) {
    Check "Player nimmt den Server auf diesem PC" ($pstate.server -like "127.0.0.1:8787" -and $pstate.local) "($($pstate.server))"
    Check "Moonlight gefunden" ([bool]$pstate.moonlight)
    $lib = Invoke-RestMethod "http://127.0.0.1:8788/api/tv/library"
    Check "Bibliothek über den Player" (@($lib.games).Count -ge 1) "($(@($lib.games).Count) Spiele)"
    $page = Invoke-WebRequest "http://127.0.0.1:8788/couch/?mode=player" -UseBasicParsing
    Check "Oberfläche über den Player" ($page.StatusCode -eq 200)
    $found = Invoke-RestMethod "http://127.0.0.1:8788/player/api/discover" -TimeoutSec 60
    Check "Suche findet den Server" ([bool]($found | Where-Object { $_.local })) "($(@($found).Count) gefunden)"
    if ($game) {
        $r = Invoke-RestMethod "http://127.0.0.1:8788/api/launch" -Method Post -ContentType "application/json" `
            -Body (@{ game_id = $game.id } | ConvertTo-Json)
        Check "Spielstart über den Player: direkt auf diesem PC" ($r.player -eq "local") "($($r.action))"
        Start-Sleep 6
        Invoke-RestMethod "$api/api/session/stop-game" -Method Post | Out-Null
    }
}
Stop-Process -Id $player.Id -Force -ErrorAction SilentlyContinue
Tail "$env:LOCALAPPDATA\RetroHub\player.log" 15

# ------------------------------------------------------------------ Logs, Beenden, Deinstallieren
Section "Logs"
Tail "$root\data\logs\retrohub.log" 40
Tail "$root\data\logs\inputd.log" 20

Section "Deinstallieren"
# Wie ein Update: der Deinstaller muss laufendes RetroHub (samt Input-Daemon) selbst beenden
$u = Start-Process "$app\unins000.exe" -Wait -PassThru -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"
Check "Deinstallation" ($u.ExitCode -eq 0)
Start-Sleep 3
netsh advfirewall firewall show rule name="RetroHub ESP32-Empfänger" | Out-Null
Check "Firewall-Regel entfernt" ($LASTEXITCODE -ne 0)
Check "Spiele bleiben erhalten" (Test-Path "$root\roms\nes\RetroHub Test (World).nes")
Check "Programmordner entfernt" (-not (Test-Path "$app\server"))
Check "Moonlight entfernt" (-not (Test-Path "$app\moonlight"))

Write-Host ""
if ($script:soft.Count) { Write-Host "Hinweise (kein Fehler): $($script:soft -join ', ')" -ForegroundColor Yellow }
if ($script:failed.Count) { Write-Host "FEHLGESCHLAGEN: $($script:failed -join ', ')" -ForegroundColor Red; exit 1 }
Write-Host "Alle Prüfungen bestanden." -ForegroundColor Green
exit 0   # sonst gilt der Rückgabewert des letzten netsh-Aufrufs
