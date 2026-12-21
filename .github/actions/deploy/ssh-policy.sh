#!/usr/bin/env bash
# Source in the deployment step only. Never print connection parameters.
set -euo pipefail
mode="${STARTUP_SSH_PQ-required}"
case "$mode" in
  required|mlkem-only|preferred) ;;
  *) echo "Invalid STARTUP_SSH_PQ" >&2; exit 1 ;;
esac
algorithms="$(ssh -Q kex)"
allowed=""
for alg in mlkem768x25519-sha256 sntrup761x25519-sha512 sntrup761x25519-sha512@openssh.com; do
  if grep -Fxq "$alg" <<< "$algorithms"; then
    allowed="${allowed:+$allowed,}$alg"
  fi
  if [[ "$mode" == mlkem-only ]]; then break; fi
done
args="-C -o ControlMaster=auto -o ControlPersist=60s"
if [[ "$mode" == preferred ]]; then
  echo "::warning::SSH uses client defaults. Classical key exchange is possible."
else
  if [[ -z "$allowed" ]]; then echo "Missing hybrid OpenSSH support" >&2; exit 1; fi
  args+=" -o KexAlgorithms=$allowed"
  echo "SSH key exchange allowlist: $allowed"
fi
case "${STARTUP_SSH_REQUIRE_PINS-false}" in
  true|false) ;;
  *) echo "Invalid STARTUP_SSH_REQUIRE_PINS" >&2; exit 1 ;;
esac
if [[ -e ssh_known_hosts || -L ssh_known_hosts || "${STARTUP_SSH_REQUIRE_PINS:-}" == true ]]; then
  if [[ ! -f ssh_known_hosts || ! -s ssh_known_hosts || -L ssh_known_hosts ]]; then
    echo "Expected a verified deployment/ssh_known_hosts file" >&2
    exit 1
  fi
  # The Ansible SSH subprocess can change working directory.
  pins="$(mktemp "${RUNNER_TEMP:?}/known_hosts.XXXXXXXX")"
  cp ssh_known_hosts "$pins"
  args+=" -o StrictHostKeyChecking=yes -o UserKnownHostsFile=\"$pins\" -o GlobalKnownHostsFile=/dev/null -o UpdateHostKeys=no"
  echo "SSH host verification requires pinned keys."
else
  args+=" -o StrictHostKeyChecking=accept-new"
  echo "::warning::First connection trusts new SSH hosts. Provide deployment/ssh_known_hosts to pin identities."
fi
export ANSIBLE_HOST_KEY_CHECKING=True
export ANSIBLE_SSH_ARGS="$args"
ANSIBLE_SSH_EXECUTABLE="$(dirname "${BASH_SOURCE[0]}")/ssh-report"
export ANSIBLE_SSH_EXECUTABLE
