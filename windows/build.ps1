[CmdletBinding()]
param(
    [switch]$Clean,
    [switch]$SkipInstaller
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

if ($Clean) {
    foreach ($Path in @('.build-venv', 'build', 'dist')) {
        $Resolved = [System.IO.Path]::GetFullPath((Join-Path $RepoRoot $Path))
        if ($Resolved.StartsWith($RepoRoot + [System.IO.Path]::DirectorySeparatorChar) -and (Test-Path -LiteralPath $Resolved)) {
            Remove-Item -LiteralPath $Resolved -Recurse -Force
        }
    }
}

$Python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'
if (-not (Test-Path -LiteralPath $Python)) {
    $Python = (Get-Command py.exe -ErrorAction Stop).Source
}

if (-not (Test-Path -LiteralPath '.build-venv\Scripts\python.exe')) {
    & $Python -m venv .build-venv
}
$BuildPython = Join-Path $RepoRoot '.build-venv\Scripts\python.exe'
& $BuildPython -m pip install --upgrade pip
& $BuildPython -m pip install -r requirements.txt -r windows\requirements-build.txt

if (Get-Command npx.cmd -ErrorAction SilentlyContinue) {
    & npx.cmd --yes --package sass sass web\scss\main.scss web\css\main.css --style=expanded --no-source-map
}

# The small Evergreen bootstrapper obtains the current shared WebView2 Runtime
# at installation time. This closes the clean-PC gap without bundling a large,
# quickly stale fixed runtime. Only a valid Microsoft-signed binary is accepted.
$WebViewRoot = Join-Path $RepoRoot '.build-helpers\webview2'
$WebViewBootstrapper = Join-Path $WebViewRoot 'MicrosoftEdgeWebview2Setup.exe'
New-Item -ItemType Directory -Path $WebViewRoot -Force | Out-Null
Invoke-WebRequest -Uri 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $WebViewBootstrapper
$WebViewSignature = Get-AuthenticodeSignature -LiteralPath $WebViewBootstrapper
if ($WebViewSignature.Status -ne 'Valid' -or $WebViewSignature.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') {
    Remove-Item -LiteralPath $WebViewBootstrapper -Force -ErrorAction SilentlyContinue
    throw 'The WebView2 Evergreen bootstrapper does not have a valid Microsoft signature.'
}

# Embed the newest official aria2 Windows x64 release as an offline-safe fallback.
# Setup still checks for a newer release at installation time.
$HelperRoot = Join-Path $RepoRoot '.build-helpers\aria2'
$HelperRecord = Join-Path $HelperRoot 'INSTALL.json'
$Release = Invoke-RestMethod -Uri 'https://api.github.com/repos/aria2/aria2/releases/latest' -Headers @{ 'User-Agent' = 'Stacks-Windows-builder' }
$Asset = $Release.assets | Where-Object { $_.name -match 'win-64bit.*\.zip$' } | Select-Object -First 1
if (-not $Asset) { throw 'The latest aria2 release has no Windows x64 ZIP asset.' }
$NeedsHelper = $true
if (Test-Path -LiteralPath $HelperRecord) {
    try { $NeedsHelper = ((Get-Content -Raw $HelperRecord | ConvertFrom-Json).version -ne $Release.tag_name) } catch { $NeedsHelper = $true }
}
if ($NeedsHelper) {
    $Staging = Join-Path $RepoRoot '.build-helpers\aria2-staging'
    $Archive = Join-Path $RepoRoot '.build-helpers\aria2.zip'
    if (Test-Path -LiteralPath $Staging) { Remove-Item -LiteralPath $Staging -Recurse -Force }
    if (Test-Path -LiteralPath $HelperRoot) { Remove-Item -LiteralPath $HelperRoot -Recurse -Force }
    New-Item -ItemType Directory -Path $Staging -Force | Out-Null
    Invoke-WebRequest -Uri $Asset.browser_download_url -OutFile $Archive -Headers @{ 'User-Agent' = 'Stacks-Windows-builder' }
    Expand-Archive -LiteralPath $Archive -DestinationPath $Staging -Force
    $Executable = Get-ChildItem -LiteralPath $Staging -Filter aria2c.exe -Recurse | Select-Object -First 1
    if (-not $Executable) { throw 'The downloaded aria2 archive does not contain aria2c.exe.' }
    New-Item -ItemType Directory -Path $HelperRoot -Force | Out-Null
    Copy-Item -LiteralPath $Executable.FullName -Destination (Join-Path $HelperRoot 'aria2c.exe')
    $License = Get-ChildItem -LiteralPath $Staging -Filter COPYING -Recurse | Select-Object -First 1
    if ($License) { Copy-Item -LiteralPath $License.FullName -Destination (Join-Path $HelperRoot 'COPYING') }
    [ordered]@{ version=$Release.tag_name; asset=$Asset.name; source=$Asset.browser_download_url; embedded_at=(Get-Date).ToUniversalTime().ToString('o') } |
        ConvertTo-Json | Set-Content -LiteralPath $HelperRecord -Encoding UTF8
    Remove-Item -LiteralPath $Archive -Force
    Remove-Item -LiteralPath $Staging -Recurse -Force
}

Push-Location windows
try {
    & $BuildPython -m PyInstaller --noconfirm --distpath ..\dist --workpath ..\build Stacks.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE." }
} finally {
    Pop-Location
}

if (-not $SkipInstaller) {
    $Candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')
    )
    $ISCC = $Candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (-not $ISCC) { throw 'Install Inno Setup 6, then rerun this script.' }
    $Version = (Get-Content -Raw (Join-Path $RepoRoot 'VERSION')).Trim()
    if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "VERSION is not a semantic version: $Version" }
    & $ISCC "/DAppVersion=$Version" windows\Stacks.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed with exit code $LASTEXITCODE." }
}

Write-Host 'Windows build completed.'
