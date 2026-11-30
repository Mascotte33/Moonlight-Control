#!/usr/bin/env bash
set -euo pipefail

repo="$(cd "$(dirname "$0")/../.." && pwd)"
out="${1:-$(mktemp -d)}"
mkdir -p "$out"
name="mlc-ansible-target-$(od -An -N4 -tx1 /dev/urandom | tr -d ' \n')"
export MLC_ANSIBLE_TARGET="$name"
image=mlc-ansible-target:24.04
ansible_dir="$repo/infra/ansible"

(cd "$ansible_dir" && uv run --quiet ansible-galaxy collection install -r requirements.yml >/dev/null)
play_dir="$out/ansible"
cp -r "$ansible_dir" "$play_dir"
rm -f "$play_dir"/secrets/vault.yml
docker build -q -t "$image" -f "$ansible_dir/tests/base.Dockerfile" "$ansible_dir/tests" >/dev/null
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
docker run -d --name "$name" --privileged --cgroupns=host \
  -v /sys/fs/cgroup:/sys/fs/cgroup:rw --tmpfs /run --tmpfs /run/lock "$image" >/dev/null
docker exec "$name" systemctl is-system-running --wait >/dev/null || true

playbook() {
  (cd "$play_dir" && ANSIBLE_NOCOLOR=1 uv run --quiet --project "$repo" ansible-playbook -i tests/base-inventory.yml "$@")
}

recap() {
  grep -E '^mint-sim +:' "$1"
}

refused() {
  if playbook base.yml -e "$1" >"$out/preflight-$2.log" 2>&1; then
    echo "FAIL preflight accepted $1" >&2
    exit 1
  fi
  echo "refused $1" | tee -a "$out/preflight.txt"
}

refused base_autologin_user=ghost missing-user
refused base_autologin_user=root root-user
refused base_x11_session=cinnamon-wayland wayland-session
if docker exec "$name" test -e /etc/lightdm/lightdm.conf.d/99-mlc-base.conf; then
  echo "FAIL a refused run wrote the LightDM drop-in" >&2
  exit 1
fi

playbook base.yml | tee "$out/converge-1.log"
playbook base.yml | tee "$out/converge-2.log"
playbook tests/base-verify.yml | tee "$out/verify.log"

first="$(recap "$out/converge-1.log")"
second="$(recap "$out/converge-2.log")"
checked="$(recap "$out/verify.log")"
printf 'first:  %s\nsecond: %s\nverify: %s\n' "$first" "$second" "$checked" | tee "$out/summary.txt"

grep -Eq 'changed=[1-9]' <<<"$first" || { echo "FAIL first run changed nothing" >&2; exit 1; }
grep -Eq 'changed=0 .*failed=0' <<<"$second" || { echo "FAIL second run is not idempotent" >&2; exit 1; }
grep -Eq 'failed=0' <<<"$checked" || { echo "FAIL verify" >&2; exit 1; }
echo "PASS converge, idempotence and verify" | tee -a "$out/summary.txt"

playbook tests/github-runner-install.yml | tee "$out/runner-converge-1.log"
playbook tests/github-runner-install.yml | tee "$out/runner-converge-2.log"
playbook tests/github-runner-verify.yml | tee "$out/runner-verify.log"

first="$(recap "$out/runner-converge-1.log")"
second="$(recap "$out/runner-converge-2.log")"
checked="$(recap "$out/runner-verify.log")"
printf 'runner first:  %s\nrunner second: %s\nrunner verify: %s\n' "$first" "$second" "$checked" | tee -a "$out/summary.txt"

grep -Eq 'changed=[1-9]' <<<"$first" || { echo "FAIL runner first run changed nothing" >&2; exit 1; }
grep -Eq 'changed=0 .*failed=0' <<<"$second" || { echo "FAIL runner second run is not idempotent" >&2; exit 1; }
grep -Eq 'failed=0' <<<"$checked" || { echo "FAIL runner verify" >&2; exit 1; }
echo "PASS runner install, idempotence and jq" | tee -a "$out/summary.txt"

playbook tests/ci-vm-install.yml | tee "$out/ci-vm-converge-1.log"
playbook tests/ci-vm-install.yml | tee "$out/ci-vm-converge-2.log"
playbook tests/ci-vm-verify.yml | tee "$out/ci-vm-verify.log"

first="$(recap "$out/ci-vm-converge-1.log")"
second="$(recap "$out/ci-vm-converge-2.log")"
checked="$(recap "$out/ci-vm-verify.log")"
printf 'ci-vm first:  %s\nci-vm second: %s\nci-vm verify: %s\n' "$first" "$second" "$checked" | tee -a "$out/summary.txt"

grep -Eq 'changed=[1-9]' <<<"$first" || { echo "FAIL ci-vm first run changed nothing" >&2; exit 1; }
grep -Eq 'changed=0 .*failed=0' <<<"$second" || { echo "FAIL ci-vm second run is not idempotent" >&2; exit 1; }
grep -Eq 'failed=0' <<<"$checked" || { echo "FAIL ci-vm verify" >&2; exit 1; }
echo "PASS ci-vm docker on loopback, uv pinned, idempotent" | tee -a "$out/summary.txt"
