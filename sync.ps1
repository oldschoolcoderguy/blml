# sync.ps1 - copy the toolkit CODE from this repo into a project's radioplay folder.
# Never touches the project's yaml, scripts, takes, images or sounds. Run from the repo folder:
#     .\sync.ps1 C:\Users\biz\Dropbox\SMS-Shared\BrentLowell\radioplay
param([Parameter(Mandatory=$true)][string]$Target)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path (Join-Path $Target 'voices.yaml'))) { throw "$Target doesn't look like a radioplay folder (no voices.yaml)" }
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$n = 0
foreach ($f in Get-ChildItem (Join-Path $here '*.py')) { Copy-Item $f.FullName (Join-Path $Target $f.Name) -Force; $n++ }
New-Item -ItemType Directory -Force (Join-Path $Target 'rp') | Out-Null
foreach ($f in Get-ChildItem (Join-Path $here 'rp\*.py')) { Copy-Item $f.FullName (Join-Path $Target "rp\$($f.Name)") -Force; $n++ }
Copy-Item (Join-Path $here 'README.md') (Join-Path $Target 'README.md') -Force
Write-Host "copied $n code files + README.md -> $Target (yaml/scripts/media untouched)"
