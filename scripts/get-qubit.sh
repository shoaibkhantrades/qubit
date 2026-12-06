#!/usr/bin/env bash
# Qubit bootstrap for macOS / Linux / Git Bash: installs ONE release into the current folder. No git, no admin rights.
#   curl -fsSL https://github.com/shoaibkhantrades/qubit/releases/latest/download/get-qubit.sh | bash
#   ... | bash -s -- --dir lab    install into ./lab        ... | bash -s -- --here    use this folder even if it is not empty
# Env: QUBIT_VERSION (needed only for an unbaked copy), QUBIT_BASE_URL (release download base, tests), QUBIT_SKIP_SETUP=1 (extract only).
# Inside an existing Qubit folder it UPDATES: workspace/ (except examples/), data/, sweeps/, .qubit/ and .venv/ are never touched;
# every replaced file is first copied to .qubit/backup-<time>/.
set -euo pipefail

V="__VERSION__"
BASE="${QUBIT_BASE_URL:-https://github.com/shoaibkhantrades/qubit/releases/download}"
HERE="" DIR="" NEWDIR="" TMP=""

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }
get() {  # url out: HTTPS only (BASE is checked in main), redirects may not downgrade
  if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 3 --proto-redir =https -o "$2" "$1"
  elif command -v wget >/dev/null 2>&1; then wget -q -O "$2" "$1"
  else die "Need curl or wget to download Qubit."; fi
}
sha() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  elif command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | cut -d' ' -f1
  else die "Need sha256sum or shasum to verify the download."; fi
}
is_qubit() { [ -f "$1/pyproject.toml" ] && grep -q '^name = "qubit"' "$1/pyproject.toml"; }
ver() { awk -F'"' '/^version *=/{print $2; exit}' "$1/pyproject.toml"; }
nonempty() {  # any visible entry (hidden files do not count)
  local f
  for f in "$1"/*; do if [ -e "$f" ] || [ -L "$f" ]; then return 0; fi; done
  return 1
}
cleanup() {
  local rc=$?
  rm -rf "$TMP"
  if [ $rc -ne 0 ] && [ -n "$NEWDIR" ]; then rm -rf "$NEWDIR"; fi  # a folder this run created, never a half-installed one
  exit $rc
}

main() {
  while [ $# -gt 0 ]; do
    case "$1" in
      --here) HERE=1 ;;
      --dir) [ $# -ge 2 ] || die "--dir needs a folder name"; DIR=$2; shift ;;
      -h|--help) echo "usage: get-qubit.sh [--here] [--dir NAME]"; exit 0 ;;
      *) die "Unknown option: $1 (try --help)" ;;
    esac
    shift
  done
  V="${QUBIT_VERSION:-$V}"; V="${V#v}"
  [[ $V =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.]+)?$ ]] || die "No valid version (got '$V'). Use the get-qubit.sh from a release page, or set QUBIT_VERSION=X.Y.Z."
  case "$BASE" in https://*|http://127.0.0.1[:/]*|http://localhost[:/]*) ;; *) die "QUBIT_BASE_URL must start with https://" ;; esac
  TMP=$(mktemp -d "${TMPDIR:-/tmp}/qubit-get.XXXXXX"); trap cleanup EXIT
  local name="qubit-$V.tar.gz" url="$BASE/v$V" S="$TMP/stage" m want

  say "Downloading Qubit $V"
  get "$url/$name" "$TMP/$name" || die "Download failed: $url/$name (offline, or there is no release v$V)."
  get "$url/SHA256SUMS" "$TMP/SHA256SUMS" || die "Download failed: $url/SHA256SUMS"
  want=$(awk -v f="$name" '{gsub(/\r/,""); n=$2; sub(/^\*/,"",n)} n==f{print tolower($1); exit}' "$TMP/SHA256SUMS")
  [ -n "$want" ] || die "$name is not listed in SHA256SUMS. Nothing was installed."
  [ "$(sha "$TMP/$name")" = "$want" ] || die "SHA-256 mismatch for $name. The download is corrupt or was changed. Nothing was installed."
  say "SHA-256 verified"

  tar -tzf "$TMP/$name" > "$TMP/list" || die "$name is not a valid archive."
  tar -tvzf "$TMP/$name" > "$TMP/vlist"
  while IFS= read -r m; do  # reject absolute paths, drive letters, backslashes and any '..' member before extracting
    case "$m" in ""|/*|\\*|[A-Za-z]:*|..|../*|*/..|*/../*|*\\*) die "Unsafe path in archive: $m. Nothing was installed." ;; esac
  done < "$TMP/list"
  if grep -q '^[lh]' "$TMP/vlist"; then die "Archive contains links. Nothing was installed."; fi
  local strip=""
  if awk -v p="qubit-$V/" 'index($0,p)!=1{exit 1}' "$TMP/list"; then strip="--strip-components=1"; fi
  mkdir "$S"; tar -xzf "$TMP/$name" -C "$S" $strip
  is_qubit "$S" || die "The archive is not a Qubit release. Nothing was installed."
  [ "$(ver "$S")" = "${V%%-*}" ] || die "Archive version $(ver "$S") does not match $V. Nothing was installed."
  (cd "$S" && find . -type f | sed 's|^\./||') > "$TMP/files"

  local T
  if [ -n "$DIR" ]; then T=$DIR
  elif [ -n "$HERE" ] || is_qubit . || ! nonempty .; then T=.
  else T="qubit-$V"; fi
  [ -d "$T" ] || { mkdir -p "$T"; NEWDIR=$T; }

  local f n=0
  if is_qubit "$T"; then
    local old bak; old=$(ver "$T"); bak="$T/.qubit/backup-$(date +%Y%m%d-%H%M%S)"
    say "Updating Qubit $old -> $V in $(cd "$T" && pwd)"
    while IFS= read -r f; do
      case "$f" in workspace/examples/*) ;; workspace/*|data/*|sweeps/*|.qubit/*|.venv/*) continue ;; esac
      if [ -f "$T/$f" ]; then
        if cmp -s "$S/$f" "$T/$f"; then continue; fi
        mkdir -p "$bak/$(dirname "$f")"; cp -p "$T/$f" "$bak/$f"; n=$((n+1))
      fi
      mkdir -p "$T/$(dirname "$f")"; cp -p "$S/$f" "$T/$f"
    done < "$TMP/files"
    if [ $n -gt 0 ]; then say "$n replaced file(s) saved in $bak"; fi
  else
    while IFS= read -r f; do
      if [ -e "$T/$f" ] || [ -L "$T/$f" ]; then n=$((n+1)); if [ $n -le 5 ]; then echo "  already exists: $T/$f" >&2; fi; fi
    done < "$TMP/files"
    [ $n -eq 0 ] || die "$n file(s) in '$T' would be overwritten. Nothing was installed. Use an empty folder, or --dir NAME."
    say "Installing Qubit $V into $(cd "$T" && pwd)"
    cp -pR "$S/." "$T/"
  fi
  NEWDIR=""

  if [ -n "${QUBIT_SKIP_SETUP:-}" ]; then say "QUBIT_SKIP_SETUP is set: skipped install.sh"
  else (cd "$T" && QUBIT_BOOTSTRAP=1 bash install.sh < /dev/null) || die "Setup failed. Fix the error above, then run the same command again (it is safe to repeat)."; fi
  say "Qubit $V is ready."
  if [ "$T" = . ]; then echo "Start:  bash start.sh"; else echo "Start:  cd \"$T\" && bash start.sh"; fi
}

main "$@"
