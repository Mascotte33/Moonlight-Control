#!/usr/bin/env bash
set -uo pipefail

playwright=${PLAYWRIGHT:-$PWD/.venv/bin/playwright}
attempts=3
limit=${CHROMIUM_DEPS_TIMEOUT:-90}
budget=${CHROMIUM_DEPS_BUDGET:-390}
lock=${CHROMIUM_DEPS_LOCK:-/var/lib/dpkg}
check_limit=20
retry_limit=60
check_grace=5
grace=10
missing=""
rc=0

room() {
  echo $((budget - SECONDS - check_limit - check_grace - $1))
}

least() {
  echo $(($1 < $2 ? $1 : $2))
}

check() {
  local out names name
  out=$(timeout --kill-after="$check_grace" "${1:-$check_limit}" "$playwright" install-deps --dry-run chromium 2>&1)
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

first_check() {
  local retry
  check && return 0
  retry=$(least "$retry_limit" "$(room 0)")
  ((rc == 124 && retry > 0)) || return 1
  echo "The first check was cut off, checking once more for up to ${retry}s"
  check "$retry"
}

fail() {
  echo "::error title=Chromium system packages::$1. Missing: $missing"
  exit 1
}

for pair in limit:CHROMIUM_DEPS_TIMEOUT budget:CHROMIUM_DEPS_BUDGET; do
  var=${pair%%:*}
  [[ ${!var} =~ ^[1-9][0-9]{0,5}$ ]] || {
    echo "::error title=Chromium system packages::${pair#*:} must be a positive whole number of seconds"
    exit 1
  }
done

if first_check; then
  echo "Chromium system packages are already installed."
  exit 0
fi
echo "Missing: $missing"
sudo -n true 2>/dev/null || fail "Cannot install them without passwordless sudo"

{ exec 9<"$lock"; } 2>/dev/null || fail "Cannot open the install lock $lock"
wait=$(room 0)
((wait > 0)) || fail "No time left to install them"
echo "Waiting up to ${wait}s for other installs on this machine"
flock -w "$wait" 9 || fail "Another job still held the install lock after ${wait}s"
if check; then
  echo "Chromium system packages were installed by another job."
  exit 0
fi

tried=0
while ((tried < attempts)); do
  if ((tried > 0)); then
    pause=$(least "$(least "$limit" 15)" "$(room 0)")
    ((pause > 0)) || break
    sleep "$pause"
    repair=$(least 30 "$(room "$grace")")
    ((repair > 0)) || break
    sudo -n timeout --kill-after="$grace" "$repair" dpkg --configure -a 9<&-
  fi
  slot=$(least "$limit" "$(room "$grace")")
  ((slot > 0)) || break
  ((tried++))
  echo "Install attempt $tried of $attempts, limit ${slot}s"
  sudo -n env DEBIAN_FRONTEND=noninteractive PYTHONDONTWRITEBYTECODE=1 \
    timeout --kill-after="$grace" "$slot" "$playwright" install-deps chromium 9<&-
  echo "Install attempt $tried exited $?"
  if check; then
    echo "Chromium system packages are installed."
    exit 0
  fi
done
fail "Still not installed after $tried attempts in ${SECONDS}s"
