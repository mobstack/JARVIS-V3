# First half of the JARVIS installer: puts a private copy of Python (11 MB, from python.org) into the "runtime" folder.
# It does not touch any Python already on this PC and needs no administrator rights.
param([switch]$NoLaunch)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$root = Split-Path -Parent $PSScriptRoot
$runtime = Join-Path $root 'runtime'
$python = Join-Path $runtime 'python.exe'
$url = 'https://www.python.org/ftp/python/3.13.17/python-3.13.17-embeddable-amd64.zip'
$sha = '0ba1ee4bfcbdc3a559d27e2e9ce76d04a7839947a23f46375872c755c0d463b8'

Write-Host ''
Write-Host '  JARVIS setup' -ForegroundColor Cyan
Write-Host "  Folder: $root"
Write-Host ''
if (-not [Environment]::Is64BitOperatingSystem) { throw 'JARVIS needs 64-bit Windows.' }
if ([Environment]::OSVersion.Version.Build -lt 17134) { throw 'JARVIS needs Windows 10 version 1803 or newer.' }

if (-not (Test-Path $python)) {
  Write-Host '[runtime] Python 3.13.17 (www.python.org)'
  $zip = Join-Path $root 'python.zip'
  Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
  $got = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
  if ($got -ne $sha) { Remove-Item $zip; throw "The Python download does not match its published fingerprint ($got)." }
  $new = "$runtime.new"
  if (Test-Path $new) { Remove-Item $new -Recurse -Force }
  Expand-Archive -Path $zip -DestinationPath $new
  Remove-Item $zip
  $sig = Get-AuthenticodeSignature (Join-Path $new 'python.exe')
  if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Python Software Foundation') { throw 'python.exe is not signed by the Python Software Foundation.' }
  New-Item -ItemType Directory -Force -Path (Join-Path $new 'Lib\site-packages') | Out-Null
  Set-Content -Path (Join-Path $new 'python313._pth') -Encoding ascii -Value "python313.zip`r`n.`r`nLib\site-packages`r`n..\app"
  if (Test-Path $runtime) { Remove-Item $runtime -Recurse -Force }
  Rename-Item $new 'runtime'
}
$extra = @(); if ($NoLaunch) { $extra += '--no-launch' }
& $python (Join-Path $PSScriptRoot 'install.py') @extra
exit $LASTEXITCODE
