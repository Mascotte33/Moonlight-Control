#!/usr/bin/env bash
set -uo pipefail

playwright=${PLAYWRIGHT:-$PWD/.venv/bin/playwright}
attempts=3
limit=${CHROMIUM_DEPS_TIMEOUT:-90}
missing=""

check() {
  local out rc names name
  out=$(timeout --kill-after=5 60 "$playwright" install-deps --dry-run chromium 2>&1)
  rc=$?
  if ((rc == 0)) && [[ $out == *"All system dependencies are installed."* ]]; then
    missing=""
    return 0
  fi
  names=$(sed -n '/^Missing system dependencies/,$s/^  //p' <<<"$out")
  if [[ -z $names ]]; then
    missing="unknown, the check exited $rc: $(tail -n 3 <<<"$out" | tr '\n' ' ')"
    return 1
  fi
  missing=""
  for name in $names; do
    [[ $(dpkg-query -W -f='${Status}' "$name" 2>/dev/null) == *"ok installed"* ]] || missing+="$name "
  done
  [[ -z $missing ]]
}

fail() {
  echo "::error title=Chromium system packages::$1. Missing: $missing"
  exit 1
}

[[ $limit =~ ^[1-9][0-9]*$ ]] || {
  echo "::error title=Chromium system packages::CHROMIUM_DEPS_TIMEOUT must be a positive whole number of seconds"
  exit 1
}

if check; then
  echo "Chromium system packages are already installed."
  exit 0
fi
echo "Missing: $missing"
sudo -n true 2>/dev/null || fail "Cannot install them without passwordless sudo"

for ((attempt = 1; attempt <= attempts; attempt++)); do
  echo "Install attempt $attempt of $attempts, limit ${limit}s"
  if ((attempt > 1)); then
    sudo -n timeout --kill-after=10 30 dpkg --configure -a
  fi
  sudo -n env DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 \
    timeout --kill-after=10 "$limit" "$playwright" install-deps chromium
  echo "Install attempt $attempt exited $?"
  if check; then
    echo "Chromium system packages are installed."
    exit 0
  fi
done
fail "Still not installed after $attempts attempts"
