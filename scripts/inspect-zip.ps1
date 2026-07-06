Add-Type -AssemblyName System.IO.Compression.FileSystem
$zipPath = Join-Path $PSScriptRoot "..\dist\menstrual_cycle_companion.zip"
$z = [IO.Compression.ZipFile]::OpenRead($zipPath)
Write-Host "FIRST ENTRY:" $z.Entries[0].FullName
if ($z.Entries[0].FullName -ne "menstrual_cycle_companion/") {
    Write-Error "Bad zip: first entry must be menstrual_cycle_companion/"
}
Write-Host "ALL ENTRIES:"
$z.Entries | ForEach-Object { $_.FullName }
$z.Dispose()
