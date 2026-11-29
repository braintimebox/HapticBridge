param(
    [ValidateSet("backup","restore","list")] [string]$Action = "backup",
    [string]$BridgeRoot = "D:\Tools\_bb-pad-bridge-portable"
)
$BridgeRoot = [IO.Path]::GetFullPath($BridgeRoot)
$BackupDir = Join-Path $BridgeRoot "backups"
if (-not (Test-Path $BackupDir)) { New-Item -ItemType Directory -Path $BackupDir | Out-Null }
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"

switch ($Action) {
    "backup" {
        $dest = Join-Path $BackupDir "hapticbridge_$stamp"
        New-Item -ItemType Directory -Path $dest | Out-Null
        foreach ($f in @("feeder_multi.py","vigem_ctypes.py","settings.json","install_all.ps1")) {
            $p = Join-Path $BridgeRoot $f
            if (Test-Path $p) { Copy-Item $p $dest -Force }
        }
        Copy-Item (Join-Path $BridgeRoot "Start bridge.cmd") $dest -Force -ErrorAction SilentlyContinue
        Copy-Item (Join-Path $BridgeRoot "Stop bridge.cmd") $dest -Force -ErrorAction SilentlyContinue
        schtasks /Query /TN "HapticBridge" /XML 2>$null | Set-Content (Join-Path $dest "task.xml") -Encoding Unicode
        pnputil /enum-drivers | Out-File (Join-Path $dest "drivers.txt")
        Write-Host "Backup: $dest" -ForegroundColor Green
    }
    "list" {
        Get-ChildItem $BackupDir -Directory | Sort-Object LastWriteTime -Descending |
            ForEach-Object { "{0}  {1}" -f $_.Name, $_.LastWriteTime }
    }
    "restore" {
        $all = Get-ChildItem $BackupDir -Directory | Sort-Object LastWriteTime -Descending
        if (-not $all) { Write-Host "No backups" -ForegroundColor Yellow; exit 1 }
        $all | ForEach-Object -Begin { $i = 0 } -Process { "[$i] $($_.Name)"; $i++ }
        $pick = Read-Host "Number (Enter = latest)"
        if ($pick -notmatch '^\d+$') { $pick = 0 }
        $src = $all[[int]$pick].FullName
        Copy-Item (Join-Path $src "*") $BridgeRoot -Force
        Write-Host "Restored from $src" -ForegroundColor Green
    }
}
