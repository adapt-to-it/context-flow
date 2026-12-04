# Windows (non provato): avvia il proxy all'accesso dell'utente con un'attività pianificata, it.contextflow.passante,
# sulla porta 47821. Stessi file del Mac sotto %USERPROFILE%\.claude\context-flow (log, ca, fold, fold.json).
# Il binario: passante.exe accanto allo script (pacchetto di una release), altrimenti lo compila con cargo.
# Se dopo l'avvio il proxy non risponde, rimette la versione di prima.
# Togliere:  Unregister-ScheduledTask -TaskName it.contextflow.passante -Confirm:$false
# Uso: powershell -ExecutionPolicy Bypass -File installa-windows.ps1 [fold|ombra]
param([ValidateSet('fold', 'ombra')][string]$Modulo = 'fold')
$ErrorActionPreference = 'Stop'
$R = $PSScriptRoot
$D = Join-Path $env:USERPROFILE '.claude\context-flow'
$Nome = 'it.contextflow.passante'
$Bin = Join-Path $D 'passante-rs.exe'

function Sano {
    for ($i = 0; $i -lt 20; $i++) {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 'http://127.0.0.1:47821/context-flow/salute'
            if ($r.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    return $false
}
function Ferma {
    Stop-ScheduledTask -TaskName $Nome -ErrorAction SilentlyContinue
    Get-Process -Name 'passante-rs' -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep -Milliseconds 500
}
function Avvia {
    $azione = New-ScheduledTaskAction -Execute $Bin -Argument "47821 `"$D\log`" `"$D\ca`" $Modulo" -WorkingDirectory $D
    $quando = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $regole = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $Nome -Action $azione -Trigger $quando -Settings $regole -Force | Out-Null
    Start-ScheduledTask -TaskName $Nome
}

if (-not ((Test-Path "$D\ca\ca.pem") -and (Test-Path "$D\ca\leaf.pem"))) {
    throw 'manca la CA: prima sh crea-certificati.sh (per esempio da Git Bash)'
}
$Nuovo = Join-Path $R 'passante.exe'
if (-not (Test-Path $Nuovo)) {
    cargo build --release --quiet --manifest-path (Join-Path $R 'Cargo.toml') --bin passante
    if ($LASTEXITCODE -ne 0) { exit 1 }
    $Nuovo = Join-Path $R 'target\release\passante.exe'
}
New-Item -ItemType Directory -Force -Path "$D\log" | Out-Null
Ferma
if (Test-Path $Bin) { Copy-Item -Force $Bin "$Bin.prec" }
Copy-Item -Force $Nuovo $Bin
Avvia
if (Sano) { Write-Output "installato con $Modulo"; exit 0 }
Ferma
if (Test-Path "$Bin.prec") {
    Copy-Item -Force "$Bin.prec" $Bin
    Avvia
    if (Sano) { Write-Output 'NON installato: rimessa la versione di prima' } else { Write-Output 'GUASTO: il proxy non risponde nemmeno con la versione di prima' }
} else {
    Unregister-ScheduledTask -TaskName $Nome -Confirm:$false
    Write-Output 'NON installato: il proxy non risponde'
}
exit 1
