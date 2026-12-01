param([Parameter(Mandatory = $true)][string]$Destination)

$ErrorActionPreference = 'Stop'
$destinationPath = [IO.Path]::GetFullPath($Destination)
$release = '3.2.0-1'
$checksum = '7c001d00df557cfee969ad43d37b9c31ae22869e8aac4091a89dc3ae6d95e11d'
$archiveName = "mingw-w64-ucrt-x86_64-libjpeg-turbo-$release-any.pkg.tar.zst"
$staging = Join-Path $destinationPath $release
$archive = Join-Path $staging $archiveName
New-Item -ItemType Directory -Path $staging -Force | Out-Null
if (!(Test-Path -LiteralPath $archive) -or (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $checksum) {
    Invoke-WebRequest -Uri "https://mirror.msys2.org/mingw/ucrt64/$archiveName" -OutFile $archive
}
if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $checksum) {
    throw 'The attachment codec archive failed checksum verification.'
}
& tar.exe -xf $archive -C $staging ucrt64/bin/jpegtran.exe ucrt64/bin/libjpeg-8.dll ucrt64/share/licenses/libjpeg-turbo
if ($LASTEXITCODE -ne 0) { throw 'Unable to extract the attachment JPEG codec.' }
$bundle = Join-Path $destinationPath 'bundle'
New-Item -ItemType Directory -Path $bundle -Force | Out-Null
Copy-Item -LiteralPath (Join-Path $staging 'ucrt64/bin/jpegtran.exe'), (Join-Path $staging 'ucrt64/bin/libjpeg-8.dll') -Destination $bundle -Force
$licenses = Join-Path $bundle 'licenses'
New-Item -ItemType Directory -Path $licenses -Force | Out-Null
Get-ChildItem -LiteralPath (Join-Path $staging 'ucrt64/share/licenses/libjpeg-turbo') | Copy-Item -Destination $licenses -Recurse -Force
$version = & (Join-Path $bundle 'jpegtran.exe') -version 2>&1
if ($LASTEXITCODE -ne 0 -or "$version" -notmatch '3\.2\.0') { throw 'The attachment JPEG codec did not start.' }
$bundle
