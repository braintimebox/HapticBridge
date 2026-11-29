<#
.SYNOPSIS
    Backup/restore Pad Bridge settings
#>

param(
    [string]$BridgeRoot = "D:\Tools\_bb-pad-bridge-portable",
    [ValidateSet("backup","restore","list")]
    [string]$Action = "backup"
)

# Force absolute path - explicit full path
$BridgeRoot = "D:\Tools\_bb-pad-bridge-portable"
$BackupDir = Join-Path $BridgeRoot "backups"
if (-not (Test-Path $BackupDir)) { New-Item -ItemType Directory -Path $BackupDir | Out-Null }

$FilesToBackup = @("settings.json", "feeder_multi.py", "feeder.log", "*.xml")

switch ($Action) {
    "backup" {
        $stamp = Get-Date -Format "yyyyMMdd_HHmmss"
        $dest = Join-Path $BackupDir "padbridge_$stamp"
        New-Item -ItemType Directory -Path $dest | Out-Null
        
        foreach ($pattern in $FilesToBackup) {
            Get-ChildItem -Path $BridgeRoot -Filter $pattern -ErrorAction SilentlyContinue |
                Copy-Item -Destination $dest -Force
        }
        
        $taskXml = Join-Path $dest "PadBridge_task.xml"
        schtasks /Query /TN "PadBridge" /XML /V 2>$null | Set-Content -Path $taskXml -Encoding Unicode
        
        Write-Host "Backup created: $dest" -ForegroundColor Green
    }
    
    "restore" {
        $backups = Get-ChildItem -Path $BackupDir -Directory | Sort-Object LastWriteTime -Descending
        if (-not $backups) { Write-Warning "No backups found"; exit 1 }
        
        Write-Host "Available backups:" -ForegroundColor Cyan
        for ($i=0; $i -lt $backups.Count; $i++) {
            Write-Host "  [$i] $($backups[$i].Name)  ($($backups[$i].LastWriteTime))"
        }
        $choice = Read-Host "Backup number to restore (0 = latest)"
        if ($choice -notmatch '^\d+$') { $choice = 0 }
        $selected = $backups[[int]$choice]
        
        Write-Host "Restoring from $($selected.Name)..." -ForegroundColor Yellow
        Copy-Item -Path (Join-Path $selected.FullName "*") -Destination $BridgeRoot -Force -Recurse
        
        $taskXml = Join-Path $selected.FullName "PadBridge_task.xml"
        if (Test-Path $taskXml) {
            schtasks /Create /TN "PadBridge" /XML $taskXml /F | Out-Null
            Write-Host "PadBridge task restored" -ForegroundColor Green
        }
        
        Write-Host "Done. Restart bridge." -ForegroundColor Green
    }
    
    "list" {
        $backups = Get-ChildItem -Path $BackupDir -Directory | Sort-Object LastWriteTime -Descending
        if (-not $backups) { Write-Host "No backups" -ForegroundColor Gray; exit }
        $backups | ForEach-Object { 
            Write-Host "$($_.Name)  $($_.LastWriteTime)  $((Get-ChildItem $_.FullName | Measure-Object -Sum Length).Sum / 1KB) KB" 
        }
    }
}
