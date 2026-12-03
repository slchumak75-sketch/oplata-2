# Run only in an isolated Windows CI runner; never touch real user data.
$ErrorActionPreference = 'Stop'
$linkPath = $null
$createdLink = $false
try {
$setup = (Get-ChildItem '.\installer\*.exe' | Select-Object -First 1).FullName
if (-not $setup) { throw 'Installer not found' }
$root = Join-Path $env:RUNNER_TEMP 'oplata-shortcut-safety'
$app = Join-Path $root 'app'
New-Item -ItemType Directory -Path $app -Force | Out-Null
$bat = Join-Path $app 'Start-With-Google-Drive.bat'
$sentinel = '@echo off' + "`r`n" + 'rem custom local drive configuration' + "`r`n"
[IO.File]::WriteAllText($bat, $sentinel)
$desktop = [Environment]::GetFolderPath('DesktopDirectory')
if (-not $desktop) { throw 'Windows did not return a desktop directory' }
New-Item -ItemType Directory -Path $desktop -Force | Out-Null
# Use the actual Cyrillic Windows filename independent of the runner code page.
$shortcutName = -join ([char[]](0x041e,0x043f,0x043b,0x0430,0x0442,0x044b))
$linkPath = Join-Path $desktop ($shortcutName + '.lnk')
if (Test-Path -LiteralPath $linkPath) { throw 'CI desktop is not isolated; refusing to overwrite a shortcut' }
# A sentinel file tests overwrite behaviour without relying on WScript's
# shortcut creation, which is unavailable on some CI images.
[IO.File]::WriteAllText($linkPath, 'existing shortcut sentinel')
$createdLink = $true
$before = (Get-FileHash -LiteralPath $linkPath -Algorithm SHA256).Hash
  $p = Start-Process -FilePath $setup -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/RESTARTOPLATA', '/RESTARTAPPLICATIONS', "/DIR=$app", '/TASKS=desktopicon') -Wait -PassThru
  if ($p.ExitCode -ne 0) { throw "Setup failed: $($p.ExitCode)" }
  if (-not (Test-Path (Join-Path $app 'Oplata.exe'))) { throw 'Application was not installed' }
  if ([IO.File]::ReadAllText($bat) -ne $sentinel) { throw 'Existing custom launcher was changed' }
  if ((Get-FileHash -LiteralPath $linkPath -Algorithm SHA256).Hash -ne $before) { throw 'Desktop shortcut was changed' }
  if (Get-Process -Name 'Oplata' -ErrorAction SilentlyContinue) { throw 'Installer unexpectedly restarted Oplata' }
  Write-Host 'Installer preserves existing shortcut and custom BAT, and does not auto-restart.'
} catch {
  Write-Output "::error::Installer shortcut test: $($_.Exception.Message)"
  throw
} finally {
  if ($createdLink -and $linkPath) { Remove-Item -LiteralPath $linkPath -Force -ErrorAction SilentlyContinue }
}
