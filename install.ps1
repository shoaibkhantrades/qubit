# Qubit installer for Windows PowerShell. Safe to re-run (idempotent).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Say($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Die($m) { Write-Host "ERROR: $m" -ForegroundColor Red; exit 1 }
function Run($what) {
  # Native commands do not throw on failure in PowerShell: check the exit code ourselves.
  $exe = $args[0]; $rest = $args[1..($args.Length - 1)]
  & $exe @rest
  if ($LASTEXITCODE -ne 0) { Die $what }
}

$env:Path = "$env:USERPROFILE\.local\bin;$env:USERPROFILE\.cargo\bin;$env:Path"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
  Say "Installing uv (user-level, official installer from astral.sh)"
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
  $env:Path = "$env:USERPROFILE\.local\bin;$env:USERPROFILE\.cargo\bin;$env:Path"
  if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Die "uv was installed but is not on PATH. Open a NEW PowerShell window and re-run: .\install.ps1"
  }
}
Say ("uv " + ((uv --version) -replace "^uv ", ""))

Say "Installing Python 3.12 and dependencies (uv sync)"
Run "uv sync failed (network? disk space?). Fix the error above and re-run." uv sync --locked

Say "Downloading frontend libraries (npm registry, sha512-verified)"
Run "Frontend library download failed. Check your internet connection/proxy and re-run." uv run python -m qubit assets

Say "Running checks"
Run "qubit doctor reported problems (see above)." uv run python -m qubit doctor

if (-not $env:QUBIT_BOOTSTRAP) { Say "Done. Start Qubit by double-clicking start.bat" }
