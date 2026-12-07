param(
    [ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version = '1.0.0',
    [string]$Python,
    [string]$SigningCertificate,
    [switch]$UseInstalledSigningCertificate
)

$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Build = Join-Path $Root 'packaging-temp/download-attachment'
if (-not $Python) {
    $LocalPython = Join-Path $Root '.venv/Scripts/python.exe'
    $Python = if (Test-Path -LiteralPath $LocalPython) { $LocalPython } else { 'python' }
}
$Compiler = (Get-Command iscc.exe -ErrorAction SilentlyContinue).Source
if (-not $Compiler) {
    $Compiler = @(
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6/ISCC.exe')
        (Join-Path $env:LOCALAPPDATA 'Programs/Inno Setup 6/ISCC.exe')
    ) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if (-not $Compiler) { throw 'Inno Setup 6 is required.' }

$Thumbprint = 'C4F1B12A3BCCC73BEF903FA3796304CF0E67670D'
if ($UseInstalledSigningCertificate) {
    if ($SigningCertificate) { throw 'Choose one signing method.' }
    $InstalledCertificate = Get-Item -LiteralPath "Cert:/CurrentUser/My/$Thumbprint"
    if (-not $InstalledCertificate.HasPrivateKey) { throw 'The approved signing certificate has no private key.' }
}

function Sign-File($Path) {
    if ($UseInstalledSigningCertificate) {
        $Signature = Set-AuthenticodeSignature -LiteralPath $Path -Certificate $InstalledCertificate -HashAlgorithm SHA256 -TimestampServer 'http://timestamp.digicert.com'
        if ($Signature.Status -ne 'Valid') { throw "Could not sign ${Path}: $($Signature.StatusMessage)" }
        return
    }
    if (-not $SigningCertificate) { return }
    & $SignTool sign /fd SHA256 /td SHA256 /tr http://timestamp.digicert.com /f $SigningCertificate /p $env:SIGNING_CERTIFICATE_PASSWORD $Path
    if ($LASTEXITCODE -ne 0) { throw "Could not sign $Path" }
}

if ($SigningCertificate) {
    $Certificate = [System.Security.Cryptography.X509Certificates.X509Certificate2]::new(
        (Resolve-Path -LiteralPath $SigningCertificate).Path, $env:SIGNING_CERTIFICATE_PASSWORD,
        [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::EphemeralKeySet)
    try {
        if ($Certificate.Thumbprint -ne $Thumbprint) { throw 'Unexpected signing certificate.' }
    } finally { $Certificate.Dispose() }
    $SignTool = (Get-ChildItem "${env:ProgramFiles(x86)}/Windows Kits/10/bin" -Recurse -Filter signtool.exe |
        Where-Object { $_.Directory.Name -eq 'x64' } | Sort-Object FullName -Descending | Select-Object -First 1).FullName
    if (-not $SignTool) { throw 'Windows SDK SignTool is required for an official release.' }
}

Push-Location $Root
try {
    $Codecs = Join-Path $Root 'packaging-temp/attachment-codecs/bundle'
    if (-not (Test-Path -LiteralPath (Join-Path $Codecs 'jpegtran.exe'))) {
        $Codecs = & ./scripts/stage_attachment_codecs.ps1 -Destination (Split-Path -Parent $Codecs)
    }
    & npm.cmd exec --prefix frontend -- tsc --project frontend/tsconfig.app.json
    if ($LASTEXITCODE -ne 0) { throw 'Type check failed.' }
    & npm.cmd exec --prefix frontend -- vite build --config frontend/vite.download-attachment.config.js
    if ($LASTEXITCODE -ne 0) { throw 'Standalone frontend build failed.' }

    $Arguments = @(
        '--noconfirm', '--windowed', '--onedir', '--name', 'Download Attachment',
        '--icon', (Join-Path $Root 'installer/download-attachment.ico'),
        '--distpath', "$Build/dist", '--workpath', "$Build/work", '--specpath', "$Build/spec",
        '--add-data', "$Build/frontend;download-attachment-ui", '--add-data', "$Codecs;attachment-codecs",
        '--hidden-import', 'uvicorn.loops.asyncio', '--hidden-import', 'uvicorn.protocols.http.h11_impl',
        '--hidden-import', 'uvicorn.lifespan.on', '--hidden-import', 'win32crypt',
        '--collect-all', 'cryptography', '--copy-metadata', 'pypdf',
        '--collect-all', 'pillow_heif', '--copy-metadata', 'pillow-heif',
        '--exclude-module', 'numpy', '--exclude-module', 'pandas', '--exclude-module', 'polars', '--exclude-module', 'pyarrow',
        '--exclude-module', 'backend.legal_workspace', '--exclude-module', 'backend.legal_platform',
        'download_attachment_launcher.py'
    )
    # Match the main Windows package when the Python host ships a separate TLS policy.
    $PythonSslPolicy = & $Python -c "from pathlib import Path; import ssl; p = Path(ssl.__file__).with_name('codex-rejected-cas.pem'); print(p if p.is_file() else '')"
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect the Python TLS policy.' }
    if ($PythonSslPolicy -and (Test-Path -LiteralPath $PythonSslPolicy)) {
        $Arguments += @('--add-data', "$PythonSslPolicy;.")
    }
    & $Python -m PyInstaller @Arguments
    if ($LASTEXITCODE -ne 0) { throw 'Could not package the standalone app.' }
    $App = Join-Path $Build 'dist/Download Attachment'
    Set-Content -Encoding ascii -NoNewline -LiteralPath (Join-Path $App 'app-version.txt') -Value $Version
    Sign-File (Join-Path $App 'Download Attachment.exe')
    & $Compiler "/DAppVersion=$Version" 'installer/download-attachment.iss'
    if ($LASTEXITCODE -ne 0) { throw 'Could not build the standalone installer.' }
    $Installer = Join-Path $Root "release/download-attachment/Download-Attachment-Setup-$Version.exe"
    Sign-File $Installer
    Write-Host "Installer created at $Installer"
} finally {
    Pop-Location
}
