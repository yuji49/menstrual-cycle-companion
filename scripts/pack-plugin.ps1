# Pack plugin zip for AstrBot WebUI upload
# Run: powershell -ExecutionPolicy Bypass -File scripts\pack-plugin.ps1

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$PyScript = Join-Path $PSScriptRoot "pack-plugin.py"

$Python = $null
foreach ($cmd in @("python", "python3", "py")) {
    $exe = Get-Command $cmd -ErrorAction SilentlyContinue
    if (-not $exe) { continue }
    & $exe.Source -c "import sys" 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
        $Python = $exe.Source
        break
    }
}

if ($Python) {
    & $Python $PyScript
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    exit 0
}

# Fallback without Python: build zip with root folder entry first (forward slashes).
Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$Dist = Join-Path $Root "dist"
$StageName = "menstrual_cycle_companion"
$Stage = Join-Path $Dist $StageName
$ZipPath = Join-Path $Dist "$StageName.zip"
$Include = @("main.py", "metadata.yaml", "_conf_schema.json", "requirements.txt", "README.md", "docs", "mcc", "pages")

if (Test-Path $Dist) { Remove-Item $Dist -Recurse -Force }
New-Item -ItemType Directory -Path $Stage | Out-Null
foreach ($item in $Include) {
    $src = Join-Path $Root $item
    if (-not (Test-Path $src)) { Write-Error "Missing required path: $item" }
    Copy-Item $src (Join-Path $Stage $item) -Recurse -Force
}

$mccMain = Join-Path $Stage "mcc\middleware.py"
$middlewareText = Get-Content $mccMain -Raw -Encoding UTF8
foreach ($snippet in @("sync_config_entries", "period_start_on", "apply_period_entry", "config_sync")) {
    if ($middlewareText -notmatch [regex]::Escape($snippet)) {
        Write-Error "Pack verify failed: mcc/middleware.py missing '$snippet'"
    }
}

if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
$zip = [System.IO.Compression.ZipFile]::Open($ZipPath, [System.IO.Compression.ZipArchiveMode]::Create)
try {
    $null = $zip.CreateEntry("$StageName/")
    Get-ChildItem -Path $Stage -Recurse -File | ForEach-Object {
        $rel = $_.FullName.Substring($Stage.Length + 1).Replace("\", "/")
        $entryName = "$StageName/$rel"
        [System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $_.FullName, $entryName) | Out-Null
    }
}
finally {
    $zip.Dispose()
}

Write-Host ""
Write-Host "Packed: $ZipPath"
Write-Host "Zip layout:"
Write-Host "  $StageName/"
Write-Host "  $StageName/main.py"
Write-Host "  $StageName/mcc/..."
Write-Host ""
