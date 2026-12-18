# checkpoint.ps1 -- copy the toolkit (code only, no show content) from this radioplay folder into the BLML repo,
# commit, push.  Run from the radioplay folder:
#     powershell -ExecutionPolicy Bypass -File checkpoint.ps1 "what changed"
# With no message it uses the date. -NoPush commits without pushing.
param(
    [string]$Message = "",
    [string]$Repo = "D:\github\BLML",
    [switch]$NoPush
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not (Test-Path (Join-Path $Repo ".git"))) { throw "no git repo at $Repo" }

# Code goes to the repo. Show content (scripts, voices.yaml with voice ids, shots.yaml, refs, takes, builds) does NOT.
$files = @("*.py", "README.md", "SYNTAX.md", "requirements.txt", "sync.ps1", "selftest.py", "checkpoint.ps1")
foreach ($pat in $files) {
    Get-ChildItem -Path $here -Filter $pat -File -ErrorAction SilentlyContinue | ForEach-Object {
        Copy-Item $_.FullName (Join-Path $Repo $_.Name) -Force
    }
}
New-Item -ItemType Directory -Path (Join-Path $Repo "rp") -Force | Out-Null
Get-ChildItem -Path (Join-Path $here "rp") -Filter "*.py" -File | ForEach-Object {
    Copy-Item $_.FullName (Join-Path $Repo "rp\$($_.Name)") -Force
}
# the editor extension, if present
if (Test-Path (Join-Path $here "vscode-blml")) {
    Copy-Item (Join-Path $here "vscode-blml") (Join-Path $Repo "vscode-blml") -Recurse -Force
}

Push-Location $Repo
try {
    git add -A
    $status = git status --porcelain
    if (-not $status) { Write-Host "nothing to commit"; exit 0 }
    if (-not $Message) { $Message = "checkpoint " + (Get-Date -Format "yyyy-MM-dd HH:mm") }
    git commit -m $Message
    if (-not $NoPush) { git push }
    git log --oneline -1
} finally { Pop-Location }
