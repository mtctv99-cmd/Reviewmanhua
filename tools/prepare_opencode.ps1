$ErrorActionPreference = 'Stop'
$version = '2.0.32'
$integrity = '8vim3HxOdy5VaL686BvwozryJCaiet5PiMIC/Ir9rP6h9m+qtd9KBV/2Hd2yuXvpq8ykNlFgHziAqwfsbkyrQg=='
$destination = Join-Path $PSScriptRoot '../src-tauri/bin'
$tempDir = Join-Path ([System.IO.Path]::GetTempPath()) ('mk-opencode-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $tempDir | Out-Null
try {
    $archive = Join-Path $tempDir 'opencode.tgz'
    $url = "https://registry.npmjs.org/@opencode/cli-windows-x64-baseline/-/cli-windows-x64-baseline-$version.tgz"
    curl.exe --fail --silent --show-error --location --retry 2 --max-time 180 --output $archive $url
    if ($LASTEXITCODE -ne 0) { throw 'OpenCode download failed.' }
    $stream = [System.IO.File]::OpenRead($archive)
    $sha512 = [System.Security.Cryptography.SHA512]::Create()
    try {
        $archiveIntegrity = [Convert]::ToBase64String($sha512.ComputeHash($stream))
    } finally {
        $sha512.Dispose()
        $stream.Dispose()
    }
    if ($archiveIntegrity -cne $integrity) {
        throw 'OpenCode archive integrity check failed.'
    }
    $extractDir = Join-Path $tempDir 'extracted'
    New-Item -ItemType Directory -Path $extractDir | Out-Null
    $tar = Join-Path $env:SystemRoot 'System32/tar.exe'
    & $tar -xf $archive -C $extractDir package/bin/opencode.exe
    if ($LASTEXITCODE -ne 0) { throw 'OpenCode extraction failed.' }
    $binary = Join-Path $extractDir 'package/bin/opencode.exe'
    $reported = & $binary --version
    if ($LASTEXITCODE -ne 0 -or "$reported" -ne "opencode v$version") {
        throw "Unexpected OpenCode version: $reported"
    }
    New-Item -ItemType Directory -Path $destination -Force | Out-Null
    Copy-Item -LiteralPath $binary -Destination (Join-Path $destination 'opencode.exe') -Force
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'opencode-LICENSE.txt') -Destination $destination -Force
} finally {
    $resolved = (Resolve-Path -LiteralPath $tempDir).ProviderPath
    if ($resolved -eq $tempDir -and (Split-Path -Parent $resolved) -eq [System.IO.Path]::GetTempPath().TrimEnd('\')) {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
