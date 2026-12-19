<#
.SYNOPSIS
    ROCO K706 NEXT - demo interattiva A10_EMU (banco di prova, non il prodotto finale).

.DESCRIPTION
    Riprende, in una finestra QEMU a 1280x720, lo stato salvato quando Android 10 originale mostrava il
    launcher QF (configurazione A10_EMU: binari originali con gli adattamenti documentati in
    Documentation/A10_EMU.md). Il firmware originale della MCU QF05 gira nell'emulatore Unicorn.

    Comandi:
      start    verifica lo stato salvato (SHA-256), avvia la MCU emulata e QEMU, riprende la demo
      stop     chiude la demo (come chiudere la finestra)
      restore  chiude la demo e riparte dallo stato salvato: le modifiche della sessione si perdono
      status   stato della sessione in corso
      list     stati salvati disponibili

    Mouse: clic sinistro = tocco, trascinamento = scorrimento, clic destro = Indietro.
    Tastiera (finestra attiva): Esc = Indietro, F1 = Home, F2 = app recenti, PagSu/PagGiu = volume.
    Ctrl+Alt+G rilascia il mouse se la finestra lo ha catturato.

    Requisiti: Python 3.11 (launcher "py") e i file locali sotto Local\ (non sono nel repository).
    Avvio senza cambiare la execution policy di Windows:
      powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 start
    Nessuna operazione riguarda l'autoradio fisica.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 start

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 restore
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet('start', 'stop', 'restore', 'status', 'list')]
    [string]$Command = 'start',

    [Parameter(Position = 1)]
    [string]$Name = ''
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$demo = Join-Path $root 'Emulation\demo.py'
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    throw 'Launcher Python "py" non trovato: installare Python 3.11 per Windows.'
}

$arguments = @('-3.11', '-B', $demo, $Command)
if ($Name -and ($Command -eq 'start' -or $Command -eq 'restore')) {
    $arguments += $Name
}

$watch = [Diagnostics.Stopwatch]::StartNew()
& py @arguments
$code = $LASTEXITCODE
$watch.Stop()

if ($Command -eq 'start' -or $Command -eq 'restore') {
    if ($code -eq 0) {
        Write-Host ('Demo pronta in {0:N1} s (dal comando alla finestra utilizzabile).' -f $watch.Elapsed.TotalSeconds)
        Write-Host 'Per chiudere: chiudere la finestra oppure  powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 stop'
        Write-Host 'Per ripartire dallo stato salvato:  powershell -ExecutionPolicy Bypass -File .\Scripts\k706-demo.ps1 restore'
    }
    else {
        Write-Host 'Avvio non riuscito: vedere Local\k706-qemu\demo\session\serve.log e qemu.log'
    }
}
exit $code
