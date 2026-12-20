# Lino Dive - first setup step (started by "Install Lino Dive.bat").
# 1. Finds Python 3.13 or installs it: winget if available, otherwise straight from python.org.
# 2. Installs what the setup window needs (PySide6) and checks it works.
# 3. Opens the setup window (installer.py). Everything else happens there.
# No admin rights needed. Only ASCII in this file on purpose (old PowerShell versions).

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'      # the progress bar makes downloads 10x slower in PowerShell 5
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch {}
$hier = Split-Path -Parent $MyInvocation.MyCommand.Path

function Zeige($en, $de) {
    Write-Host "  $en"
    Write-Host "  $de" -ForegroundColor DarkGray
}

function Finde-Python {
    $kandidaten = @(
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:ProgramFiles\Python313\python.exe"
    )
    foreach ($k in $kandidaten) { if (Test-Path $k) { return $k } }
    foreach ($py in @('py', "$env:LOCALAPPDATA\Programs\Python\Launcher\py.exe", "$env:WINDIR\py.exe")) {
        try {
            $p = & $py -3.13 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $p) {
                $p = "$p".Trim()
                if (Test-Path $p) { return $p }
            }
        } catch {}
    }
    return $null
}

function Fehler($en, $de) {
    Write-Host ""
    Write-Host "  $en" -ForegroundColor Red
    Write-Host "  $de" -ForegroundColor Red
    Write-Host ""
    exit 1
}

Write-Host ""
Write-Host "  Lino Dive Setup" -ForegroundColor Cyan
Write-Host "  ---------------"
Write-Host ""

# ---------------------------------------------------------------- 1. Python 3.13
$python = Finde-Python
if (-not $python -and (Get-Command winget -ErrorAction SilentlyContinue)) {
    Zeige "Installing Python 3.13 (winget) ..." "Installiere Python 3.13 (winget) ..."
    try {
        winget install -e --id Python.Python.3.13 --scope user --silent `
            --accept-package-agreements --accept-source-agreements `
            --override "/quiet InstallAllUsers=0 InstallLauncherAllUsers=0 PrependPath=1 Include_launcher=1 Include_test=0" | Out-Host
    } catch {}
    $python = Finde-Python
}
if (-not $python) {
    Zeige "Downloading Python 3.13 from python.org ..." "Lade Python 3.13 von python.org ..."
    $arch = 'amd64'
    if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { $arch = 'arm64' }
    $version = $null
    try {
        $liste = (Invoke-WebRequest 'https://www.python.org/ftp/python/' -UseBasicParsing).Content
        $versionen = [regex]::Matches($liste, 'href="(3\.13\.\d+)/"') | ForEach-Object { $_.Groups[1].Value } |
            Sort-Object { [version]$_ } -Descending
        foreach ($v in $versionen) {
            try {
                Invoke-WebRequest "https://www.python.org/ftp/python/$v/python-$v-$arch.exe" -Method Head -UseBasicParsing | Out-Null
                $version = $v
                break
            } catch {}
        }
    } catch {}
    if (-not $version) { $version = '3.13.1' }
    $datei = Join-Path $env:TEMP "python-$version-$arch.exe"
    try {
        Invoke-WebRequest "https://www.python.org/ftp/python/$version/python-$version-$arch.exe" -OutFile $datei -UseBasicParsing
    } catch {
        Fehler "Python could not be downloaded. Check your internet connection and run the setup again." `
               "Python konnte nicht geladen werden. Pruefe deine Internetverbindung und starte das Setup nochmal."
    }
    Zeige "Installing Python $version ... (about 1 minute)" "Installiere Python $version ... (etwa 1 Minute)"
    Start-Process $datei -ArgumentList '/quiet', 'InstallAllUsers=0', 'InstallLauncherAllUsers=0', 'PrependPath=1',
        'Include_launcher=1', 'Include_test=0' -Wait
    Remove-Item $datei -ErrorAction SilentlyContinue
    $python = Finde-Python
}
if (-not $python) {
    Fehler "Python could not be installed. Restart the PC and run the setup again." `
           "Python liess sich nicht installieren. Starte den PC neu und fuehre das Setup nochmal aus."
}
Zeige "Python: $python" "Python gefunden."

# ---------------------------------------------------------------- 2. setup window needs PySide6
Zeige "Preparing the setup window ... (about 1 minute)" "Bereite das Setup-Fenster vor ... (etwa 1 Minute)"
& $python -m pip install --upgrade --disable-pip-version-check --quiet PySide6 | Out-Host
& $python -c "import PySide6.QtWidgets" 2>$null
if ($LASTEXITCODE -ne 0) {
    Fehler "The setup window could not be prepared. Check your internet connection and run the setup again." `
           "Das Setup-Fenster konnte nicht vorbereitet werden. Pruefe deine Internetverbindung und starte das Setup nochmal."
}

# ---------------------------------------------------------------- 3. open the setup window
$pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
if (-not (Test-Path $pythonw)) { $pythonw = $python }
Start-Process $pythonw -ArgumentList ('"' + (Join-Path $hier 'installer.py') + '"') -WorkingDirectory $hier
Zeige "The setup window is opening. You can close this window." "Das Setup-Fenster oeffnet sich. Dieses Fenster kannst du schliessen."
exit 0
