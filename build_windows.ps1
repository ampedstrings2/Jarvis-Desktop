$ErrorActionPreference = 'Stop'
$source = $PSScriptRoot
$release = Join-Path $source 'release'
$work = Join-Path $source 'build'
$app = Join-Path $release 'Jarvis'
$sourceFull = [IO.Path]::GetFullPath($source).TrimEnd('\') + '\'
foreach ($targetPath in @($release, $work)) {
    $targetFull = [IO.Path]::GetFullPath($targetPath)
    if (-not $targetFull.StartsWith($sourceFull, [StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to clean a path outside the project folder: $targetFull"
    }
}
if (-not (Get-Command pyinstaller -ErrorAction SilentlyContinue)) {
    throw 'PyInstaller is missing. Run: py -m pip install -r requirements.txt'
}
if (Test-Path -LiteralPath $release) { Remove-Item -LiteralPath $release -Recurse -Force }
if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
New-Item -ItemType Directory -Path $app -Force | Out-Null

python (Join-Path $source 'make_logo.py')
if ($LASTEXITCODE -ne 0) { throw 'Could not generate the Jarvis application icon.' }

pyinstaller --noconfirm --clean --windowed --onedir --name Jarvis --icon (Join-Path $source 'jarvis.ico') --distpath $release --workpath (Join-Path $work 'desktop') --specpath (Join-Path $work 'specs') --add-data "$source\ocr_worker.ps1;." --add-data "$source\jarvis.ico;." "$source\desktop.pyw"
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed while building the desktop app.' }
pyinstaller --noconfirm --clean --onefile --console --name JarvisIndexer --distpath $app --workpath (Join-Path $work 'indexer') --specpath (Join-Path $work 'specs') --add-data "$source\ocr_worker.ps1;." --hidden-import pypdf "$source\jarvis.py"
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed while building the file indexer.' }
pyinstaller --noconfirm --clean --onefile --windowed --name JarvisSetup --icon (Join-Path $source 'jarvis.ico') --distpath $app --workpath (Join-Path $work 'provider-setup') --specpath (Join-Path $work 'specs') --add-data "$source\jarvis.ico;." "$source\configure_claude_key.pyw"
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed while building secure provider setup.' }
Copy-Item -LiteralPath (Join-Path $source 'LICENSE') -Destination (Join-Path $app 'LICENSE.txt') -Force
Copy-Item -LiteralPath (Join-Path $source 'jarvis.ico') -Destination (Join-Path $app 'jarvis.ico') -Force

$signingThumbprint = $env:JARVIS_SIGNING_THUMBPRINT
if ($signingThumbprint) {
    $signTool = Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\bin' -Filter signtool.exe -Recurse -ErrorAction SilentlyContinue |
        Where-Object FullName -Match '\\x64\\signtool\.exe$' | Sort-Object FullName -Descending | Select-Object -First 1
    if (-not $signTool) { throw 'A Windows SDK SignTool installation is required for signing.' }
    $toSign = @((Join-Path $app 'Jarvis.exe'), (Join-Path $app 'JarvisIndexer.exe'), (Join-Path $app 'JarvisSetup.exe'))
    foreach ($file in $toSign) {
        & $signTool.FullName sign /sha1 $signingThumbprint /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 $file
        if ($LASTEXITCODE -ne 0) { throw "Signing failed for $file" }
        & $signTool.FullName verify /pa /v $file
        if ($LASTEXITCODE -ne 0) { throw "Signature verification failed for $file" }
    }
}

$payload = Join-Path $release 'JarvisPayload.zip'
Compress-Archive -Path (Join-Path $app '*') -DestinationPath $payload -CompressionLevel Optimal
pyinstaller --noconfirm --clean --onefile --windowed --name Jarvis-Setup --icon (Join-Path $source 'jarvis.ico') --distpath $release --workpath (Join-Path $work 'installer') --specpath (Join-Path $work 'specs') --add-data "$payload;." --add-data "$source\jarvis.ico;." "$source\setup_installer.pyw"
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed while building the self-contained installer.' }
if ($signingThumbprint) {
    & $signTool.FullName sign /sha1 $signingThumbprint /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 (Join-Path $release 'Jarvis-Setup.exe')
    if ($LASTEXITCODE -ne 0) { throw 'Signing failed for the setup installer.' }
    & $signTool.FullName verify /pa /v (Join-Path $release 'Jarvis-Setup.exe')
    if ($LASTEXITCODE -ne 0) { throw 'Signature verification failed for the setup installer.' }
} else {
    Write-Warning 'No trusted code-signing certificate was configured; this build is unsigned and may show a SmartScreen prompt.'
}
Remove-Item -LiteralPath $payload -Force
Copy-Item -LiteralPath (Join-Path $source 'README.md') -Destination (Join-Path $release 'README.md') -Force
Copy-Item -LiteralPath (Join-Path $source 'RELEASE_NOTES.md') -Destination (Join-Path $release 'RELEASE_NOTES.md') -Force
Copy-Item -LiteralPath (Join-Path $source 'LICENSE') -Destination (Join-Path $release 'LICENSE.txt') -Force
$hash = (Get-FileHash -LiteralPath (Join-Path $release 'Jarvis-Setup.exe') -Algorithm SHA256).Hash
Set-Content -LiteralPath (Join-Path $release 'SHA256SUMS.txt') -Value "$hash  Jarvis-Setup.exe" -Encoding ASCII
Write-Host "Build complete: $(Join-Path $release 'Jarvis-Setup.exe')"
