# Windows -> private Linux ARM64 lab only. Default: strictly local checks, no SSH.
[CmdletBinding()]
param(
    [string]$Target,
    [string]$Bundle = (Join-Path $PSScriptRoot '..\..\ROCO_K706_Development\Local\bundle-macos'),
    [switch]$Send
)
$ErrorActionPreference = 'Stop'
$Tree = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$Bundle = (Resolve-Path -LiteralPath $Bundle).Path
$Commit = git -C $Tree rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $Commit -notmatch '^[0-9a-f]{40}$') { throw 'Missing Git commit' }
if ((git -C $Tree branch --show-current) -ne 'experimental/cm3588-kvm-gicv3') { throw 'Wrong branch' }
python -B (Join-Path $Tree 'Scripts\cm3588.py') verify --bundle $Bundle
if ($LASTEXITCODE -ne 0) { throw 'Local bundle verification failed' }
$Local = Join-Path $Bundle 'Local'
$Manifest = Join-Path $Bundle 'k706-bundle.json'
$Files = @(Get-ChildItem -LiteralPath $Local -Force -Recurse)
if (($Files | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }) -or
    @($Files | Where-Object { -not $_.PSIsContainer }).Count -ne 20) {
    throw 'Unexpected private bundle contents. Use only the approved 20 files (firmware-digests.json included) plus manifest.'
}
Write-Host "Verified locally for commit $Commit. Contains proprietary firmware."
if (-not $Send) {
    Write-Host 'No network operation: specify -Target user@host and -Send for the private lab only.'
    return
}
if ($Target -notmatch '^[A-Za-z_][a-zA-Z0-9_-]*@[A-Za-z0-9][A-Za-z0-9.-]*$') { throw 'Expected user@host' }
$Dst = '/mnt/nvme/k706-gicv3'
$Check = "set -eu; mountpoint -q /mnt/nvme; cd $Dst; test `"`$(pwd -P)`" = $Dst; " +
    "test `"`$(git rev-parse HEAD)`" = $Commit; test `"`$(git branch --show-current)`" = experimental/cm3588-kvm-gicv3; " +
    "test ! -e Local && test ! -L Local && test ! -e k706-bundle.json && test ! -L k706-bundle.json || exit 1; " +
    "test `"`$(df -Pk . | tail -1 | tr -s ' ' | cut -d' ' -f4)`" -gt 23068672; test ! -e .incoming-k706; umask 077; mkdir .incoming-k706"
ssh $Target $Check
if ($LASTEXITCODE -ne 0) { throw 'Destination must be an empty private checkout at the same commit on the mounted NVMe' }
scp -r $Manifest $Local "${Target}:$Dst/.incoming-k706/"
if ($LASTEXITCODE -ne 0) { throw 'Transfer failed: preserve .incoming-k706 for inspection' }
$Finish = "set -eu; cd $Dst; python3 -B Scripts/cm3588.py verify --bundle .incoming-k706; " +
    'test ! -e Local; test ! -e k706-bundle.json; mv -T .incoming-k706/Local Local; ' +
    'mv -T .incoming-k706/k706-bundle.json k706-bundle.json; rmdir .incoming-k706'
ssh $Target $Finish
if ($LASTEXITCODE -ne 0) { throw 'Remote verification or staging failed. Do not launch.' }
Write-Host 'Disk-only transfer complete. No VM launched.'
