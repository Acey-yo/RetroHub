# RetroHub-Setup.exe bauen (GitHub Actions, windows-latest)
#   pwsh server/windows/build.ps1 -Version 0.7.0
# Braucht: Python 3.12 (gleiche Version wie das eingebettete), Inno Setup 6
param(
    [Parameter(Mandatory = $true)][string]$Version,
    [string]$PythonVersion = "3.12.10",
    [string]$OutDir = "dist"
)
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Invoke-WebRequest ist mit Fortschrittsbalken sehr langsam

$repo = (Resolve-Path "$PSScriptRoot\..\..").Path
$build = Join-Path $repo "build\windows"
if (Test-Path $build) { Remove-Item $build -Recurse -Force }
New-Item -ItemType Directory -Force $build, "$build\tools" | Out-Null

# Laufendes Python muss zum eingebetteten passen (Pakete mit C-Erweiterungen)
$have = (& python -c "import platform; print(platform.python_version())").Trim()
if (-not $have.StartsWith(($PythonVersion -split '\.')[0..1] -join '.')) {
    throw "Python $have gefunden, erwartet $PythonVersion"
}

Write-Host "==> Eingebettetes Python $PythonVersion"
$zip = Join-Path $build "python-embed.zip"
Invoke-WebRequest "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip" -OutFile $zip
Expand-Archive $zip "$build\python"
Remove-Item $zip
$tag = ($PythonVersion -split '\.')[0..1] -join ''
# Suchpfad: Standardbibliothek, Pakete, RetroHub-Server (..\server), dazu "site" für .pth-Dateien
Set-Content "$build\python\python$tag._pth" -Encoding ascii -Value @(
    "python$tag.zip", ".", "Lib\site-packages", "..\server", "import site")

Write-Host "==> Python-Pakete"
$env:VGAMEPAD_SKIP_VIGEMBUS_INSTALL = "true"   # den Treiber installiert setup_windows.py (still)
& python -m pip install --disable-pip-version-check --no-warn-script-location --no-compile `
    --target "$build\python\Lib\site-packages" -r "$repo\server\requirements-windows.txt"
if ($LASTEXITCODE -ne 0) { throw "pip install fehlgeschlagen" }
# Startskripte (uvicorn.exe usw.) braucht niemand
Remove-Item "$build\python\Lib\site-packages\bin" -Recurse -Force -ErrorAction SilentlyContinue

Write-Host "==> RetroHub-Dateien"
Copy-Item "$repo\server" "$build\server" -Recurse
Copy-Item "$repo\web" "$build\web" -Recurse
Copy-Item "$repo\VERSION" "$build\VERSION"
Get-ChildItem $build -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
# Linux-Teile werden unter Windows nicht gebraucht
Remove-Item "$build\server\deploy\systemd", "$build\server\deploy\udev", "$build\server\deploy\sway", `
    "$build\server\install.sh" -Recurse -Force -ErrorAction SilentlyContinue

Write-Host "==> 7zr.exe (entpackt RetroArch bei der Einrichtung)"
Invoke-WebRequest "https://www.7-zip.org/a/7zr.exe" -OutFile "$build\tools\7zr.exe"

Write-Host "==> Probe: eingebettetes Python startet und findet RetroHub"
# vgamepad nicht importieren: verbindet sich dabei schon mit dem Treiber (auf dem Build-Rechner nicht da)
$env:RETROHUB_ROOT = Join-Path $build "probe-root"
& "$build\python\python.exe" -c "import importlib.util as u, retrohub.api, uvicorn, pystray; assert u.find_spec('vgamepad'); print('ok')"
if ($LASTEXITCODE -ne 0) { throw "Eingebettetes Python unvollständig" }
Remove-Item Env:RETROHUB_ROOT
Remove-Item (Join-Path $build "probe-root") -Recurse -Force -ErrorAction SilentlyContinue

Write-Host "==> Installer bauen"
$iscc = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe") |
    Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 (ISCC.exe) nicht gefunden" }
$out = Join-Path $repo $OutDir
New-Item -ItemType Directory -Force $out | Out-Null
& $iscc "/DAppVersion=$Version" "/DBuild=$build" "/O$out" "$PSScriptRoot\retrohub.iss"
if ($LASTEXITCODE -ne 0) { throw "ISCC fehlgeschlagen" }
Get-Item "$out\RetroHub-Setup.exe" | Format-Table Name, Length
