param([string]$AppDir)
if ($AppDir) { $env:APIS_APP_ROOT = $AppDir }
. "$PSScriptRoot\common.ps1"
exit (Invoke-App "pocket_sync" @("pocket-sync"))
