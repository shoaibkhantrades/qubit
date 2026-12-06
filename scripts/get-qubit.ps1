# Qubit bootstrap for Windows PowerShell 5.1 and 7: installs ONE release into the current folder. No git, no admin rights.
#   irm https://github.com/shoaibkhantrades/qubit/releases/latest/download/get-qubit.ps1 | iex
# `irm | iex` cannot take arguments, so set one of these first:  $env:QUBIT_DIR = "lab"  (install into .\lab)
#   $env:QUBIT_HERE = "1"  (use this folder even if it is not empty). Or:  & ([scriptblock]::Create((irm <url>))) -Dir lab
# Env: QUBIT_VERSION (needed only for an unbaked copy), QUBIT_BASE_URL (release download base, tests), QUBIT_SKIP_SETUP=1 (extract only).
# Inside an existing Qubit folder it UPDATES: workspace\ (except examples\), data\, sweeps\, .qubit\ and .venv\ are never touched;
# every replaced file is first copied to .qubit\backup-<time>\.
param([switch]$Here, [string]$Dir)

$Baked = "__VERSION__"

function Get-Qubit {
  param([bool]$Here, [string]$Dir)
  $ErrorActionPreference = "Stop"
  $ProgressPreference = "SilentlyContinue"  # the progress bar makes Windows PowerShell 5.1 downloads very slow
  try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}
  try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}
  function Say($m) { Write-Host "==> $m" -ForegroundColor Cyan }
  function Fetch($u, $o) { try { Invoke-WebRequest -UseBasicParsing -Uri $u -OutFile $o } catch { throw "Download failed: $u ($($_.Exception.Message))" } }
  function IsQubit($d) { (Test-Path -LiteralPath (Join-Path $d "pyproject.toml")) -and (Select-String -LiteralPath (Join-Path $d "pyproject.toml") -Pattern '^name = "qubit"' -Quiet) }
  function Ver($d) { [regex]::Match((Get-Content -Raw -LiteralPath (Join-Path $d "pyproject.toml")), '(?m)^version\s*=\s*"([^"]+)"').Groups[1].Value }
  function NonEmpty($d) { [bool](Get-ChildItem -LiteralPath $d -Force | Where-Object { -not $_.Name.StartsWith(".") } | Select-Object -First 1) }

  $Ver = if ($env:QUBIT_VERSION) { $env:QUBIT_VERSION } else { $Baked }
  $Ver = $Ver -replace '^v', ''
  if ($Ver -notmatch '^\d+\.\d+\.\d+(-[A-Za-z0-9.]+)?$') { throw "No valid version (got '$Ver'). Use the get-qubit.ps1 from a release page, or set `$env:QUBIT_VERSION = 'X.Y.Z'." }
  $Base = if ($env:QUBIT_BASE_URL) { $env:QUBIT_BASE_URL.TrimEnd("/") } else { "https://github.com/shoaibkhantrades/qubit/releases/download" }
  if ($Base -notmatch '^(https://|http://(127\.0\.0\.1|localhost)([:/]|$))') { throw "QUBIT_BASE_URL must start with https://" }
  if (-not $Dir -and $env:QUBIT_DIR) { $Dir = $env:QUBIT_DIR }
  if ($env:QUBIT_HERE) { $Here = $true }

  $Tmp = Join-Path ([IO.Path]::GetTempPath()) ("qg" + [Guid]::NewGuid().ToString("N").Substring(0, 8))
  $newdir = $null
  try {
    New-Item -ItemType Directory -Path $Tmp | Out-Null
    $name = "qubit-$Ver.zip"; $url = "$Base/v$Ver"; $zip = Join-Path $Tmp $name; $sums = Join-Path $Tmp "SHA256SUMS"
    Say "Downloading Qubit $Ver"
    Fetch "$url/$name" $zip
    Fetch "$url/SHA256SUMS" $sums
    $want = $null
    foreach ($l in (Get-Content -LiteralPath $sums)) {
      $p = $l.Trim() -split '\s+', 2
      if ($p.Count -eq 2 -and $p[1].TrimStart("*") -eq $name) { $want = $p[0].ToLower(); break }
    }
    if (-not $want) { throw "$name is not listed in SHA256SUMS. Nothing was installed." }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLower() -ne $want) { throw "SHA-256 mismatch for $name. The download is corrupt or was changed. Nothing was installed." }
    Say "SHA-256 verified"

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $z = [IO.Compression.ZipFile]::OpenRead($zip)
    try { $names = @($z.Entries | ForEach-Object { $_.FullName }) } finally { $z.Dispose() }
    foreach ($n in $names) {  # zip-slip guard: absolute paths, drive letters, backslashes and '..' members are refused before extracting
      if ($n -match '^(/|\\)|^[A-Za-z]:|\\|(^|/)\.\.(/|$)') { throw "Unsafe path in archive: $n. Nothing was installed." }
    }
    $stage = Join-Path $Tmp "s"
    Expand-Archive -LiteralPath $zip -DestinationPath $stage -Force
    $root = $stage
    if (@($names | Where-Object { -not $_.StartsWith("qubit-$Ver/") }).Count -eq 0) { $root = Join-Path $stage "qubit-$Ver" }
    if (-not (IsQubit $root)) { throw "The archive is not a Qubit release. Nothing was installed." }
    if ((Ver $root) -ne ($Ver -replace '-.*$', '')) { throw "Archive version $(Ver $root) does not match $Ver. Nothing was installed." }
    $files = @(Get-ChildItem -LiteralPath $root -Recurse -File -Force | ForEach-Object { $_.FullName.Substring($root.Length + 1) -replace '\\', '/' })

    $cwd = (Get-Location).ProviderPath
    $T = if ($Dir) { $Dir } elseif ($Here -or (IsQubit $cwd) -or -not (NonEmpty $cwd)) { $cwd } else { "qubit-$Ver" }
    if (-not [IO.Path]::IsPathRooted($T)) { $T = Join-Path $cwd $T }
    $T = [IO.Path]::GetFullPath($T).TrimEnd("\", "/")
    if ([IO.Path]::DirectorySeparatorChar -eq "\") {
      $longest = ($names | Measure-Object -Property Length -Maximum).Maximum
      if ($T.Length + $longest + 1 -gt 255) { throw "The folder path is too long for Windows ($T). Use a shorter one, for example: `$env:QUBIT_DIR = 'C:\qubit'" }
    }
    if (-not (Test-Path -LiteralPath $T)) { New-Item -ItemType Directory -Path $T | Out-Null; $newdir = $T }

    $update = IsQubit $T
    $n = 0; $bak = Join-Path $T (".qubit\backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
    if ($update) { Say "Updating Qubit $(Ver $T) -> $Ver in $T" }
    else {
      $clash = @($files | Where-Object { Test-Path -LiteralPath (Join-Path $T $_) })
      if ($clash.Count -gt 0) { $clash | Select-Object -First 5 | ForEach-Object { Write-Host "  already exists: $T\$_" }; throw "$($clash.Count) file(s) in '$T' would be overwritten. Nothing was installed. Use an empty folder, or `$env:QUBIT_DIR = 'NAME'." }
      Say "Installing Qubit $Ver into $T"
    }
    foreach ($f in $files) {
      if ($update -and $f -notlike "workspace/examples/*" -and $f -match '^(workspace|data|sweeps|\.qubit|\.venv)/') { continue }
      $src = Join-Path $root $f; $dst = Join-Path $T $f
      if (Test-Path -LiteralPath $dst -PathType Leaf) {
        if ((Get-FileHash -LiteralPath $src).Hash -eq (Get-FileHash -LiteralPath $dst).Hash) { continue }
        $b = Join-Path $bak $f; New-Item -ItemType Directory -Force -Path (Split-Path $b) | Out-Null
        Copy-Item -LiteralPath $dst -Destination $b; $n++
      }
      New-Item -ItemType Directory -Force -Path (Split-Path $dst) | Out-Null
      Copy-Item -LiteralPath $src -Destination $dst -Force
    }
    $newdir = $null
    if ($n -gt 0) { Say "$n replaced file(s) saved in $bak" }

    if ($env:QUBIT_SKIP_SETUP) { Say "QUBIT_SKIP_SETUP is set: skipped install.ps1" }
    else {
      $env:QUBIT_BOOTSTRAP = "1"
      Push-Location $T
      try { & (Get-Process -Id $PID).Path -NoProfile -ExecutionPolicy Bypass -File (Join-Path $T "install.ps1"); $rc = $LASTEXITCODE }
      finally { Pop-Location; Remove-Item Env:QUBIT_BOOTSTRAP -ErrorAction SilentlyContinue }
      if ($rc -ne 0) { throw "Setup failed. Fix the error above, then run the same command again (it is safe to repeat)." }
    }
    Say "Qubit $Ver is ready."
    Write-Host ("Start:  " + $(if ($T -eq $cwd) { ".\start.bat" } else { "cd `"$T`"; .\start.bat" }))
  }
  catch { if ($newdir) { Remove-Item -Recurse -Force -LiteralPath $newdir -ErrorAction SilentlyContinue }; throw }
  finally { Remove-Item -Recurse -Force -LiteralPath $Tmp -ErrorAction SilentlyContinue }
}

try { Get-Qubit -Here ([bool]$Here) -Dir $Dir }
catch {
  Write-Host ("ERROR: " + $_.Exception.Message) -ForegroundColor Red
  if ($PSCommandPath) { exit 1 }  # run as a file: set the exit code. Piped from irm: never call exit (it would close the window)
}
