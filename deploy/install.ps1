# For Windows, the same as install.sh: gets the newest Job Finder into your user folder and opens it. Your data folder in there is never touched.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads many times slower
$app = "$HOME\personal-job-search"
$page = 'http://127.0.0.1:8770'

try { $running = (Invoke-WebRequest $page -UseBasicParsing).Content -match 'Job Finder' } catch { $running = $false }
if ($running) {
  "Job Finder is already running. Open $page"
  return
}
if (Test-Path "$app\.git") {
  "$app is a git clone. It is not updated here: use git pull."
} elseif ((Test-Path $app) -and -not (Test-Path "$app\boards.mjs")) {
  throw "$app is already there and is not Job Finder. Rename it, then try again."
} else {
  'Getting the newest Job Finder'
  $code = "$env:TEMP\personal-job-search.tar.gz"
  Invoke-WebRequest https://github.com/Varun1722/personal-job-search/archive/refs/heads/main.tar.gz -OutFile $code -UseBasicParsing
  New-Item $app -ItemType Directory -Force | Out-Null
  & "$env:SystemRoot\System32\tar.exe" -xzf $code -C $app --strip-components 1
  if ($LASTEXITCODE) { throw 'The download could not be unpacked. Try again.' }
  Remove-Item $code
}
Set-Location $app
$uv = 'uv'
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  $uv = "$app\.uv\bin\uv.exe"
  $env:UV_PYTHON_INSTALL_DIR = "$app\.uv\python"  # so that deleting this folder removes everything
  $env:UV_CACHE_DIR = "$app\.uv\cache"
  if (-not (Test-Path $uv)) {
    $env:UV_UNMANAGED_INSTALL = "$app\.uv\bin"
    Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
  }
}
if (-not (Test-Path .venv)) { 'Installing what it needs. This takes a minute or two, only the first time.' }
& $uv run --frozen --quiet app.py
