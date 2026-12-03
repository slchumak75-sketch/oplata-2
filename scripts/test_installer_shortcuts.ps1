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
$linkPath = Join-Path $desktop 'Оплаты.lnk'
if (Test-Path -LiteralPath $linkPath) { throw 'CI desktop is not isolated; refusing to overwrite a shortcut' }
$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($linkPath)
$link.TargetPath = $bat
$link.WorkingDirectory = $app
$link.Save()
$createdLink = $true
$before = (Get-FileHash -LiteralPath $linkPath -Algorithm SHA256).Hash
  $p = Start-Process -FilePath $setup -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/RESTARTOPLATA', '/RESTARTAPPLICATIONS', "/DIR=$app", '/TASKS=desktopicon') -Wait -PassThru
  if ($p.ExitCode -ne 0) { throw "Setup failed: $($p.ExitCode)" }
  if (-not (Test-Path (Join-Path $app 'Oplata.exe'))) { throw 'Application was not installed' }
  if ([IO.File]::ReadAllText($bat) -ne $sentinel) { throw 'Existing custom launcher was changed' }
  if ((Get-FileHash -LiteralPath $linkPath -Algorithm SHA256).Hash -ne $before) { throw 'Desktop shortcut was changed' }
  $after = $shell.CreateShortcut($linkPath)
  if ($after.TargetPath -ne $bat) { throw 'Desktop shortcut no longer launches the shared database' }
  if (Get-Process -Name 'Oplata' -ErrorAction SilentlyContinue) { throw 'Installer unexpectedly restarted Oplata' }
  Write-Host 'Installer preserves existing shortcut and custom BAT, and does not auto-restart.'
} catch {
  Write-Output "::error::Installer shortcut test: $($_.Exception.Message)"
  throw
} finally {
  if ($createdLink -and $linkPath) { Remove-Item -LiteralPath $linkPath -Force -ErrorAction SilentlyContinue }
}
