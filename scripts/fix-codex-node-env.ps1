param(
  [string]$NodeInstallDir = "C:\Program Files\nodejs"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$userProfile = $env:USERPROFILE
if ([string]::IsNullOrWhiteSpace($userProfile)) {
  throw "USERPROFILE is missing. Run this script from a normal Windows user session."
}

$homeDrive = [System.IO.Path]::GetPathRoot($userProfile).TrimEnd("\")
$homePath = $userProfile.Substring($homeDrive.Length)
$appData = Join-Path $userProfile "AppData\Roaming"
$localAppData = Join-Path $userProfile "AppData\Local"
$npmBin = Join-Path $appData "npm"
$profileDir = Join-Path $userProfile "Documents\PowerShell"
$profilePath = Join-Path $profileDir "Microsoft.PowerShell_profile.ps1"

$nodeExe = Join-Path $NodeInstallDir "node.exe"
$npmCmdSystem = Join-Path $NodeInstallDir "npm.cmd"
$npxCmdSystem = Join-Path $NodeInstallDir "npx.cmd"

if (-not (Test-Path $nodeExe)) {
  throw "Cannot find node.exe at '$nodeExe'. Pass -NodeInstallDir if Node is installed elsewhere."
}

New-Item -ItemType Directory -Force -Path $npmBin | Out-Null
New-Item -ItemType Directory -Force -Path $profileDir | Out-Null
if (-not (Test-Path $profilePath)) {
  New-Item -ItemType File -Path $profilePath | Out-Null
}

function Set-UserEnvVar {
  param(
    [Parameter(Mandatory = $true)][string]$Name,
    [Parameter(Mandatory = $true)][string]$Value
  )

  [Environment]::SetEnvironmentVariable($Name, $Value, "User")
}

function Ensure-FileContent {
  param(
    [Parameter(Mandatory = $true)][string]$Path,
    [Parameter(Mandatory = $true)][string]$Content,
    [Parameter(Mandatory = $true)][ValidateSet("UTF8", "ASCII")][string]$Encoding
  )

  $current = if (Test-Path $Path) { Get-Content -Raw $Path } else { "" }
  if ($current -ne $Content) {
    Set-Content -Path $Path -Value $Content -Encoding $Encoding
  }
}

$envBootstrapPs = @'
if ($env:USERPROFILE) {
  $mkHomeDrive = [System.IO.Path]::GetPathRoot($env:USERPROFILE).TrimEnd("\")
  $mkHomePath = $env:USERPROFILE.Substring($mkHomeDrive.Length)
  if ([string]::IsNullOrWhiteSpace($env:APPDATA)) {
    $env:APPDATA = Join-Path $env:USERPROFILE "AppData\Roaming"
  }
  if ([string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
    $env:LOCALAPPDATA = Join-Path $env:USERPROFILE "AppData\Local"
  }
  if ([string]::IsNullOrWhiteSpace($env:HOMEDRIVE)) {
    $env:HOMEDRIVE = $mkHomeDrive
  }
  if ([string]::IsNullOrWhiteSpace($env:HOMEPATH)) {
    $env:HOMEPATH = $mkHomePath
  }
}
if ([string]::IsNullOrWhiteSpace($env:SystemRoot) -and (Test-Path "C:\Windows")) {
  $env:SystemRoot = "C:\Windows"
}
if ([string]::IsNullOrWhiteSpace($env:ProgramFiles) -and (Test-Path "C:\Program Files")) {
  $env:ProgramFiles = "C:\Program Files"
}
if ($env:USERPROFILE) {
  $mkNpmBin = Join-Path $env:USERPROFILE "AppData\Roaming\npm"
  if ((Test-Path $mkNpmBin) -and -not $env:PATH.StartsWith("$mkNpmBin;", [System.StringComparison]::OrdinalIgnoreCase)) {
    $env:PATH = "$mkNpmBin;$env:PATH"
  }
}
'@

$profileMarkerStart = "# MK-CODEX-NODE-FIX:START"
$profileMarkerEnd = "# MK-CODEX-NODE-FIX:END"
$profileBlock = @"
$profileMarkerStart
$envBootstrapPs
$profileMarkerEnd
"@

$profileContent = Get-Content -Raw $profilePath
if ($profileContent -match [regex]::Escape($profileMarkerStart) + ".*?" + [regex]::Escape($profileMarkerEnd)) {
  $profileContent = [regex]::Replace(
    $profileContent,
    [regex]::Escape($profileMarkerStart) + ".*?" + [regex]::Escape($profileMarkerEnd),
    [System.Text.RegularExpressions.MatchEvaluator]{ param($m) $profileBlock },
    [System.Text.RegularExpressions.RegexOptions]::Singleline
  )
} else {
  if ($profileContent.Length -gt 0 -and -not $profileContent.EndsWith("`r`n") -and -not $profileContent.EndsWith("`n")) {
    $profileContent += "`r`n"
  }
  $profileContent += $profileBlock + "`r`n"
}
Set-Content -Path $profilePath -Value $profileContent -Encoding UTF8

$nodePs1 = @"
#!/usr/bin/env pwsh

$envBootstrapPs

`$nodeExe = "$nodeExe"
if (`$MyInvocation.ExpectingInput) {
  `$input | & `$nodeExe @args
} else {
  & `$nodeExe @args
}
exit `$LASTEXITCODE
"@

$nodeCmd = @"
@ECHO OFF
SETLOCAL
IF NOT DEFINED APPDATA IF DEFINED USERPROFILE SET "APPDATA=%USERPROFILE%\AppData\Roaming"
IF NOT DEFINED LOCALAPPDATA IF DEFINED USERPROFILE SET "LOCALAPPDATA=%USERPROFILE%\AppData\Local"
IF NOT DEFINED HOMEDRIVE IF DEFINED USERPROFILE SET "HOMEDRIVE=%USERPROFILE:~0,2%"
IF NOT DEFINED HOMEPATH IF DEFINED USERPROFILE SET "HOMEPATH=%USERPROFILE:~2%"
IF NOT DEFINED SystemRoot SET "SystemRoot=C:\Windows"
IF NOT DEFINED ProgramFiles SET "ProgramFiles=C:\Program Files"
"$nodeExe" %*
"@

$npmPs1 = @"
#!/usr/bin/env pwsh

$envBootstrapPs

`$npmCmd = "$npmCmdSystem"
if (`$MyInvocation.ExpectingInput) {
  `$input | & `$npmCmd @args
} else {
  & `$npmCmd @args
}
exit `$LASTEXITCODE
"@

$npmCmd = @"
@ECHO OFF
SETLOCAL
IF NOT DEFINED APPDATA IF DEFINED USERPROFILE SET "APPDATA=%USERPROFILE%\AppData\Roaming"
IF NOT DEFINED LOCALAPPDATA IF DEFINED USERPROFILE SET "LOCALAPPDATA=%USERPROFILE%\AppData\Local"
IF NOT DEFINED HOMEDRIVE IF DEFINED USERPROFILE SET "HOMEDRIVE=%USERPROFILE:~0,2%"
IF NOT DEFINED HOMEPATH IF DEFINED USERPROFILE SET "HOMEPATH=%USERPROFILE:~2%"
IF NOT DEFINED SystemRoot SET "SystemRoot=C:\Windows"
IF NOT DEFINED ProgramFiles SET "ProgramFiles=C:\Program Files"
CALL "$npmCmdSystem" %*
"@

$npxPs1 = @"
#!/usr/bin/env pwsh

$envBootstrapPs

`$npxCmd = "$npxCmdSystem"
if (`$MyInvocation.ExpectingInput) {
  `$input | & `$npxCmd @args
} else {
  & `$npxCmd @args
}
exit `$LASTEXITCODE
"@

$npxCmd = @"
@ECHO OFF
SETLOCAL
IF NOT DEFINED APPDATA IF DEFINED USERPROFILE SET "APPDATA=%USERPROFILE%\AppData\Roaming"
IF NOT DEFINED LOCALAPPDATA IF DEFINED USERPROFILE SET "LOCALAPPDATA=%USERPROFILE%\AppData\Local"
IF NOT DEFINED HOMEDRIVE IF DEFINED USERPROFILE SET "HOMEDRIVE=%USERPROFILE:~0,2%"
IF NOT DEFINED HOMEPATH IF DEFINED USERPROFILE SET "HOMEPATH=%USERPROFILE:~2%"
IF NOT DEFINED SystemRoot SET "SystemRoot=C:\Windows"
IF NOT DEFINED ProgramFiles SET "ProgramFiles=C:\Program Files"
CALL "$npxCmdSystem" %*
"@

$codexPs1Path = Join-Path $npmBin "codex.ps1"
$codexCmdPath = Join-Path $npmBin "codex.cmd"
if (-not (Test-Path $codexPs1Path) -or -not (Test-Path $codexCmdPath)) {
  Write-Warning "codex wrapper not found in $npmBin. Install Codex globally first, then re-run this script."
}

$codexPs1 = @"
#!/usr/bin/env pwsh

$envBootstrapPs

`$basedir = Split-Path `$MyInvocation.MyCommand.Definition -Parent

`$exe = ""
if (`$PSVersionTable.PSVersion -lt "6.0" -or `$IsWindows) {
  `$exe = ".exe"
}
`$ret = 0
if (Test-Path "`$basedir/node`$exe") {
  if (`$MyInvocation.ExpectingInput) {
    `$input | & "`$basedir/node`$exe" "`$basedir/node_modules/@openai/codex/bin/codex.js" `$args
  } else {
    & "`$basedir/node`$exe" "`$basedir/node_modules/@openai/codex/bin/codex.js" `$args
  }
  `$ret = `$LASTEXITCODE
} else {
  if (`$MyInvocation.ExpectingInput) {
    `$input | & "node`$exe" "`$basedir/node_modules/@openai/codex/bin/codex.js" `$args
  } else {
    & "node`$exe" "`$basedir/node_modules/@openai/codex/bin/codex.js" `$args
  }
  `$ret = `$LASTEXITCODE
}
exit `$ret
"@

$codexCmd = @'
@ECHO OFF
GOTO start
:find_dp0
SET dp0=%~dp0
EXIT /b
:start
SETLOCAL
CALL :find_dp0
IF NOT DEFINED APPDATA IF DEFINED USERPROFILE SET "APPDATA=%USERPROFILE%\AppData\Roaming"
IF NOT DEFINED LOCALAPPDATA IF DEFINED USERPROFILE SET "LOCALAPPDATA=%USERPROFILE%\AppData\Local"
IF NOT DEFINED HOMEDRIVE IF DEFINED USERPROFILE SET "HOMEDRIVE=%USERPROFILE:~0,2%"
IF NOT DEFINED HOMEPATH IF DEFINED USERPROFILE SET "HOMEPATH=%USERPROFILE:~2%"
IF NOT DEFINED SystemRoot SET "SystemRoot=C:\Windows"
IF NOT DEFINED ProgramFiles SET "ProgramFiles=C:\Program Files"

IF EXIST "%dp0%\node.exe" (
  SET "_prog=%dp0%\node.exe"
) ELSE (
  SET "_prog=node"
  SET PATHEXT=%PATHEXT:;.JS;=;%
)

endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%" "%dp0%\node_modules\@openai\codex\bin\codex.js" %*
'@

Ensure-FileContent -Path (Join-Path $npmBin "node.ps1") -Content $nodePs1 -Encoding UTF8
Ensure-FileContent -Path (Join-Path $npmBin "node.cmd") -Content $nodeCmd -Encoding ASCII
Ensure-FileContent -Path (Join-Path $npmBin "npm.ps1") -Content $npmPs1 -Encoding UTF8
Ensure-FileContent -Path (Join-Path $npmBin "npm.cmd") -Content $npmCmd -Encoding ASCII
Ensure-FileContent -Path (Join-Path $npmBin "npx.ps1") -Content $npxPs1 -Encoding UTF8
Ensure-FileContent -Path (Join-Path $npmBin "npx.cmd") -Content $npxCmd -Encoding ASCII
if (Test-Path $codexPs1Path) {
  Ensure-FileContent -Path $codexPs1Path -Content $codexPs1 -Encoding UTF8
}
if (Test-Path $codexCmdPath) {
  Ensure-FileContent -Path $codexCmdPath -Content $codexCmd -Encoding ASCII
}

Set-UserEnvVar -Name "APPDATA" -Value $appData
Set-UserEnvVar -Name "LOCALAPPDATA" -Value $localAppData
Set-UserEnvVar -Name "HOMEDRIVE" -Value $homeDrive
Set-UserEnvVar -Name "HOMEPATH" -Value $homePath

Write-Host "Done."
Write-Host "Open a new PowerShell/Codex terminal, or run: . `$PROFILE"
Write-Host "Expected checks:"
Write-Host "  node -e `"console.log('ok')`""
Write-Host "  npm --version"
Write-Host "  npx --version"
Write-Host "  codex --help"
