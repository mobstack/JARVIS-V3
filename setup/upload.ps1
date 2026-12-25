# Puts JARVIS's source code on GitHub. Run "Upload to GitHub.bat"; run it again later to upload changes.
# Private data and downloads stay on this PC: see .gitignore. Nothing is uploaded if any of it were included.
param([string]$Address = '')
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path -Parent $PSScriptRoot)

function Run-Git {
  & git @args
  if ($LASTEXITCODE -ne 0) { throw "Git stopped at: git $($args[0]). The reason is above." }
}

if (-not (Get-Command git -ErrorAction SilentlyContinue)) { throw 'Git was not found. Install it from https://git-scm.com and try again.' }
if (-not (Test-Path '.gitignore')) { throw 'The .gitignore file is missing, so private files could be uploaded. Nothing was done.' }
if (-not (Test-Path '.git')) { Run-Git init }

if (-not (git config user.name)) { Run-Git config user.name (Read-Host 'Your name, visible in the repo') }
if (-not (git config user.email)) { Run-Git config user.email (Read-Host 'Your email, visible in the repo (GitHub offers a private noreply address)') }

$known = @(git remote) -contains 'origin'
if (-not $known) {
  while (-not $Address) {
    $typed = (Read-Host 'Paste the address of your GitHub repo and press Enter').Trim()
    if ($typed -match '^https://github\.com/[\w.-]+/[\w.-]+/?$') { $Address = $typed.TrimEnd('/') }
    else { Write-Host 'It should look like https://github.com/your-name/your-repo.git' -ForegroundColor Yellow }
  }
  Run-Git remote add origin $Address
}

Run-Git add .
$private = @(git ls-files -- data runtime models engines downloads)
if ($private.Count -gt 0) { throw "Private or downloaded files would be uploaded, so nothing was sent: $($private[0])" }
if (git status --porcelain) { Run-Git commit --quiet -m 'JARVIS v3' }
Run-Git branch -M main
Write-Host ''
Write-Host "Uploading to $(git remote get-url origin)" -ForegroundColor Cyan
Write-Host 'If a GitHub window opens, sign in there.'
& git push -u origin main
if ($LASTEXITCODE -ne 0) {
  & git remote remove origin
  throw 'The upload did not go through. The reason is above. Run this again to retry; it will ask for the address again.'
}
Write-Host ''
Write-Host 'Done. Your code is on GitHub.' -ForegroundColor Green
